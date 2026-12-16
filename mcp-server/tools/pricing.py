"""Pricing tools — real-time cost estimation using the AWS Pricing API."""

from mcp.server.mcpserver import MCPServer

from core.pricing_client import (
    get_pricing_client,
    PricingError,
    HOURS_PER_MONTH,
    is_credentials_error,
    credentials_error_response,
)


# Maps each template to the cost components it provisions. The estimate_cost
# tool uses this to know which pricing lookups to run for a given template.
# component types: "ec2", "ebs", "s3", "efs", "fsx", "sagemaker", "nat"
_COST_MODEL: dict[str, list[str]] = {
    "ec2-general-purpose": ["ec2", "ebs"],
    "ec2-compute-optimized": ["ec2", "ebs"],
    "ec2-memory-optimized": ["ec2", "ebs"],
    "ec2-accelerated-gpu": ["ec2", "ebs"],
    "ec2-spot-fleet": ["ec2_spot", "ebs"],
    "parallelcluster-hpc": ["ec2", "efs"],
    "s3-research-bucket": ["s3"],
    "s3-files": ["s3"],
    "efs-shared-storage": ["efs"],
    "fsx-lustre": ["fsx"],
    "sagemaker-studio": ["sagemaker"],
    "research-vpc": ["nat"],
    "budget-alert": [],  # no billable resources
}

# Default instance types per template (matches template defaults) for when the
# user doesn't specify one.
_DEFAULT_INSTANCE = {
    "ec2-general-purpose": "m7i.xlarge",
    "ec2-compute-optimized": "c7i.xlarge",
    "ec2-memory-optimized": "r7i.xlarge",
    "ec2-accelerated-gpu": "g6.xlarge",
    "ec2-spot-fleet": "m7i.xlarge",
    "parallelcluster-hpc": "c7i.xlarge",
    "sagemaker-studio": "ml.t3.medium",
}

_DEFAULT_VOLUME_GB = 100

# The tool works in snake_case internally, but callers (LLMs) naturally pass the
# CloudFormation PascalCase parameter names they see everywhere else
# (InstanceType, VolumeSize, ...). Map those — and a few common variants — to the
# canonical snake_case keys so a value is never silently ignored and defaulted.
_PARAM_ALIASES = {
    "instancetype": "instance_type",
    "instance_type": "instance_type",
    "volumesize": "volume_size",
    "volume_size": "volume_size",
    "datastoredgb": "data_stored_gb",
    "data_stored_gb": "data_stored_gb",
    "storagecapacitygb": "storage_capacity_gb",
    "storage_capacity_gb": "storage_capacity_gb",
    "studiostoragegb": "studio_storage_gb",
    "studio_storage_gb": "studio_storage_gb",
    "pricingmodel": "pricing_model",
    "pricing_model": "pricing_model",
}

# Which canonical params actually affect each component's cost — used to warn if
# a caller passes something the estimate ignores.
_KNOWN_PARAMS = set(_PARAM_ALIASES.values())


def _normalize_params(parameters: dict) -> tuple[dict, list[str]]:
    """Map caller parameter keys (any case, Pascal or snake) to canonical
    snake_case. Returns (normalized, unrecognized_keys).

    This prevents the class of bug where a caller passes 'InstanceType' but the
    tool only reads 'instance_type', silently ignores it, and returns a
    confidently-wrong default-priced estimate.
    """
    normalized: dict = {}
    unrecognized: list[str] = []
    for key, value in parameters.items():
        canonical = _PARAM_ALIASES.get(key.lower().replace("_", "").replace(" ", ""))
        # also accept exact snake_case
        if canonical is None:
            canonical = _PARAM_ALIASES.get(key.lower())
        if canonical is None:
            unrecognized.append(key)
        else:
            normalized[canonical] = value
    return normalized, unrecognized


