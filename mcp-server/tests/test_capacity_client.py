"""Tests for core/capacity_client.py — CapacityChecker.

GetSpotPlacementScores and DescribeInstanceTypeOfferings aren't reliably
simulated by moto, so we drive the checker with a lightweight stub EC2 client
that returns canned responses — the same stub-client approach used for
first_failure_event in test_deployer.py. This tests our parsing and verdict
logic, which is where the behavior lives.
"""

import pytest

from core.capacity_client import CapacityChecker, CapacityError


class _StubClientError(Exception):
    pass


class _StubEc2:
    """Minimal stand-in for a boto3 EC2 client.

    offerings: list of AZ names to return from describe_instance_type_offerings
    scores: dict of {az_id: score} to return from get_spot_placement_scores
    raise_on: optional method name that should raise a ClientError
    """

    def __init__(self, offerings=None, scores=None, raise_on=None):
        self._offerings = offerings if offerings is not None else []
        self._scores = scores if scores is not None else {}
        self._raise_on = raise_on

        # boto3 clients expose exceptions.ClientError; emulate that surface.
        class _Exc:
            ClientError = _StubClientError

        self.exceptions = _Exc

    def describe_instance_type_offerings(self, **kwargs):
        if self._raise_on == "offerings":
            raise _StubClientError("boom")
        return {
            "InstanceTypeOfferings": [
                {"Location": az} for az in self._offerings
            ]
        }

    def get_spot_placement_scores(self, **kwargs):
        if self._raise_on == "scores":
            raise _StubClientError("boom")
        return {
            "SpotPlacementScores": [
                {"AvailabilityZoneId": az_id, "Score": score}
                for az_id, score in self._scores.items()
            ]
        }


def _checker(offerings=None, scores=None, raise_on=None, region="us-east-1"):
    return CapacityChecker(
        ec2_client=_StubEc2(offerings=offerings, scores=scores, raise_on=raise_on),
        region=region,
    )


class TestOfferingAzs:
    def test_returns_sorted_offering_azs(self):
        c = _checker(offerings=["us-east-1c", "us-east-1a"])
        assert c.offering_azs("g7e.2xlarge") == ["us-east-1a", "us-east-1c"]

    def test_empty_when_not_offered(self):
        c = _checker(offerings=[])
        assert c.offering_azs("g7e.2xlarge") == []

    def test_wraps_client_error(self):
        c = _checker(raise_on="offerings")
        with pytest.raises(CapacityError):
            c.offering_azs("g7e.2xlarge")


class TestSpotScores:
    def test_parses_scores_by_az_id(self):
        c = _checker(scores={"use1-az1": 8, "use1-az2": 3})
        assert c.spot_scores("g7e.2xlarge") == {"use1-az1": 8, "use1-az2": 3}

    def test_empty_when_no_scores(self):
        c = _checker(scores={})
        assert c.spot_scores("g7e.2xlarge") == {}


class TestAssess:
    def test_not_offered_verdict_skips_scores(self):
        c = _checker(offerings=[])
        report = c.assess("g7e.2xlarge")
        assert report["verdict"] == "not_offered"
        assert report["offered_anywhere_in_region"] is False
        assert report["spot_scores_by_az_id"] == {}
        assert "not offered" in report["recommendation"].lower()

    def test_likely_available_on_high_score(self):
        c = _checker(offerings=["us-east-1a", "us-east-1c"], scores={"use1-az1": 9})
        report = c.assess("g7e.2xlarge")
        assert report["verdict"] == "likely_available"
        assert report["best_spot_score"] == 9

    def test_constrained_on_mid_score(self):
        c = _checker(offerings=["us-east-1a"], scores={"use1-az1": 5})
        report = c.assess("g7e.2xlarge")
        assert report["verdict"] == "constrained"

    def test_scarce_on_low_score(self):
        # This is the observed real-world case: offered but score 1 region-wide.
        c = _checker(offerings=["us-east-1a", "us-east-1c"], scores={"use1-az1": 1, "use1-az2": 1})
        report = c.assess("g7e.2xlarge")
        assert report["verdict"] == "scarce"
        assert "reservation" in report["recommendation"].lower()

    def test_scarce_when_offered_but_no_scores_returned(self):
        # No scores at all is itself a poor-availability signal.
        c = _checker(offerings=["us-east-1a"], scores={})
        report = c.assess("g7e.2xlarge")
        assert report["verdict"] == "scarce"
        assert report["best_spot_score"] == 0

    def test_report_includes_region_and_type(self):
        c = _checker(offerings=["us-east-1a"], scores={"use1-az1": 8}, region="us-east-2")
        report = c.assess("g6e.2xlarge")
        assert report["instance_type"] == "g6e.2xlarge"
        assert report["region"] == "us-east-2"
