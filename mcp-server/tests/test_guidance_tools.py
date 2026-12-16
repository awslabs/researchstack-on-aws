"""Tests for tools/guidance.py — the guidance MCP tools.

Tools are registered as closures inside register_guidance_tools(). We access
the underlying callable via the Tool object's .fn attribute and call it
directly (bypassing the MCP protocol layer, which we don't need to test here).
"""

import pytest

from mcp.server.mcpserver import MCPServer
from tools.guidance import register_guidance_tools


@pytest.fixture
def tools():
    """Register guidance tools and return a dict of {name: callable}."""
    mcp = MCPServer("test")
    register_guidance_tools(mcp)
    return {name: t.fn for name, t in mcp._tool_manager._tools.items()}


class TestListTemplates:
    async def test_lists_all(self, tools):
        result = await tools["list_templates"]()
        assert result["count"] == 13
        assert len(result["templates"]) == 13

    async def test_filter_by_category(self, tools):
        result = await tools["list_templates"](category="storage")
        assert result["count"] == 4
        assert all(t["category"] == "storage" for t in result["templates"])

    async def test_template_shape(self, tools):
        result = await tools["list_templates"](category="ml")
        tpl = result["templates"][0]
        assert "id" in tpl
        assert "display_name" in tpl
        assert "category" in tpl
        assert "use_case_summary" in tpl


class TestGetTemplateDetails:
    async def test_valid_template(self, tools):
        result = await tools["get_template_details"](template_id="s3-research-bucket")
        assert result["id"] == "s3-research-bucket"
        assert len(result["parameters"]) > 0
        assert len(result["outputs"]) > 0

    async def test_required_flag_present(self, tools):
        result = await tools["get_template_details"](template_id="ec2-general-purpose")
        required = [p for p in result["parameters"] if p["required"]]
        assert len(required) == 4  # ProjectName, CostCenter, VpcId, SubnetId

    async def test_invalid_template_returns_error(self, tools):
        result = await tools["get_template_details"](template_id="does-not-exist")
        assert result["error"] is True
        assert result["error_type"] == "validation"
        assert "available_templates" in result["details"]

    async def test_prerequisites_included(self, tools):
        result = await tools["get_template_details"](template_id="ec2-general-purpose")
        assert len(result["prerequisites"]) > 0


class TestRecommendTemplates:
    async def test_returns_all_templates(self, tools):
        result = await tools["recommend_templates"](workload_description="genomics pipeline 2TB")
        assert len(result["available_templates"]) == 13

    async def test_includes_guidance(self, tools):
        result = await tools["recommend_templates"](workload_description="ML training")
        assert "guidance" in result
        assert len(result["guidance"]) > 0

    async def test_guidance_surfaces_all_storage_options_with_discriminators(self, tools):
        """Regression test for a recurring omission: S3 Files was consistently
        skipped in favor of EFS/S3-bucket, because the per-template
        use_case_summary strings carry no decision framework — so ranking fell
        back to name familiarity and the newer option lost every time.

        The fix surfaces every storage option WITH the question that
        discriminates it, rather than declaring a preferred default (which would
        just trade one bias for another)."""
        result = await tools["recommend_templates"](workload_description="simulation needing storage")
        guidance = result["guidance"].lower()
        # All four storage templates must be named, so none is invisible.
        for template_id in ("s3-files", "efs-shared-storage", "fsx-lustre", "s3-research-bucket"):
            assert template_id in guidance, f"{template_id} missing from guidance"
        # Each must carry its discriminator, so selection is workload-driven.
        # The s3-files-vs-efs discriminator is the ACCESS PATTERN (concurrent
        # writes to the same files), not AZ count or instance count.
        assert "concurrently" in guidance             # efs: concurrent same-file writes
        assert "consistency" in guidance              # efs: the real discriminator
        assert "parallel i/o" in guidance             # fsx
        assert "no mount" in guidance                 # plain s3
        # s3-files must be positioned as the lower-cost default, not "single instance only",
        # using the billing model rather than an unsourced ratio (security review: unsourced claims)
        assert "billed at s3 storage rates" in guidance
        assert "less than efs" in guidance
        assert "13x" not in guidance
        # Mount targets are capped at 2 AZs; the agent must not be told 1-3
        assert "1-3 azs" not in guidance and "1-2 azs" in guidance

    async def test_guidance_proactively_recommends_budget_for_compute(self, tools):
        """Agents were deploying billable compute without ever suggesting a budget.
        Root cause: the guidance covered compute/storage selection but never named
        governance, so the LLM deprioritized budget-alert. Research users are
        grant-funded — a budget guardrail should be recommended by default when
        deploying compute, not only when asked."""
        result = await tools["recommend_templates"](workload_description="GPU training run")
        guidance = result["guidance"].lower()
        assert "budget-alert" in guidance
        assert "grant" in guidance          # names the why (grant-funded users)
        assert "account-wide" in guidance   # conveys it's frictionless / no prereqs

    async def test_guidance_surfaces_s3files_versioning_requirement(self, tools):
        """S3 Files requires the backing bucket to be versioned. The agent must
        learn this at recommendation time — not by hitting a deploy rollback —
        especially for the existing-bucket path where it must enable versioning
        first. Regression guard for the ADR 0015 over-application (see ADR 0015
        Correction)."""
        result = await tools["recommend_templates"](workload_description="mounted storage for an instance")
        guidance = result["guidance"].lower()
        assert "versioning" in guidance
        # Must convey both the new-bucket (auto) and existing-bucket (enable first) cases.
        assert "existing" in guidance

    async def test_echoes_workload(self, tools):
        result = await tools["recommend_templates"](workload_description="my special workload")
        assert result["workload_description"] == "my special workload"

    async def test_recommendation_shape(self, tools):
        result = await tools["recommend_templates"](workload_description="storage")
        rec = result["available_templates"][0]
        assert "template_id" in rec
        assert "required_params" in rec
        assert "prerequisites" in rec


