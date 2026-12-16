"""Tests for core/pricing_client.py and tools/pricing.py.

Uses a stub Pricing API client (canned responses) so tests run without AWS
credentials and are deterministic. A real fixture captured from the live API
lives in tests/fixtures/ec2_pricing_response.json and backs test_parses_real_fixture.
"""

import json
from pathlib import Path

import pytest

from core.pricing_client import PricingClient, PricingError, HOURS_PER_MONTH


# --- Stub boto3 pricing client ---

class _StubBotoPricing:
    """Returns canned get_products responses keyed by service + filters."""

    def __init__(self, responses: dict):
        # responses: {(service_code, price_usd, unit): None} — we build the doc
        self._responses = responses
        self.calls = []

    def get_products(self, ServiceCode, Filters, MaxResults):
        self.calls.append((ServiceCode, {f["Field"]: f["Value"] for f in Filters}))
        key = ServiceCode
        if key not in self._responses:
            return {"PriceList": []}
        price, unit = self._responses[key]
        attributes = {"regionCode": "us-east-1"}
        filters = {f["Field"]: f["Value"] for f in Filters}
        if "volumeApiName" in filters:  # mirror the real API's EBS usagetype
            attributes["usagetype"] = f"EBS:VolumeUsage.{filters['volumeApiName']}"
        doc = {
            "product": {"attributes": attributes},
            "terms": {
                "OnDemand": {
                    "offer1": {
                        "priceDimensions": {
                            "dim1": {
                                "description": f"${price} per {unit}",
                                "unit": unit,
                                "pricePerUnit": {"USD": f"{price:.10f}"},
                            }
                        }
                    }
                }
            },
        }
        return {"PriceList": [json.dumps(doc)]}


@pytest.fixture
def stub_client():
    responses = {
        "AmazonEC2": (0.2016, "Hrs"),      # also used for EBS/NAT (same service) — see note
        "AmazonS3": (0.023, "GB-Mo"),
        "AmazonEFS": (0.30, "GB-Mo"),
        "AmazonFSx": (0.145, "GB-Mo"),
        "AmazonVPC": (0.005, "Hrs"),
        "AmazonSageMaker": (0.05, "Hrs"),
    }
    # Note: the stub returns one price per service. SageMaker app compute and
    # SageMaker storage both hit AmazonSageMaker, so both use 0.05 in tests —
    # fine for logic tests; real prices differ and are verified live.
    return PricingClient(boto_client=_StubBotoPricing(responses))


class TestPricingClient:
    def test_ec2_price(self, stub_client):
        result = stub_client.get_ec2_price("m7i.xlarge", "us-east-1")
        assert result["unit_price"] == 0.2016
        assert result["unit"] == "Hrs"
        assert result["currency"] == "USD"

    def test_spot_estimate_does_not_invent_a_discount(self, stub_client):
        """The Pricing API has no Spot prices, so the tool must not state a
        specific discount it can't back up (security review: unsourced claims). It returns
        the On-Demand price as a ceiling and points to AWS's Spot sources."""
        result = stub_client.get_ec2_spot_estimate("m7i.xlarge", "us-east-1")
        assert result["unit_price"] == 0.2016  # On-Demand, an upper bound
        assert "savings_range" not in result
        note = result["note"]
        assert "up to 90%" in note and "spot/pricing" in note
        assert "60-70%" not in note

    def test_s3_price(self, stub_client):
        result = stub_client.get_s3_price("us-east-1")
        assert result["unit_price"] == 0.023

    def test_efs_price(self, stub_client):
        result = stub_client.get_efs_price("us-east-1")
        assert result["unit_price"] == 0.30

    def test_fsx_price(self, stub_client):
        result = stub_client.get_fsx_lustre_price("us-east-1")
        assert result["unit_price"] == 0.145

    def test_fsx_price_filters_to_template_tier(self, stub_client):
        """Regression: filtering only on fileSystemType=Lustre matched the cheapest
        HDD tier ($0.025) instead of the template's PERSISTENT_2 125 MB/s/TiB SSD
        ($0.145), understating FSx cost ~6x."""
        stub_client.get_fsx_lustre_price("us-east-1")
        _, filters = stub_client._client.calls[-1]
        assert filters["deploymentOption"] == "Persistent"
        assert filters["storageType"] == "SSD"
        assert filters["throughputCapacity"] == "125"

    def test_public_ipv4_price(self, stub_client):
        result = stub_client.get_public_ipv4_price("us-east-1")
        assert result["unit_price"] == 0.005
        service, filters = stub_client._client.calls[-1]
        assert service == "AmazonVPC"
        assert filters["groupDescription"] == "Hourly charge for In-use Public IPv4 Addresses"
        assert filters["regionCode"] == "us-east-1"

    def test_sagemaker_price(self, stub_client):
        result = stub_client.get_sagemaker_price("ml.t3.medium", "us-east-1")
        assert result["unit_price"] == 0.05

    def test_caching_avoids_second_call(self, stub_client):
        stub_client.get_ec2_price("m7i.xlarge", "us-east-1")
        call_count_after_first = len(stub_client._client.calls)
        stub_client.get_ec2_price("m7i.xlarge", "us-east-1")  # same args
        # No new boto call — served from cache
        assert len(stub_client._client.calls) == call_count_after_first

    def test_no_result_raises(self):
        empty = PricingClient(boto_client=_StubBotoPricing({}))
        with pytest.raises(PricingError):
            empty.get_ec2_price("m7i.xlarge", "us-east-1")


