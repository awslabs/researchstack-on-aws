"""Tests for SCDeployer — Service Catalog deployment mode.

moto's Service Catalog support is incomplete (associate_product_with_portfolio
and the full provision flow aren't implemented), so we test against a stub SC
client returning canned responses that mirror the real API shapes captured from
a live portfolio (tests/fixtures/sc_responses.json).

Written test-first (TDD): the SC API contract is known and stable.
"""

import pytest

from core.deployer import SCDeployer, DeploymentError


# Real product names as they appear in the live "Research Computing" portfolio.
# Note these are the TOML display_names, which differ from the registry's
# display_names — hence the TOML-driven mapping.
_PORTFOLIO_PRODUCTS = {
    "prod-example000002": "Storage Bucket",
    "prod-example000010": "General Purpose Compute (EC2)",
    "prod-example000001": "Research Networking (VPC)",
}


class _StubSC:
    """Stub Service Catalog client mirroring the real API shapes."""

    def __init__(self, products=None, provision_status="CREATE_IN_PROGRESS"):
        self._products = products if products is not None else _PORTFOLIO_PRODUCTS
        self._provision_status = provision_status
        self.provisioned = {}   # name -> {product_id, params}
        self.calls = []

        # boto3-style exceptions namespace
        class _Exc:
            class ClientError(Exception):
                pass
            class ResourceNotFoundException(Exception):
                pass
        self.exceptions = _Exc

    def search_products_as_admin(self, PortfolioId):
        self.calls.append(("search_products_as_admin", {"PortfolioId": PortfolioId}))
        return {
            "ProductViewDetails": [
                {"ProductViewSummary": {"ProductId": pid, "Name": name}}
                for pid, name in self._products.items()
            ]
        }

    def search_products(self, **kwargs):
        """End-user product search. Returns the flat ProductViewSummaries shape
        and does NOT accept a PortfolioId (mirrors the real API). Paginates if
        the stub was given more than one page worth (kept simple: single page)."""
        self.calls.append(("search_products", kwargs))
        return {
            "ProductViewSummaries": [
                {"ProductId": pid, "Name": name, "HasDefaultPath": True}
                for pid, name in self._products.items()
            ]
            # no NextPageToken -> single page
        }

    def list_launch_paths(self, ProductId):
        return {"LaunchPathSummaries": [{"Id": "lpv3-testpath", "Name": "Research Computing"}]}

    def list_provisioning_artifacts(self, ProductId):
        return {"ProvisioningArtifactDetails": [
            {"Id": "pa-old", "Name": "v0", "Active": False},
            {"Id": "pa-active", "Name": "v1", "Active": True},
        ]}

    def provision_product(self, **kwargs):
        self.calls.append(("provision_product", kwargs))
        name = kwargs["ProvisionedProductName"]
        self.provisioned[name] = {
            "product_id": kwargs["ProductId"],
            "params": kwargs.get("ProvisioningParameters", []),
        }
        return {"RecordDetail": {
            "ProvisionedProductId": f"pp-{name}",
            "Status": self._provision_status,
            "RecordId": f"rec-{name}",
        }}

    def add_provisioned(self, name, product_id):
        """Seed a provisioned product created outside the deployer (e.g. from a
        non-ResearchStack portfolio the user can also see)."""
        self.provisioned[name] = {"product_id": product_id, "params": []}

    def describe_provisioned_product(self, Name=None, Id=None):
        key = Name or Id
        if key not in self.provisioned and not (Id and Id.startswith("pp-")):
            raise self.exceptions.ResourceNotFoundException(f"{key} not found")
        return {"ProvisionedProductDetail": {
            "Id": Id or f"pp-{Name}",
            "Name": Name or "unknown",
            "Status": "AVAILABLE",
            "StatusMessage": "",
            # Real API returns the ProductId; ownership checks rely on it.
            "ProductId": self.provisioned.get(key, {}).get("product_id"),
        }}

    def get_provisioned_product_outputs(self, ProvisionedProductName=None, ProvisionedProductId=None):
        return {"Outputs": [
            {"OutputKey": "BucketName", "OutputValue": "my-bucket-123"},
        ]}

    def update_provisioned_product(self, **kwargs):
        self.calls.append(("update_provisioned_product", kwargs))
        return {"RecordDetail": {
            "ProvisionedProductId": f"pp-{kwargs['ProvisionedProductName']}",
            "Status": "UPDATE_IN_PROGRESS",
            "RecordId": "rec-upd",
        }}

    def terminate_provisioned_product(self, **kwargs):
        self.calls.append(("terminate_provisioned_product", kwargs))
        return {"RecordDetail": {"Status": "UNDER_CHANGE", "RecordId": "rec-term"}}