class TestServiceCatalogAdvisory:
    """In service-catalog mode the discovery tools serve bundled reference
    templates that don't reflect the org's actual catalog/entitlements/param
    constraints. They must surface a `service_catalog_notice` so the AI (and
    user) know the shown data is guidance, not the governed source of truth.
    In direct mode the notice must be absent (output unchanged)."""

    @pytest.fixture
    def sc_mode(self, monkeypatch):
        """Force the config singleton into service-catalog mode for this test."""
        import core.config as config_module
        config_module._config = None
        monkeypatch.setenv("RESEARCHSTACK_DEPLOYMENT_MODE", "service-catalog")
        monkeypatch.setenv("RESEARCHSTACK_SC_REGION", "us-east-1")
        yield
        config_module._config = None

    @pytest.fixture
    def direct_mode(self, monkeypatch):
        import core.config as config_module
        config_module._config = None
        monkeypatch.setenv("RESEARCHSTACK_DEPLOYMENT_MODE", "direct")
        yield
        config_module._config = None

    async def test_list_templates_has_notice_in_sc_mode(self, tools, sc_mode):
        result = await tools["list_templates"]()
        assert "service_catalog_notice" in result
        assert "Service Catalog" in result["service_catalog_notice"]

    async def test_get_template_details_has_notice_in_sc_mode(self, tools, sc_mode):
        result = await tools["get_template_details"](template_id="s3-research-bucket")
        assert "service_catalog_notice" in result

    async def test_recommend_templates_has_notice_in_sc_mode(self, tools, sc_mode):
        result = await tools["recommend_templates"](workload_description="genomics")
        assert "service_catalog_notice" in result

    async def test_no_notice_in_direct_mode(self, tools, direct_mode):
        """Direct mode output is unchanged — no notice on any discovery tool."""
        assert "service_catalog_notice" not in await tools["list_templates"]()
        assert "service_catalog_notice" not in await tools["get_template_details"](
            template_id="s3-research-bucket")
        assert "service_catalog_notice" not in await tools["recommend_templates"](
            workload_description="genomics")


class TestGetGuidance:
    async def test_finds_relevant_content(self, tools):
        result = await tools["get_guidance"](topic="how do I connect to my EC2 instance")
        assert result["result_count"] > 0
        assert "EC2" in result["results"][0]["heading"] or "connect" in result["results"][0]["heading"].lower()

    async def test_no_match_returns_topics(self, tools):
        result = await tools["get_guidance"](topic="quantum blockchain nonsense xyz")
        assert "available_topics" in result
        assert "suggestion" in result

    async def test_results_have_source(self, tools):
        result = await tools["get_guidance"](topic="budget alerts")
        for r in result["results"]:
            assert r["source_file"].endswith(".md")
