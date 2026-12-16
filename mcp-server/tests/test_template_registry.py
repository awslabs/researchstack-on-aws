"""Tests for core/template_registry.py — template parsing and catalog."""

import pytest
from pathlib import Path

from core.template_registry import TemplateRegistry, TemplateInfo, ParameterInfo


@pytest.fixture
def registry():
    """Create a registry pointing at the real templates directory."""
    templates_dir = Path(__file__).parent.parent.parent / "templates"
    return TemplateRegistry(templates_dir=templates_dir)


class TestTemplateDiscovery:
    def test_loads_all_templates(self, registry):
        assert registry.count == 13

    def test_all_categories_present(self, registry):
        categories = {t.category for t in registry.list_templates()}
        assert categories == {"compute", "storage", "ml", "networking", "governance"}

    def test_category_counts(self, registry):
        assert len(registry.list_templates("compute")) == 6
        assert len(registry.list_templates("storage")) == 4
        assert len(registry.list_templates("ml")) == 1
        assert len(registry.list_templates("networking")) == 1
        assert len(registry.list_templates("governance")) == 1

    def test_filter_nonexistent_category_returns_empty(self, registry):
        assert registry.list_templates("database") == []

    def test_get_template_by_id(self, registry):
        tpl = registry.get_template("ec2-general-purpose")
        assert tpl is not None
        assert tpl.template_id == "ec2-general-purpose"
        assert tpl.category == "compute"

    def test_get_nonexistent_template_returns_none(self, registry):
        assert registry.get_template("nonexistent") is None

    def test_all_ids_returns_list(self, registry):
        ids = registry.get_all_ids()
        assert len(ids) == 13
        assert "ec2-general-purpose" in ids
        assert "s3-research-bucket" in ids


class TestParameterParsing:
    def test_required_params_have_no_default(self, registry):
        tpl = registry.get_template("ec2-general-purpose")
        required = [p for p in tpl.parameters if p.required]
        for p in required:
            assert p.default is None, f"{p.name} is required but has default={p.default}"

    def test_optional_params_have_default(self, registry):
        tpl = registry.get_template("ec2-general-purpose")
        optional = [p for p in tpl.parameters if not p.required]
        for p in optional:
            assert p.default is not None, f"{p.name} is optional but has no default"

    def test_ec2_required_params(self, registry):
        tpl = registry.get_template("ec2-general-purpose")
        required_names = {p.name for p in tpl.parameters if p.required}
        assert required_names == {"ProjectName", "CostCenter", "VpcId", "SubnetId"}

    def test_s3_required_params(self, registry):
        tpl = registry.get_template("s3-research-bucket")
        required_names = {p.name for p in tpl.parameters if p.required}
        assert required_names == {"ProjectName", "CostCenter"}

    def test_parameters_have_descriptions(self, registry):
        """Every parameter should have a description for the AI to explain."""
        for tpl in registry.list_templates():
            for p in tpl.parameters:
                assert p.description, f"{tpl.template_id}.{p.name} has no description"

    def test_allowed_values_parsed(self, registry):
        tpl = registry.get_template("ec2-general-purpose")
        pricing_param = next(p for p in tpl.parameters if p.name == "PricingModel")
        assert "on-demand" in pricing_param.allowed_values
        assert "spot" in pricing_param.allowed_values


class TestOutputParsing:
    def test_ec2_outputs(self, registry):
        tpl = registry.get_template("ec2-general-purpose")
        output_names = {o.name for o in tpl.outputs}
        assert "InstanceId" in output_names
        assert "SSMConnectCommand" in output_names

    def test_s3_outputs(self, registry):
        tpl = registry.get_template("s3-research-bucket")
        output_names = {o.name for o in tpl.outputs}
        assert "BucketName" in output_names
        assert "BucketArn" in output_names

    def test_all_templates_have_outputs(self, registry):
        for tpl in registry.list_templates():
            assert len(tpl.outputs) > 0, f"{tpl.template_id} has no outputs"