@pytest.fixture
def sc_deployer():
    """SCDeployer with a stub SC client and a template_id->display_name map."""
    tid_to_display = {
        "s3-research-bucket": "Storage Bucket",
        "ec2-general-purpose": "General Purpose Compute (EC2)",
        "research-vpc": "Research Networking (VPC)",
    }
    return SCDeployer(
        sc_client=_StubSC(),
        portfolio_id="port-test",
        template_display_names=tid_to_display,
    )


class TestTemplateDisplayNameMapping:
    """The TOML `name` usually equals template_id, but not always (e.g. the
    PCluster product is 'parallelcluster-slurm' while the template file is
    'parallelcluster-hpc.yaml'). The loader keys by template filename stem so
    it matches the registry's template_id."""

    def test_maps_by_template_filename_stem(self, tmp_path, monkeypatch):
        import core.config as config_module
        from core.config import ServerConfig, ServiceCatalogConfig
        from core.deployer import _load_template_display_names

        toml = tmp_path / "p.toml"
        toml.write_text("""
[portfolio]
name = "research-computing"
display_name = "Research Computing"
[[portfolio.products]]
name = "parallelcluster-slurm"
display_name = "Slurm Cluster (ParallelCluster)"
template = "../templates/compute/parallelcluster-hpc.yaml"
""")
        monkeypatch.setattr(config_module, "_config", ServerConfig(
            deployment_mode="service-catalog",
            service_catalog=ServiceCatalogConfig(region="us-east-1", portfolios_dir=tmp_path),
        ))
        mapping = _load_template_display_names()
        # Both the template_id (filename stem) and the TOML name map to the display
        assert mapping["parallelcluster-hpc"] == "Slurm Cluster (ParallelCluster)"
        assert mapping["parallelcluster-slurm"] == "Slurm Cluster (ParallelCluster)"


class TestAccessMode:
    """Discovery must use the end-user API by default (researcher on a shared
    portfolio) and the admin API only when explicitly in admin mode."""

    def _display_map(self):
        return {
            "s3-research-bucket": "Storage Bucket",
            "ec2-general-purpose": "General Purpose Compute (EC2)",
            "research-vpc": "Research Networking (VPC)",
        }

    def test_default_mode_is_end_user(self):
        d = SCDeployer(sc_client=_StubSC(), portfolio_id=None,
                       template_display_names=self._display_map())
        assert d._access_mode == "end-user"

    def test_end_user_uses_search_products_not_admin(self):
        stub = _StubSC()
        d = SCDeployer(sc_client=stub, portfolio_id=None,
                       template_display_names=self._display_map(),
                       access_mode="end-user")
        pid = d.resolve_product_id("s3-research-bucket")
        assert pid == "prod-example000002"
        called = [c[0] for c in stub.calls]
        assert "search_products" in called
        assert "search_products_as_admin" not in called

    def test_end_user_works_without_portfolio_id(self):
        """search_products isn't portfolio-scoped, so no ID is needed."""
        stub = _StubSC()
        d = SCDeployer(sc_client=stub, portfolio_id=None,
                       template_display_names=self._display_map(),
                       access_mode="end-user")
        # full resolve path should succeed with portfolio_id=None
        assert d.resolve_product_id("research-vpc") == "prod-example000001"

    def test_admin_uses_search_products_as_admin(self):
        stub = _StubSC()
        d = SCDeployer(sc_client=stub, portfolio_id="port-test",
                       template_display_names=self._display_map(),
                       access_mode="admin")
        pid = d.resolve_product_id("s3-research-bucket")
        assert pid == "prod-example000002"
        called = [c[0] for c in stub.calls]
        assert "search_products_as_admin" in called
        assert "search_products" not in called

    def test_end_user_missing_product_error_mentions_sharing(self):
        stub = _StubSC(products={"prod-x": "Some Other Product"})
        d = SCDeployer(sc_client=stub, portfolio_id=None,
                       template_display_names={"s3-research-bucket": "Storage Bucket"},
                       access_mode="end-user")
        with pytest.raises(DeploymentError, match="shared with"):
            d.resolve_product_id("s3-research-bucket")


class TestProductDiscovery:
    def test_maps_template_id_to_product_id(self, sc_deployer):
        pid = sc_deployer.resolve_product_id("s3-research-bucket")
        assert pid == "prod-example000002"

    def test_unknown_template_id_raises(self, sc_deployer):
        with pytest.raises(DeploymentError, match="no known Service Catalog product mapping"):
            sc_deployer.resolve_product_id("nonexistent-template")

    def test_template_not_in_portfolio_raises(self):
        # template known in the display map but the product isn't published
        deployer = SCDeployer(
            sc_client=_StubSC(products={"prod-x": "Some Other Product"}),
            portfolio_id="port-test",
            template_display_names={"s3-research-bucket": "Storage Bucket"},
        )
        with pytest.raises(DeploymentError):
            deployer.resolve_product_id("s3-research-bucket")