# --- Raw-document stub for multi-product / multi-tier responses ---

def _product_doc(usagetype: str, dims: list[tuple[str, str]]) -> str:
    """dims: [(beginRange, usd)] in the order the API returns them."""
    return json.dumps({
        "product": {"attributes": {"usagetype": usagetype}},
        "terms": {"OnDemand": {"offer": {"priceDimensions": {
            f"d{i}": {"beginRange": begin, "unit": "GB-Mo", "description": usagetype,
                      "pricePerUnit": {"USD": usd}}
            for i, (begin, usd) in enumerate(dims)
        }}}},
    })


class _RawStub:
    def __init__(self, price_list: list[str]):
        self._price_list = price_list
        self.calls = []

    def get_products(self, ServiceCode, Filters, MaxResults):
        self.calls.append((ServiceCode, {f["Field"]: f["Value"] for f in Filters}, MaxResults))
        return {"PriceList": self._price_list[:MaxResults]}


class TestEbsSingleAzSelection:
    """Regression: volumeApiName + productFamily matches both standard gp3 and
    MULTI_AZ_1 gp3 (2x price). The API's order varies by region (ap-southeast-2
    returns MULTI_AZ_1 first), so taking the first result could double EBS cost."""

    @pytest.mark.parametrize("prefix", ["", "USW2-", "EU-", "APS2-", "ME-CENTRAL1-"])
    def test_picks_standard_volume_when_multi_az_listed_first(self, prefix):
        client = PricingClient(boto_client=_RawStub([
            _product_doc(f"{prefix}EBS:VolumeUsage.MULTI_AZ_1.gp3", [("0", "0.1920000000")]),
            _product_doc(f"{prefix}EBS:VolumeUsage.gp3", [("0", "0.0960000000")]),
        ]))
        assert client.get_ebs_price("gp3", "any-region")["unit_price"] == 0.096

    def test_raises_when_only_multi_az_exists(self):
        client = PricingClient(boto_client=_RawStub([
            _product_doc("EBS:VolumeUsage.MULTI_AZ_1.gp3", [("0", "0.16")]),
        ]))
        with pytest.raises(PricingError):
            client.get_ebs_price("gp3", "us-east-1")

    def test_does_not_match_other_volume_type_with_same_suffix(self):
        """'EBS:VolumeUsage.gp3' must not match e.g. 'EBS:VolumeUsage.xgp3'."""
        client = PricingClient(boto_client=_RawStub([
            _product_doc("EBS:VolumeUsage.xgp3", [("0", "9.99")]),
            _product_doc("EBS:VolumeUsage.gp3", [("0", "0.08")]),
        ]))
        assert client.get_ebs_price("gp3", "us-east-1")["unit_price"] == 0.08


class TestTieredPriceSelection:
    """Regression: for tiered prices the first dimension in the dict isn't
    reliably the first tier (S3 Standard returns 'next 450 TB' first)."""

    def test_uses_first_tier_regardless_of_order(self):
        client = PricingClient(boto_client=_RawStub([
            _product_doc("TimedStorage-ByteHrs", [
                ("51200", "0.0220000000"), ("512000", "0.0210000000"), ("0", "0.0230000000"),
            ]),
        ]))
        assert client.get_s3_price("us-east-1", "Standard")["unit_price"] == 0.023

    def test_single_dimension_without_begin_range_still_parses(self, stub_client):
        assert stub_client.get_ec2_price("m7i.xlarge", "us-east-1")["unit_price"] == 0.2016


