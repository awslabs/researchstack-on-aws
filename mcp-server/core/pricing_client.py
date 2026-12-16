"""AWS Pricing API wrapper with session caching.

The Pricing API (`get_products`) returns published on-demand prices — the same
source the AWS Pricing Calculator uses. It is only available in us-east-1 and
ap-south-1, but returns prices for all regions via a regionCode filter.

Response shape (per price-list item, JSON string):
    product.attributes.{instanceType, vcpu, memory, ...}
    terms.OnDemand.<offer>.priceDimensions.<dim>.pricePerUnit.USD

Prices don't change mid-session, so results are cached for the process lifetime.
"""

import json

import boto3
from botocore.exceptions import ClientError, NoCredentialsError, TokenRetrievalError


# Hours in an average month (730 = 365*24/12) — AWS's own convention.
HOURS_PER_MONTH = 730


class CredentialsError(Exception):
    """Raised when AWS credentials are missing or expired.

    The MCP server never stores or manages credentials — it uses whatever the
    host environment (Kiro, Claude Desktop, etc.) provides via the standard
    boto3 credential chain. This surfaces a friendly message when none are found.
    """


def is_credentials_error(exc: Exception) -> bool:
    """True if an exception indicates missing/expired AWS credentials."""
    if isinstance(exc, (NoCredentialsError, TokenRetrievalError)):
        return True
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        return code in ("ExpiredToken", "ExpiredTokenException", "InvalidClientTokenId",
                        "UnrecognizedClientException", "AccessDenied", "AuthFailure")
    return False


def credentials_error_response() -> dict:
    """Standard structured error telling the user how to fix credentials."""
    return {
        "error": True,
        "error_type": "permission_denied",
        "message": "AWS credentials not found or expired.",
        "details": {
            "reason": "This tool uses the AWS credentials in your environment; it does not manage them itself.",
            "suggestion": "Refresh your credentials, e.g. 'aws sso login --profile <your-profile>' "
                          "or 'aws configure', then try again.",
        },
    }

# Human-readable region names used in some Pricing API 'location' fields.
_REGION_NAMES = {
    "us-east-1": "US East (N. Virginia)",
    "us-east-2": "US East (Ohio)",
    "us-west-1": "US West (N. California)",
    "us-west-2": "US West (Oregon)",
    "eu-west-1": "EU (Ireland)",
    "eu-central-1": "EU (Frankfurt)",
    "ap-southeast-2": "Asia Pacific (Sydney)",
}


class PricingError(Exception):
    """Raised when a price cannot be retrieved."""