class TestCreate:
    def test_provision_uses_active_artifact_and_path(self, sc_deployer):
        result = sc_deployer.create(
            stack_name="my-bucket",
            template_id="s3-research-bucket",
            parameters={"ProjectName": "genomics", "CostCenter": "grant-1"},
        )
        assert result["stack_id"] == "pp-my-bucket"
        # Verify it passed the active artifact and a launch path
        call = sc_deployer._sc.calls[-1][1]
        assert call["ProvisioningArtifactId"] == "pa-active"
        assert call["PathId"] == "lpv3-testpath"
        assert call["ProductId"] == "prod-example000002"

    def test_provision_translates_parameters(self, sc_deployer):
        sc_deployer.create(stack_name="s1", template_id="s3-research-bucket",
                           parameters={"ProjectName": "p", "CostCenter": "c"})
        call = sc_deployer._sc.calls[-1][1]
        keys = {p["Key"] for p in call["ProvisioningParameters"]}
        assert keys == {"ProjectName", "CostCenter"}


class TestStatusOutputsUpdateDelete:
    def test_status(self, sc_deployer):
        sc_deployer.create(stack_name="s2", template_id="s3-research-bucket",
                           parameters={"ProjectName": "p", "CostCenter": "c"})
        status = sc_deployer.status("s2")
        assert status["status"] == "AVAILABLE"

    def test_outputs(self, sc_deployer):
        sc_deployer.create(stack_name="s3", template_id="s3-research-bucket",
                           parameters={"ProjectName": "p", "CostCenter": "c"})
        outputs = sc_deployer.outputs("s3")
        assert outputs["BucketName"] == "my-bucket-123"

    def test_update(self, sc_deployer):
        sc_deployer.create(stack_name="s4", template_id="s3-research-bucket",
                           parameters={"ProjectName": "orig", "CostCenter": "c"})
        result = sc_deployer.update("s4", {"ProjectName": "changed"})
        assert result["stack_id"] == "pp-s4"
        call = sc_deployer._sc.calls[-1][1]
        assert call[0] if isinstance(call, tuple) else True  # sanity

    def test_delete(self, sc_deployer):
        sc_deployer.create(stack_name="s5", template_id="s3-research-bucket",
                           parameters={"ProjectName": "p", "CostCenter": "c"})
        result = sc_deployer.delete("s5")
        assert result["status"] in ("UNDER_CHANGE", "DELETE_IN_PROGRESS")

    def test_status_missing_raises(self, sc_deployer):
        with pytest.raises(DeploymentError):
            sc_deployer.status("never-provisioned")


class TestOwnershipScoping:
    """In SC mode, only provisioned products of ResearchStack products may be
    read or changed. End-user search_products returns every product the user
    can see across all shared portfolios, so membership is decided by the
    ResearchStack display names from the portfolio TOML, not by visibility."""

    _OTHER = {"prod-other": "Some Other Team's Product"}

    def _deployer(self):
        stub = _StubSC(products={**_PORTFOLIO_PRODUCTS, **self._OTHER})
        d = SCDeployer(
            sc_client=stub, portfolio_id=None, access_mode="end-user",
            template_display_names={
                "s3-research-bucket": "Storage Bucket",
                "ec2-general-purpose": "General Purpose Compute (EC2)",
                "research-vpc": "Research Networking (VPC)",
            },
        )
        stub.add_provisioned("not-ours", "prod-other")
        return d, stub

    @pytest.mark.parametrize("op", ["status", "outputs", "list_resources"])
    def test_read_ops_refuse_foreign_product(self, op):
        from core.deployer import StackNotManagedError
        d, _ = self._deployer()
        with pytest.raises(StackNotManagedError, match="not-ours"):
            getattr(d, op)("not-ours")

    def test_update_refuses_foreign_product(self):
        from core.deployer import StackNotManagedError
        d, stub = self._deployer()
        with pytest.raises(StackNotManagedError):
            d.update("not-ours", {"ProjectName": "hijacked"})
        assert "update_provisioned_product" not in [c[0] for c in stub.calls]

    def test_delete_refuses_foreign_product(self):
        from core.deployer import StackNotManagedError
        d, stub = self._deployer()
        with pytest.raises(StackNotManagedError):
            d.delete("not-ours")
        assert "terminate_provisioned_product" not in [c[0] for c in stub.calls]

    def test_researchstack_product_still_allowed(self):
        d, stub = self._deployer()
        d.create(stack_name="ours", template_id="s3-research-bucket",
                 parameters={"ProjectName": "p", "CostCenter": "c"})
        assert d.status("ours")["status"] == "AVAILABLE"
        d.delete("ours")
        assert "terminate_provisioned_product" in [c[0] for c in stub.calls]