class TestRealFixture:
    def test_parses_real_fixture(self):
        """Verify our parser handles a real captured API response."""
        fixture = Path(__file__).parent / "fixtures" / "ec2_pricing_response.json"
        data = json.loads(fixture.read_text())

        class _FixtureClient:
            def get_products(self, **kwargs):
                return data

        client = PricingClient(boto_client=_FixtureClient())
        result = client.get_ec2_price("m7i.xlarge", "us-east-1")
        assert result["unit_price"] > 0
        assert result["unit"] == "Hrs"
        assert result["currency"] == "USD"


# --- estimate_cost tool tests ---

@pytest.fixture
def estimate_tool(stub_client, monkeypatch):
    """Register the pricing tool with the stub client injected."""
    import core.pricing_client as pc_module
    import tools.pricing as pricing_module
    from mcp.server.mcpserver import MCPServer

    # Force get_pricing_client() to return our stub
    monkeypatch.setattr(pc_module, "_pricing_client", stub_client)

    mcp = MCPServer("test")
    pricing_module.register_pricing_tools(mcp)
    return mcp._tool_manager._tools["estimate_cost"].fn


class TestEstimateCost:
    async def test_ec2_24_7(self, estimate_tool):
        result = await estimate_tool("ec2-general-purpose", "us-east-1",
                                     {"instance_type": "m7i.xlarge", "volume_size": 100})
        # 0.2016 * 730.something + 0.2016*100... wait EBS uses same stub service.
        assert result["total_monthly_estimate"] > 0
        assert "compute" in result["breakdown"]
        assert "storage_ebs" in result["breakdown"]

    async def test_usage_pattern_reduces_cost(self, estimate_tool):
        full = await estimate_tool("ec2-general-purpose", "us-east-1", {"instance_type": "m7i.xlarge"})
        partial = await estimate_tool("ec2-general-purpose", "us-east-1",
                                      {"instance_type": "m7i.xlarge"},
                                      {"hours_per_day": 8, "days_per_month": 20})
        assert partial["breakdown"]["compute"] < full["breakdown"]["compute"]

    async def test_budget_alert_zero_cost(self, estimate_tool):
        result = await estimate_tool("budget-alert", "us-east-1")
        assert result["total_monthly_estimate"] == 0.0

    async def test_invalid_template_errors(self, estimate_tool):
        result = await estimate_tool("nonexistent", "us-east-1")
        assert result["error"] is True
        assert result["error_type"] == "validation"

    async def test_s3_zero_data_notes(self, estimate_tool):
        result = await estimate_tool("s3-research-bucket", "us-east-1")
        # No data_stored_gb → cost 0 but with an explanatory note
        assert result["breakdown"]["storage_s3"] == 0.0
        assert any("until data is stored" in n for n in result["notes"])

    async def test_result_has_assumptions(self, estimate_tool):
        result = await estimate_tool("ec2-general-purpose", "us-east-1", {"instance_type": "m7i.xlarge"})
        assert len(result["assumptions"]) > 0

    async def test_pascalcase_instance_type_applied(self, estimate_tool):
        """Regression: the LLM naturally passes PascalCase 'InstanceType' (matching
        CloudFormation param names). It must be honored, not silently ignored and
        defaulted — that produced a confidently-wrong estimate in real use."""
        pascal = await estimate_tool("ec2-general-purpose", "us-east-1", {"InstanceType": "m7i.4xlarge"})
        snake = await estimate_tool("ec2-general-purpose", "us-east-1", {"instance_type": "m7i.4xlarge"})
        assert pascal["breakdown"]["compute"] == snake["breakdown"]["compute"]

    async def test_pascalcase_volume_size_applied(self, estimate_tool):
        # Verify VolumeSize (Pascal) is applied by comparing 500GB vs the 100GB
        # default — the 500 result must be larger. (Stub EBS uses the AmazonEC2
        # per-unit price, so we compare relative, not absolute.)
        big = await estimate_tool("ec2-general-purpose", "us-east-1",
                                  {"InstanceType": "m7i.xlarge", "VolumeSize": 500})
        default = await estimate_tool("ec2-general-purpose", "us-east-1",
                                      {"InstanceType": "m7i.xlarge"})
        assert big["breakdown"]["storage_ebs"] > default["breakdown"]["storage_ebs"]
        assert big["breakdown"]["storage_ebs"] == round(default["breakdown"]["storage_ebs"] * 5, 2)

    async def test_unrecognized_param_warns_not_silent(self, estimate_tool):
        """A misspelled/unsupported param must produce a loud warning, not a
        silent default — the safeguard against confidently-wrong estimates."""
        result = await estimate_tool("ec2-general-purpose", "us-east-1", {"InstnceType": "m7i.4xlarge"})
        assert any("not recognized" in n for n in result["notes"])

    async def test_recognized_param_no_warning(self, estimate_tool):
        result = await estimate_tool("ec2-general-purpose", "us-east-1", {"InstanceType": "m7i.xlarge"})
        assert not any("not recognized" in n for n in result["notes"])

    async def test_efs_component(self, estimate_tool):
        result = await estimate_tool("efs-shared-storage", "us-east-1", {"data_stored_gb": 500})
        assert "storage_efs" in result["breakdown"]
        assert result["breakdown"]["storage_efs"] == round(0.30 * 500, 2)

    async def test_fsx_component(self, estimate_tool):
        result = await estimate_tool("fsx-lustre", "us-east-1", {"storage_capacity_gb": 1200})
        assert "storage_fsx" in result["breakdown"]
        assert result["breakdown"]["storage_fsx"] == round(0.145 * 1200, 2)

    async def test_sagemaker_domain_is_free(self, estimate_tool):
        """SageMaker Studio domain is free; everything else is notional (usage-based),
        not part of the fixed monthly total."""
        result = await estimate_tool("sagemaker-studio", "us-east-1",
                                     {"instance_type": "ml.t3.medium"},
                                     {"hours_per_day": 8, "days_per_month": 20})
        # Domain creation is free — fixed total is 0
        assert result["total_monthly_estimate"] == 0.0
        # Notional breakdown present with all usage categories
        notional = result["breakdown"]["sagemaker_notional"]
        assert notional["domain"]["cost"] == 0.0
        assert notional["ml_compute"]["cost_if_used"] > 0
        assert notional["studio_storage"]["cost_if_used"] > 0
        assert "s3_datasets" in notional
        assert any("NO fixed monthly cost" in n for n in result["notes"])
        # Defers advanced SageMaker features to AWS calculator/docs
        assert any("Pricing Calculator" in n or "calculator.aws" in n for n in result["notes"])

    async def test_sagemaker_notional_uses_ml_and_gp3_pricing(self, estimate_tool):
        """App compute uses ml-instance pricing; storage uses gp3 Studio pricing."""
        result = await estimate_tool("sagemaker-studio", "us-east-1",
                                     {"instance_type": "ml.t3.medium", "studio_storage_gb": 100},
                                     {"hours_per_day": 8, "days_per_month": 20})
        notional = result["breakdown"]["sagemaker_notional"]
        # ml compute: 0.05/hr (stub ml price) * 160 hrs = 8.0
        assert notional["ml_compute"]["cost_if_used"] == round(0.05 * 160, 2)
        # storage: stub AmazonSageMaker Storage price * 100 GB
        assert notional["studio_storage"]["cost_if_used"] > 0

    async def test_credentials_error_returns_friendly_message(self, monkeypatch):
        """Missing/expired AWS credentials produce a helpful message, not a crash."""
        import core.pricing_client as pc_module
        import tools.pricing as pricing_module
        from mcp.server.mcpserver import MCPServer
        from botocore.exceptions import NoCredentialsError

        class _NoCredsClient(PricingClient):
            def get_ec2_price(self, *a, **k):
                raise NoCredentialsError()

        monkeypatch.setattr(
            pc_module, "_pricing_client",
            _NoCredsClient(boto_client=_StubBotoPricing({})),
        )
        mcp = MCPServer("test")
        pricing_module.register_pricing_tools(mcp)
        estimate = mcp._tool_manager._tools["estimate_cost"].fn

        result = await estimate("ec2-general-purpose", "us-east-1", {"instance_type": "m7i.xlarge"})
        assert result["error"] is True
        assert result["error_type"] == "permission_denied"
        assert "sso login" in result["details"]["suggestion"]

    async def test_nat_component(self, estimate_tool):
        result = await estimate_tool("research-vpc", "us-east-1")
        assert "networking_nat" in result["breakdown"]
        # NAT is always-on: hourly rate * 730
        assert result["breakdown"]["networking_nat"] == round(0.2016 * HOURS_PER_MONTH, 2)

    async def test_nat_includes_public_ipv4(self, estimate_tool):
        """Regression: the NAT gateway's Elastic IP is billed as an in-use public
        IPv4 address (~$3.65/mo) and was missing from the VPC estimate."""
        result = await estimate_tool("research-vpc", "us-east-1")
        assert result["breakdown"]["networking_public_ipv4"] == round(0.005 * HOURS_PER_MONTH, 2)
        assert result["total_monthly_estimate"] == round(
            result["breakdown"]["networking_nat"] + result["breakdown"]["networking_public_ipv4"], 2)

    async def test_spot_fleet_component(self, estimate_tool):
        result = await estimate_tool("ec2-spot-fleet", "us-east-1", {"instance_type": "m7i.xlarge"})
        assert "compute" in result["breakdown"]
        # Spot note should be present
        assert any("Spot" in n for n in result["notes"])

    async def test_fsx_uses_default_capacity(self, estimate_tool):
        """FSx defaults to 1200 GB when storage_capacity_gb not provided."""
        result = await estimate_tool("fsx-lustre", "us-east-1")
        assert result["breakdown"]["storage_fsx"] == round(0.145 * 1200, 2)


    async def test_efs_zero_data_notes(self, estimate_tool):
        """EFS with no data_stored_gb → $0 cost with an explanatory note."""
        result = await estimate_tool("efs-shared-storage", "us-east-1")
        assert result["breakdown"]["storage_efs"] == 0.0
        assert any("until data is stored" in n for n in result["notes"])

    async def test_pricing_error_returns_structured_error(self, monkeypatch):
        """When the Pricing API finds no match mid-estimate, the tool returns a
        structured aws_rejected error instead of raising."""
        import core.pricing_client as pc_module
        import tools.pricing as pricing_module
        from mcp.server.mcpserver import MCPServer

        # A client whose EC2 lookup raises PricingError (e.g., bad instance type)
        class _RaisingClient(PricingClient):
            def get_ec2_price(self, instance_type, region, os="Linux"):
                raise PricingError(f"No pricing found for {instance_type}")

        monkeypatch.setattr(
            pc_module, "_pricing_client",
            _RaisingClient(boto_client=_StubBotoPricing({})),
        )
        mcp = MCPServer("test")
        pricing_module.register_pricing_tools(mcp)
        estimate = mcp._tool_manager._tools["estimate_cost"].fn

        result = await estimate("ec2-general-purpose", "us-east-1",
                                {"instance_type": "bogus.type"})
        assert result["error"] is True
        assert result["error_type"] == "aws_rejected"
        assert "bogus.type" in result["message"]


