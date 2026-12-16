"""EC2 capacity pre-check — answers "where can this instance type actually launch?"
before a deploy-and-rollback cycle.

Motivation: GPU instance types frequently fail at launch for two distinct
reasons, both of which are invisible until CloudFormation tries (and rolls back,
which costs minutes):

  1. The type is NOT OFFERED in an AZ  -> EC2 InvalidRequest at launch.
  2. The type is offered but has a TRANSIENT/REGION-WIDE capacity shortage
     -> EC2 InsufficientInstanceCapacity (ICE) at launch.

This module surfaces both signals up front using two STANDARD, PUBLIC EC2 APIs
(no Amazon-internal access required, no cost):

  - DescribeInstanceTypeOfferings(location-type=availability-zone)
        Deterministic: which AZs offer the type at all. Answers reason 1.
  - GetSpotPlacementScores(single-availability-zone)
        Probabilistic 1-10 likelihood of a Spot launch succeeding. Best
        available proxy for reason 2.

IMPORTANT LIMITATION: there is no public API that reports On-Demand capacity
ahead of time. Spot placement scores are the closest signal; when Spot scores
are uniformly low across a region, On-Demand is usually strained too, but this
is a heuristic, not a guarantee. The check makes launch failures less likely
and better-explained — it does not eliminate them. The durable remedies for a
genuine region-wide shortage remain a Capacity Reservation / EC2 Capacity Block,
a different instance family, or a different region.

Both APIs use the same boto3 credential chain as the rest of the server; the
server never manages credentials itself (see pricing_client).
"""

import boto3


class CapacityError(Exception):
    """Raised when a capacity query cannot be completed for a non-credential reason."""


# Spot placement score scale is 1-10. AWS documents higher = more likely to
# succeed. We bucket for a human-readable verdict; thresholds are deliberately
# conservative (a score is a likelihood, not a promise).
_SCORE_GOOD = 7   # >= this: a Spot launch is likely to succeed
_SCORE_FAIR = 4   # >= this (and < good): plausible but not reliable
                  # < fair: don't bother


class CapacityChecker:
    """Wraps public EC2 read APIs to report where an instance type can launch."""

    def __init__(self, ec2_client=None, region: str = "us-east-1"):
        self._ec2 = ec2_client or boto3.client("ec2", region_name=region)
        self._region = region

    # --- Offerings (deterministic) ---

    def offering_azs(self, instance_type: str) -> list[str]:
        """Return the AZ names in this region that OFFER the instance type.

        Empty list means the type is not offered anywhere in the region (e.g.,
        a brand-new family not yet in this region) — deploying will fail with
        InvalidRequest regardless of AZ.
        """
        try:
            resp = self._ec2.describe_instance_type_offerings(
                LocationType="availability-zone",
                Filters=[{"Name": "instance-type", "Values": [instance_type]}],
            )
        except self._ec2.exceptions.ClientError as e:
            raise CapacityError(str(e)) from e
        return sorted(o["Location"] for o in resp.get("InstanceTypeOfferings", []))

    # --- Spot placement scores (probabilistic) ---

    def spot_scores(self, instance_type: str) -> dict[str, int]:
        """Return {AZ-id: score} Spot placement scores for this region.

        NOTE: GetSpotPlacementScores returns AvailabilityZoneId (e.g. use1-az1),
        not AZ names (us-east-1a). The two are account-specific mappings; we
        return the IDs as AWS gives them and label them as such, rather than
        guess a name mapping that could be wrong.

        Returns an empty dict if AWS reports no scores (which itself signals
        very poor availability).
        """
        try:
            resp = self._ec2.get_spot_placement_scores(
                InstanceTypes=[instance_type],
                TargetCapacity=1,
                SingleAvailabilityZone=True,
                RegionNames=[self._region],
            )
        except self._ec2.exceptions.ClientError as e:
            raise CapacityError(str(e)) from e
        scores: dict[str, int] = {}
        for s in resp.get("SpotPlacementScores", []):
            az_id = s.get("AvailabilityZoneId")
            if az_id is not None:
                scores[az_id] = s.get("Score", 0)
        return scores

    # --- Combined verdict ---

    def assess(self, instance_type: str) -> dict:
        """Combine offerings + Spot scores into a structured, actionable report.

        Returns a dict the tool layer surfaces directly to the AI/user. Never
        raises for "no capacity" — that's a valid, informative result; only
        raises CapacityError for genuine API failures.
        """
        offered = self.offering_azs(instance_type)
        report: dict = {
            "instance_type": instance_type,
            "region": self._region,
            "offered_in_azs": offered,
            "offered_anywhere_in_region": bool(offered),
        }

        if not offered:
            report["spot_scores_by_az_id"] = {}
            report["verdict"] = "not_offered"
            report["recommendation"] = (
                f"{instance_type} is not offered in any AZ of {self._region}. "
                f"Choose a different region, or a different instance family/size that "
                f"is offered here."
            )
            return report

        # Spot scores are a proxy for live capacity (incl. On-Demand pressure).
        scores = self.spot_scores(instance_type)
        report["spot_scores_by_az_id"] = scores
        best = max(scores.values()) if scores else 0
        report["best_spot_score"] = best

        if best >= _SCORE_GOOD:
            report["verdict"] = "likely_available"
            report["recommendation"] = (
                f"Capacity looks good. Deploy into a subnet in one of the offering AZs "
                f"({', '.join(offered)}). Spot placement is favorable (best score {best}/10)."
            )
        elif best >= _SCORE_FAIR:
            report["verdict"] = "constrained"
            report["recommendation"] = (
                f"Capacity is tight (best Spot score {best}/10). A launch may fail and roll back. "
                f"Consider Spot with retries, a different instance size, or an On-Demand Capacity "
                f"Reservation / EC2 Capacity Block if you need reliable capacity."
            )
        else:
            report["verdict"] = "scarce"
            report["recommendation"] = (
                f"Capacity is scarce region-wide (best Spot score {best or 0}/10 across "
                f"{self._region}). On-Demand and Spot are both likely to fail here right now. "
                f"Best options: an On-Demand Capacity Reservation / EC2 Capacity Block for "
                f"{instance_type}, a different instance family, or a different region."
            )
        report["note"] = (
            "Spot placement scores are a 1-10 likelihood, not a guarantee, and no public API "
            "reports On-Demand capacity directly — treat this as guidance, not a promise. AZ IDs "
            "(e.g. use1-az1) are account-specific and differ from AZ names (us-east-1a)."
        )
        return report


# --- Singleton-ish factory (region-scoped, so cache per region) ---

_checkers: dict[str, CapacityChecker] = {}


def get_capacity_checker(region: str = "us-east-1") -> CapacityChecker:
    """Return a CapacityChecker for the region (cached per region for the process)."""
    if region not in _checkers:
        _checkers[region] = CapacityChecker(region=region)
    return _checkers[region]