class PricingClient:
    """Wraps the AWS Pricing API with session-level caching.

    Returns prices as dicts: {unit_price: float, unit: str, currency: "USD"}.
    """

    def __init__(self, boto_client=None):
        # Pricing API endpoint only exists in us-east-1 / ap-south-1.
        self._client = boto_client or boto3.client("pricing", region_name="us-east-1")
        self._cache: dict[tuple, dict] = {}

    # --- Low-level query ---

    def _get_price(self, service_code: str, filters: dict, usagetype_suffix: str | None = None) -> dict:
        """Query get_products with EQUALS filters and return the first-tier price.

        usagetype_suffix: when the filters match several products that differ only
        by usagetype (whose region prefix varies, e.g. 'USW2-'), pick the product
        whose usagetype is exactly the suffix or '<prefix>-<suffix>'.

        Returns {unit_price: float, unit: str, currency: str, description: str}.
        Raises PricingError if no product matches.
        """
        cache_key = (service_code, tuple(sorted(filters.items())), usagetype_suffix)
        if cache_key in self._cache:
            return self._cache[cache_key]

        resp = self._client.get_products(
            ServiceCode=service_code,
            Filters=[
                {"Type": "TERM_MATCH", "Field": field, "Value": value}
                for field, value in filters.items()
            ],
            MaxResults=1 if usagetype_suffix is None else 100,
        )

        items = [json.loads(p) for p in resp["PriceList"]]
        if usagetype_suffix is not None:
            items = [i for i in items if _usagetype_matches(
                i["product"]["attributes"].get("usagetype", ""), usagetype_suffix)]
        if not items:
            raise PricingError(
                f"No pricing found for {service_code} with filters {filters}"
            )

        offer = next(iter(items[0]["terms"]["OnDemand"].values()))
        dimensions = list(offer["priceDimensions"].values())
        # Tiered prices (e.g. S3 'first 50 TB') arrive in no fixed order; use the first tier.
        dimension = next((d for d in dimensions if d.get("beginRange", "0") == "0"), dimensions[0])

        result = {
            "unit_price": float(dimension["pricePerUnit"]["USD"]),
            "unit": dimension["unit"],
            "currency": "USD",
            "description": dimension["description"],
        }
        self._cache[cache_key] = result
        return result

    # --- Compute ---

    def get_ec2_price(self, instance_type: str, region: str, os: str = "Linux") -> dict:
        """On-demand hourly price for an EC2 instance."""
        return self._get_price("AmazonEC2", {
            "instanceType": instance_type,
            "operatingSystem": os,
            "tenancy": "Shared",
            "capacitystatus": "Used",
            "preInstalledSw": "NA",
            "regionCode": region,
        })

    def get_ec2_spot_estimate(self, instance_type: str, region: str, os: str = "Linux") -> dict:
        """Upper-bound estimate for Spot. The Pricing API has no Spot prices and
        Spot varies by instance type, region and time, so we return the On-Demand
        price as a ceiling and point to AWS's own sources, rather than stating a
        discount we can't back up."""
        on_demand = self.get_ec2_price(instance_type, region, os)
        return {
            "unit_price": on_demand["unit_price"],
            "unit": on_demand["unit"],
            "currency": "USD",
            "note": (
                "On-Demand price shown as an upper bound. Spot prices vary by instance type, "
                "region and time, at discounts of up to 90% vs On-Demand "
                "(https://aws.amazon.com/ec2/spot/). Check current prices at "
                "https://aws.amazon.com/ec2/spot/pricing/ before relying on a number."
            ),
        }

    def get_sagemaker_price(self, instance_type: str, region: str) -> dict:
        """Hourly price for a SageMaker Studio app instance (ml.* instance).

        Note: SageMaker ml instances are priced separately from (and usually
        slightly higher than) equivalent EC2 instances."""
        return self._get_price("AmazonSageMaker", {
            "instanceName": instance_type,
            "platoinstancetype": "Notebook",
            "regionCode": region,
        })

    def get_sagemaker_storage_price(self, region: str) -> dict:
        """Per-GB-month price for SageMaker Studio space storage (gp3-backed).
        This is where notebooks, code, and the environment live; it persists
        even when apps are stopped."""
        return self._get_price("AmazonSageMaker", {
            "productFamily": "Storage",
            "regionCode": region,
            "volumeType": "general purpose-studio",
        })

    # --- Storage ---

    def get_ebs_price(self, volume_type: str, region: str) -> dict:
        """Per-GB-month price for a standard (single-AZ) EBS volume type (e.g., gp3).
        The filters also match MULTI_AZ_1 volumes at 2x the price, so select by usagetype."""
        return self._get_price("AmazonEC2", {
            "volumeApiName": volume_type,
            "productFamily": "Storage",
            "regionCode": region,
        }, usagetype_suffix=f"EBS:VolumeUsage.{volume_type}")

    def get_s3_price(self, region: str, storage_class: str = "Intelligent-Tiering Frequent Access") -> dict:
        """Per-GB-month price for S3 storage. Defaults to Intelligent-Tiering
        frequent-access tier (what ResearchStack buckets use)."""
        return self._get_price("AmazonS3", {
            "volumeType": storage_class,
            "regionCode": region,
        })

    def get_efs_price(self, region: str, storage_class: str = "General Purpose") -> dict:
        """Per-GB-month price for EFS Standard storage."""
        return self._get_price("AmazonEFS", {
            "storageClass": storage_class,
            "regionCode": region,
        })

    def get_fsx_lustre_price(self, region: str) -> dict:
        """Per-GB-month price for FSx for Lustre at the tier the template deploys:
        PERSISTENT_2, SSD, 125 MB/s/TiB. Filtering on fileSystemType alone matches
        the cheapest HDD tier and understates cost ~6x."""
        return self._get_price("AmazonFSx", {
            "fileSystemType": "Lustre",
            "deploymentOption": "Persistent",
            "storageType": "SSD",
            "throughputCapacity": "125",
            "regionCode": region,
        })

    def get_s3_files_price(self, region: str) -> dict:
        """S3 Files is backed by S3 — cost is essentially S3 storage.
        Returns the S3 Intelligent-Tiering price as the basis."""
        return self.get_s3_price(region)

    # --- Networking ---

    def get_nat_gateway_price(self, region: str) -> dict:
        """NAT Gateway hourly charge. The per-GB data processing charge also
        applies but is not included."""
        hourly = self._get_price("AmazonEC2", {
            "productFamily": "NAT Gateway",
            "regionCode": region,
            "usagetype": _nat_hours_usagetype(region),
        })
        return hourly

    def get_public_ipv4_price(self, region: str) -> dict:
        """Hourly price for an in-use public IPv4 address (e.g., a NAT gateway's
        Elastic IP). groupDescription is region-independent, unlike usagetype."""
        return self._get_price("AmazonVPC", {
            "group": "VPCPublicIPv4Address",
            "groupDescription": "Hourly charge for In-use Public IPv4 Addresses",
            "regionCode": region,
        })

    # --- Reset (for tests) ---

    def clear_cache(self) -> None:
        self._cache.clear()


def _usagetype_matches(usagetype: str, suffix: str) -> bool:
    """True if usagetype is the suffix, optionally behind a region prefix ('USW2-')."""
    return usagetype == suffix or usagetype.endswith(f"-{suffix}")


def _nat_hours_usagetype(region: str) -> str:
    """NAT hourly charge usagetype is region-prefixed (e.g., 'NatGateway-Hours'
    for us-east-1, 'USW2-NatGateway-Hours' for us-west-2)."""
    # us-east-1 has no prefix; other regions use a short code prefix.
    prefixes = {
        "us-east-1": "",
        "us-east-2": "USE2-",
        "us-west-1": "USW1-",
        "us-west-2": "USW2-",
        "eu-west-1": "EU-",
        "eu-central-1": "EUC1-",
    }
    prefix = prefixes.get(region, "")
    return f"{prefix}NatGateway-Hours"


# --- Singleton ---

_pricing_client: PricingClient | None = None


def get_pricing_client() -> PricingClient:
    """Get the pricing client singleton."""
    global _pricing_client
    if _pricing_client is None:
        _pricing_client = PricingClient()
    return _pricing_client