class TestNatUsagetypeHelper:
    def test_us_east_1_no_prefix(self):
        from core.pricing_client import _nat_hours_usagetype
        assert _nat_hours_usagetype("us-east-1") == "NatGateway-Hours"

    def test_other_region_prefixed(self):
        from core.pricing_client import _nat_hours_usagetype
        assert _nat_hours_usagetype("us-west-2") == "USW2-NatGateway-Hours"

    def test_unknown_region_no_prefix(self):
        from core.pricing_client import _nat_hours_usagetype
        assert _nat_hours_usagetype("ap-northeast-1") == "NatGateway-Hours"


class TestS3FilesDelegation:
    def test_s3_files_delegates_to_s3(self, stub_client):
        files = stub_client.get_s3_files_price("us-east-1")
        s3 = stub_client.get_s3_price("us-east-1")
        assert files["unit_price"] == s3["unit_price"]


class TestCredentialErrorDetection:
    def test_no_credentials_error_detected(self):
        from core.pricing_client import is_credentials_error
        from botocore.exceptions import NoCredentialsError
        assert is_credentials_error(NoCredentialsError()) is True

    def test_expired_token_client_error_detected(self):
        from core.pricing_client import is_credentials_error
        from botocore.exceptions import ClientError
        err = ClientError({"Error": {"Code": "ExpiredToken", "Message": "expired"}}, "GetProducts")
        assert is_credentials_error(err) is True

    def test_unrelated_client_error_not_detected(self):
        from core.pricing_client import is_credentials_error
        from botocore.exceptions import ClientError
        err = ClientError({"Error": {"Code": "ValidationException", "Message": "bad"}}, "GetProducts")
        assert is_credentials_error(err) is False

    def test_generic_exception_not_detected(self):
        from core.pricing_client import is_credentials_error
        assert is_credentials_error(ValueError("nope")) is False

    def test_error_response_shape(self):
        from core.pricing_client import credentials_error_response
        resp = credentials_error_response()
        assert resp["error"] is True
        assert resp["error_type"] == "permission_denied"
        assert "sso login" in resp["details"]["suggestion"]
