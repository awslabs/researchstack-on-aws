"""Integration tests — end-to-end flows chaining multiple tools together.

Unit tests cover each tool in isolation; these verify the tools work as a
sequence the way an AI assistant would drive them: discover -> detail ->
estimate -> deploy -> status -> connect -> update -> delete.

Guidance/pricing use stubs; deployment uses moto-mocked CloudFormation (direct
mode) and a stub SC client (SC mode).
"""

import json

import pytest
from moto import mock_aws
import boto3

import core.config as config_module
import core.pricing_client as pc_module
from core.config import ServerConfig, ServiceCatalogConfig
from core.deployer import DirectDeployer
from mcp.server.mcpserver import MCPServer
from tools.guidance import register_guidance_tools
from tools.pricing import register_pricing_tools
from tools.deployment import register_deployment_tools


_MINIMAL_TEMPLATE = """
AWSTemplateFormatVersion: '2010-09-09'
Parameters:
  ProjectName:
    Type: String
  CostCenter:
    Type: String
Resources:
  Topic:
    Type: AWS::SNS::Topic
    Properties:
      TopicName: !Ref ProjectName
Outputs:
  BucketName:
    Description: The bucket
    Value: !Ref Topic
"""


class _StubPricing(pc_module.PricingClient):
    """Pricing client returning fixed prices without AWS."""
    def __init__(self):
        pass
    def get_ec2_price(self, *a, **k): return {"unit_price": 0.20, "unit": "Hrs", "currency": "USD"}
    def get_ebs_price(self, *a, **k): return {"unit_price": 0.08, "unit": "GB-Mo", "currency": "USD"}
    def get_s3_price(self, *a, **k): return {"unit_price": 0.023, "unit": "GB-Mo", "currency": "USD"}


@pytest.fixture(autouse=True)
def reset_config():
    config_module._config = None
    yield
    config_module._config = None


@pytest.fixture
def all_tools(monkeypatch, tmp_path):
    """Register all tools with direct-mode config, moto CFN, stub pricing, and a
    real deployable template substituted for s3-research-bucket."""
    config_module._config = ServerConfig(deployment_mode="direct")

    # Substitute a deployable template for s3-research-bucket
    tpl_file = tmp_path / "test-template.yaml"
    tpl_file.write_text(_MINIMAL_TEMPLATE)

    from core.template_registry import get_registry, TemplateInfo, ParameterInfo, OutputInfo
    registry = get_registry()
    original = registry.get_template("s3-research-bucket")
    registry._catalog["s3-research-bucket"] = TemplateInfo(
        template_id="s3-research-bucket", category="storage",
        display_name="Storage Bucket (S3)", description="Test bucket",
        file_path=str(tpl_file),
        parameters=[
            ParameterInfo(name="ProjectName", type="String", description="x", required=True),
            ParameterInfo(name="CostCenter", type="String", description="y", required=True),
        ],
        outputs=[OutputInfo(name="BucketName", description="the bucket")],
        use_case_summary=original.use_case_summary,
        prerequisites=original.prerequisites,
        related_templates=original.related_templates,
    )

    monkeypatch.setattr(pc_module, "_pricing_client", _StubPricing())

    with mock_aws():
        cfn = boto3.client("cloudformation", region_name="us-east-1")
        import tools.deployment as dep_mod
        monkeypatch.setattr(dep_mod, "get_deployer", lambda region=None: DirectDeployer(cfn_client=cfn))

        mcp = MCPServer("test")
        register_guidance_tools(mcp)
        register_pricing_tools(mcp)
        register_deployment_tools(mcp)
        yield {name: t.fn for name, t in mcp._tool_manager._tools.items()}

    registry._catalog["s3-research-bucket"] = original


class TestDiscoverToDeployFlow:
    async def test_full_lifecycle(self, all_tools):
        """Discover -> details -> generate config -> deploy -> status -> connect -> update -> delete."""
        # 1. Discover
        listing = await all_tools["list_templates"](category="storage")
        assert any(t["id"] == "s3-research-bucket" for t in listing["templates"])

        # 2. Details
        details = await all_tools["get_template_details"]("s3-research-bucket")
        required = {p["name"] for p in details["parameters"] if p["required"]}
        assert required == {"ProjectName", "CostCenter"}

        # 3. Generate config — confirms readiness
        cfg = await all_tools["generate_deployment_config"](
            "s3-research-bucket", {"ProjectName": "genomics", "CostCenter": "grant-1"})
        assert cfg["ready_to_deploy"] is True

        # 4. Deploy
        deployed = await all_tools["deploy_stack"](
            "s3-research-bucket", "genomics-data",
            {"ProjectName": "genomics", "CostCenter": "grant-1"})
        assert "stack_id" in deployed

        # 5. Status — reaches complete
        status = await all_tools["check_stack_status"]("genomics-data")
        assert status["status"] == "CREATE_COMPLETE"

        # 6. Connect — outputs available
        conn = await all_tools["get_connection_info"]("genomics-data")
        assert "BucketName" in conn["outputs"]

        # 7. Update
        updated = await all_tools["update_stack"]("genomics-data", {"CostCenter": "grant-2"})
        assert updated["status"] == "UPDATE_IN_PROGRESS"

        # 8. Delete (two-step: preview then confirm)
        preview = await all_tools["delete_stack"]("genomics-data")
        assert preview["confirmation_required"] is True
        confirmed = await all_tools["delete_stack"]("genomics-data", confirm=True)
        assert confirmed["status"] in ("DELETE_IN_PROGRESS", "DELETE_COMPLETE")


class TestRecommendToEstimateFlow:
    async def test_recommend_then_estimate(self, all_tools):
        """A researcher describes a workload, gets recommendations, then a cost estimate."""
        rec = await all_tools["recommend_templates"]("I need object storage for 2TB of genomics data")
        assert len(rec["available_templates"]) == 13

        est = await all_tools["estimate_cost"](
            "s3-research-bucket", "us-east-1", {"data_stored_gb": 2000})
        # 2000 GB * $0.023 = $46
        assert est["breakdown"]["storage_s3"] == round(0.023 * 2000, 2)


class TestGuidanceFlow:
    async def test_guidance_answers_from_docs(self, all_tools):
        result = await all_tools["get_guidance"]("how do I connect to my instance")
        assert result["result_count"] > 0


class TestServerRegistration:
    def test_all_12_tools_registered(self):
        """The real server registers all 12 tools cleanly."""
        from server import mcp
        assert len(mcp._tool_manager._tools) == 12
        expected = {
            "list_templates", "get_template_details", "recommend_templates", "get_guidance",
            "estimate_cost",
            "generate_deployment_config", "check_instance_capacity", "deploy_stack",
            "check_stack_status", "get_connection_info", "update_stack", "delete_stack",
        }
        assert set(mcp._tool_manager._tools.keys()) == expected