def register_pricing_tools(mcp: MCPServer) -> None:
    """Register all pricing tools with the MCP server."""

    @mcp.tool()
    async def estimate_cost(
        template_id: str,
        region: str = "us-east-1",
        parameters: dict | None = None,
        usage_pattern: dict | None = None,
    ) -> dict:
        """Estimate monthly AWS cost for a template configuration using real-time AWS pricing.

        parameters: cost-affecting values, e.g. {"instance_type": "r7i.2xlarge", "volume_size": 200, "data_stored_gb": 500}
        usage_pattern: {"hours_per_day": 8, "days_per_month": 20} for compute. Defaults to 24/7 if omitted.
        """
        parameters = parameters or {}
        usage_pattern = usage_pattern or {}

        # Accept PascalCase (InstanceType) and snake_case (instance_type) alike,
        # so a passed value is never silently ignored. Track anything we don't
        # recognize to warn the caller rather than quietly default.
        parameters, unrecognized_params = _normalize_params(parameters)

        components = _COST_MODEL.get(template_id)
        if components is None:
            return {
                "error": True,
                "error_type": "validation",
                "message": f"Unknown template '{template_id}'.",
                "details": {"suggestion": "Use list_templates to see valid template IDs."},
            }

        if not components:
            return {
                "template_id": template_id,
                "total_monthly_estimate": 0.0,
                "breakdown": {},
                "notes": ["This template does not provision billable resources."],
            }

        pc = get_pricing_client()

        # Compute hours per month from usage pattern (default: 24/7)
        hours_per_day = usage_pattern.get("hours_per_day", 24)
        days_per_month = usage_pattern.get("days_per_month", 30.4)
        compute_hours = hours_per_day * days_per_month

        breakdown: dict[str, float] = {}
        assumptions: list[str] = []
        notes: list[str] = []

        try:
            for comp in components:
                if comp in ("ec2", "ec2_spot"):
                    instance_type = parameters.get("instance_type") or _DEFAULT_INSTANCE.get(template_id, "m7i.xlarge")
                    if comp == "ec2_spot":
                        price = pc.get_ec2_spot_estimate(instance_type, region)
                        notes.append(price["note"])
                    else:
                        price = pc.get_ec2_price(instance_type, region)
                    cost = price["unit_price"] * compute_hours
                    breakdown["compute"] = round(cost, 2)
                    assumptions.append(
                        f"Compute: {instance_type} at ${price['unit_price']}/hr x "
                        f"{compute_hours:.0f} hrs/month"
                    )

                elif comp == "ebs":
                    volume_gb = parameters.get("volume_size", _DEFAULT_VOLUME_GB)
                    price = pc.get_ebs_price("gp3", region)
                    cost = price["unit_price"] * volume_gb
                    breakdown["storage_ebs"] = round(cost, 2)
                    assumptions.append(f"EBS: {volume_gb} GB gp3 at ${price['unit_price']}/GB-month")

                elif comp == "s3":
                    data_gb = parameters.get("data_stored_gb", 0)
                    price = pc.get_s3_price(region)
                    cost = price["unit_price"] * data_gb
                    breakdown["storage_s3"] = round(cost, 2)
                    if data_gb == 0:
                        notes.append("S3 cost is $0 until data is stored. Provide data_stored_gb for an estimate.")
                    assumptions.append(f"S3: {data_gb} GB at ${price['unit_price']}/GB-month (Intelligent-Tiering)")

                elif comp == "efs":
                    data_gb = parameters.get("data_stored_gb", 0)
                    price = pc.get_efs_price(region)
                    cost = price["unit_price"] * data_gb
                    breakdown["storage_efs"] = round(cost, 2)
                    if data_gb == 0:
                        notes.append("EFS cost is $0 until data is stored. Provide data_stored_gb for an estimate.")
                    assumptions.append(f"EFS: {data_gb} GB at ${price['unit_price']}/GB-month")

                elif comp == "fsx":
                    capacity_gb = parameters.get("storage_capacity_gb", 1200)
                    price = pc.get_fsx_lustre_price(region)
                    cost = price["unit_price"] * capacity_gb
                    breakdown["storage_fsx"] = round(cost, 2)
                    assumptions.append(
                        f"FSx Lustre: {capacity_gb} GB PERSISTENT_2 SSD (125 MB/s/TiB) at "
                        f"${price['unit_price']}/GB-month, billed on provisioned capacity"
                    )

                elif comp == "sagemaker":
                    instance_type = parameters.get("instance_type") or _DEFAULT_INSTANCE.get(template_id, "ml.t3.medium")
                    # The Studio *domain* is free. Everything else is usage-based
                    # and only billed once the researcher actually uses it. We
                    # present a notional breakdown (not added to the fixed total)
                    # so they understand what each activity will cost.
                    app_price = pc.get_sagemaker_price(instance_type, region)
                    storage_price = pc.get_sagemaker_storage_price(region)
                    studio_storage_gb = parameters.get("studio_storage_gb", 50)
                    s3_data_gb = parameters.get("data_stored_gb", 0)

                    app_cost = round(app_price["unit_price"] * compute_hours, 2)
                    storage_cost = round(storage_price["unit_price"] * studio_storage_gb, 2)

                    s3_price = pc.get_s3_price(region)
                    notional = {
                        "domain": {
                            "cost": 0.0,
                            "note": "Creating the Studio domain is free.",
                        },
                        "ml_compute": {
                            "cost_if_used": app_cost,
                            "note": (
                                f"Any ml compute you run — interactive apps (JupyterLab/Code Editor), "
                                f"training jobs, or inference endpoints — is billed per-second by instance "
                                f"type while active. Illustrative: {instance_type} at "
                                f"${app_price['unit_price']}/hr x {compute_hours:.0f} hrs = ~${app_cost}. "
                                f"Apps and training jobs stop automatically; endpoints run 24/7 until you "
                                f"delete them (a common source of surprise cost). ml rates differ from EC2."
                            ),
                        },
                        "studio_storage": {
                            "cost_if_used": storage_cost,
                            "note": (
                                f"Your notebooks, code, and environment live on gp3-backed Studio storage "
                                f"at ${storage_price['unit_price']}/GB-month, billed even when apps are "
                                f"stopped. Illustrative: {studio_storage_gb} GB = ~${storage_cost}/month."
                            ),
                        },
                        "s3_datasets": {
                            "cost_if_used": round(s3_price["unit_price"] * s3_data_gb, 2),
                            "note": (
                                f"Datasets you save to the auto-created S3 bucket are billed at standard "
                                f"S3 rates (~${s3_price['unit_price']}/GB-month, Intelligent-Tiering). "
                                f"Provide data_stored_gb to estimate."
                            ),
                        },
                    }
                    breakdown["sagemaker_notional"] = notional
                    notes.append(
                        "SageMaker Studio has NO fixed monthly cost — the domain is free. The figures "
                        "under 'sagemaker_notional' are what you WILL pay once you run ml compute, store "
                        "notebooks, or save datasets. Nothing is billed until you use it."
                    )
                    notes.append(
                        "This covers the common Studio usage path. SageMaker has many other billable "
                        "features (Feature Store, Data Wrangler, Pipelines, JumpStart models, Serverless "
                        "Inference, etc.) — for those, see the AWS Pricing Calculator (https://calculator.aws) "
                        "or the AWS documentation and pricing MCP servers for detailed, up-to-date figures."
                    )

                elif comp == "nat":
                    price = pc.get_nat_gateway_price(region)
                    cost = price["unit_price"] * HOURS_PER_MONTH
                    breakdown["networking_nat"] = round(cost, 2)
                    assumptions.append(
                        f"NAT Gateway: ${price['unit_price']}/hr x {HOURS_PER_MONTH} hrs "
                        "(plus ~$0.045/GB data processing, not included)"
                    )
                    ip_price = pc.get_public_ipv4_price(region)
                    breakdown["networking_public_ipv4"] = round(ip_price["unit_price"] * HOURS_PER_MONTH, 2)
                    assumptions.append(
                        f"NAT gateway Elastic IP: 1 in-use public IPv4 address at "
                        f"${ip_price['unit_price']}/hr x {HOURS_PER_MONTH} hrs"
                    )

        except PricingError as e:
            return {
                "error": True,
                "error_type": "aws_rejected",
                "message": f"Could not retrieve pricing: {e}",
                "details": {
                    "template_id": template_id,
                    "region": region,
                    "suggestion": "Verify the instance type and region are valid. Some instance types aren't available in all regions.",
                },
            }
        except Exception as e:
            if is_credentials_error(e):
                return credentials_error_response()
            raise

        # Only sum numeric line items. Non-numeric entries (e.g. the SageMaker
        # 'sagemaker_notional' breakdown) are usage-based and excluded from the
        # fixed monthly total by design.
        total = round(sum(v for v in breakdown.values() if isinstance(v, (int, float))), 2)

        if usage_pattern:
            assumptions.insert(0, f"Usage: {hours_per_day} hrs/day x {days_per_month:.0f} days/month = {compute_hours:.0f} hrs")
        else:
            assumptions.insert(0, "Usage: 24/7 (no usage_pattern provided). Provide hours_per_day/days_per_month for intermittent workloads.")

        # Warn loudly if the caller passed parameters we didn't recognize — this
        # is what would otherwise cause a silently-defaulted, confidently-wrong
        # estimate (e.g. a misspelled or unsupported cost parameter).
        if unrecognized_params:
            notes.insert(0, (
                f"WARNING: these parameters were not recognized and had NO effect on this "
                f"estimate: {unrecognized_params}. Recognized cost parameters: "
                f"{sorted(_KNOWN_PARAMS)}. The estimate used defaults for anything you "
                f"intended to set via those keys — double-check the figure."
            ))

        return {
            "template_id": template_id,
            "region": region,
            "total_monthly_estimate": total,
            "currency": "USD",
            "breakdown": breakdown,
            "assumptions": assumptions,
            "notes": notes,
        }