class TestMetadataEnrichment:
    def test_display_name_set(self, registry):
        tpl = registry.get_template("ec2-general-purpose")
        assert tpl.display_name == "General Purpose Compute (M-series)"

    def test_use_case_summary_set(self, registry):
        tpl = registry.get_template("s3-research-bucket")
        assert "object storage" in tpl.use_case_summary.lower()

    def test_prerequisites_set(self, registry):
        tpl = registry.get_template("ec2-general-purpose")
        assert len(tpl.prerequisites) > 0
        assert "VPC" in tpl.prerequisites[0]

    def test_no_prerequisites_for_s3(self, registry):
        tpl = registry.get_template("s3-research-bucket")
        assert tpl.prerequisites == []

    def test_related_templates_set(self, registry):
        tpl = registry.get_template("ec2-general-purpose")
        assert "research-vpc" in tpl.related_templates

    def test_all_templates_have_description(self, registry):
        for tpl in registry.list_templates():
            assert tpl.description, f"{tpl.template_id} has no description"

    def test_all_templates_have_enrichment(self, registry):
        """Every template should have metadata enrichment defined."""
        for tpl in registry.list_templates():
            assert tpl.display_name, f"{tpl.template_id} has no display_name"
            assert tpl.use_case_summary, f"{tpl.template_id} has no use_case_summary"


class TestIngressCidrHardening:
    """Ingress CIDR parameters (SSH on EC2; SSH + DCV on ParallelCluster) must
    reject open and near-open ranges in the template itself, so the rule holds
    for every deployment path: console, AWS CLI, Service Catalog and the MCP
    server. CloudFormation's AllowedPattern must match the whole value, hence
    re.fullmatch. Checked on every template so a new template can't reintroduce
    the old pattern, which accepted any /0 (e.g. 1.2.3.4/0) and /1.
    """

    INGRESS_CIDR_PARAMS = {"SSHAllowedIps", "AllowedIps"}
    REJECT = ["0.0.0.0/0", "1.2.3.4/0", "0.0.0.0/1", "128.0.0.0/1", "10.0.0.0/7"]
    ACCEPT = ["", "203.0.113.10/32", "198.51.100.0/24", "128.10.0.0/16", "18.0.0.0/8"]

    def _params(self, registry):
        found = [(t.template_id, p) for t in registry.list_templates()
                 for p in t.parameters if p.name in self.INGRESS_CIDR_PARAMS]
        # 5 EC2 templates (SSHAllowedIps) + ParallelCluster (AllowedIps)
        assert len(found) == 6, found
        return found

    @pytest.mark.parametrize("value", REJECT)
    def test_open_cidrs_rejected(self, registry, value):
        import re
        for tid, p in self._params(registry):
            assert not re.fullmatch(p.allowed_pattern, value), f"{tid}.{p.name} accepts {value}"

    @pytest.mark.parametrize("value", ACCEPT)
    def test_scoped_cidrs_accepted(self, registry, value):
        import re
        for tid, p in self._params(registry):
            assert re.fullmatch(p.allowed_pattern, value), f"{tid}.{p.name} rejects {value}"

    def test_no_template_text_recommends_open_cidr(self, registry):
        # Parameter descriptions and constraint messages are what users and the
        # agent read when choosing a value; none may suggest 0.0.0.0/0.
        for tid, p in self._params(registry):
            text = f"{p.description} {p.constraint_description or ''}"
            assert "0.0.0.0/0" not in text, f"{tid}.{p.name}: {text}"
        pcluster = (Path(__file__).parent.parent.parent / "templates" / "compute"
                    / "parallelcluster-hpc.yaml").read_text(encoding="utf-8")
        rules = pcluster.split("\nRules:", 1)[1].split("\nResources:", 1)[0]
        assert "0.0.0.0/0" not in rules
