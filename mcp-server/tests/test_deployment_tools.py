"""Tests for tools/deployment.py — the deployment MCP tools.

Tools are tested via their .fn callables. A moto-mocked CloudFormation client
backs a real DirectDeployer so the tools exercise the full path. The config
singleton is reset per test so deployment_mode / deletion_protection can vary.
"""

import pytest
from moto import mock_aws
import boto3

import core.config as config_module
import core.deployer as deployer_module
from core.config import ServerConfig, ServiceCatalogConfig
from core.deployer import DirectDeployer
from mcp.server.mcpserver import MCPServer
from tools.deployment import register_deployment_tools


_MINIMAL_TEMPLATE = """
AWSTemplateFormatVersion: '2010-09-09'
Parameters:
  ProjectName:
    Type: String
Resources:
  Topic:
    Type: AWS::SNS::Topic
    Properties:
      TopicName: !Ref ProjectName
Outputs:
  SSMConnectCommand:
    Description: How to connect
    Value: !Sub "aws ssm start-session --target ${Topic}"
"""


@pytest.fixture(autouse=True)
def reset_config():
    config_module._config = None
    yield
    config_module._config = None


@pytest.fixture
def set_config():
    """Factory to set the config singleton for a test."""
    def _set(deployment_mode="direct", deletion_protection=False):
        config_module._config = ServerConfig(
            deployment_mode=deployment_mode,
            deletion_protection=deletion_protection,
            service_catalog=ServiceCatalogConfig(region="us-east-1"),
        )
    return _set


@pytest.fixture
def tools(monkeypatch, tmp_path, set_config):
    """Register deployment tools with a moto-backed deployer.

    We substitute a minimal-but-deployable template in place of the real
    s3-research-bucket entry. Note: this stub is NOT the real S3 template — it
    creates an SNS topic and exposes an SSMConnectCommand output purely so we
    can exercise the tools' deploy/status/connect/update/delete logic and the
    connection-guidance parsing. The template *contents* are a test harness,
    not a representation of what s3-research-bucket actually provisions.
    """
    set_config()

    # Write a minimal deployable template and point a registry entry at it
    tpl_file = tmp_path / "test-connectable.yaml"
    tpl_file.write_text(_MINIMAL_TEMPLATE)

    from core.template_registry import get_registry, TemplateInfo, ParameterInfo, OutputInfo
    registry = get_registry()
    # Swap the s3-research-bucket template to point at our minimal file
    original = registry.get_template("s3-research-bucket")
    patched = TemplateInfo(
        template_id="s3-research-bucket",
        category="storage",
        display_name=original.display_name,
        description=original.description,
        file_path=str(tpl_file),
        parameters=[
            ParameterInfo(name="ProjectName", type="String", description="x", required=True),
        ],
        outputs=[OutputInfo(name="SSMConnectCommand", description="connect")],
        use_case_summary=original.use_case_summary,
        prerequisites=original.prerequisites,
        related_templates=original.related_templates,
    )
    registry._catalog["s3-research-bucket"] = patched

    with mock_aws():
        cfn = boto3.client("cloudformation", region_name="us-east-1")
        monkeypatch.setattr(deployer_module, "get_deployer",
                            lambda region=None: DirectDeployer(cfn_client=cfn))
        # tools/deployment imports get_deployer by name — patch there too
        import tools.deployment as dep_mod
        monkeypatch.setattr(dep_mod, "get_deployer",
                            lambda region=None: DirectDeployer(cfn_client=cfn))

        mcp = MCPServer("test")
        register_deployment_tools(mcp)
        yield {name: t.fn for name, t in mcp._tool_manager._tools.items()}

    # restore
    registry._catalog["s3-research-bucket"] = original


_BUCKET_TEMPLATE = """
AWSTemplateFormatVersion: '2010-09-09'
Parameters:
  ProjectName:
    Type: String
Resources:
  DataBucket:
    Type: AWS::S3::Bucket
Outputs:
  BucketName:
    Description: The bucket
    Value: !Ref DataBucket
"""


@pytest.fixture
def tools_with_bucket(monkeypatch, tmp_path, set_config):
    """Like `tools`, but the s3-research-bucket entry points at a template that
    actually creates an AWS::S3::Bucket — so list_resources returns a bucket and
    the delete preview's data-loss warning path is exercised."""
    set_config()
    tpl_file = tmp_path / "test-bucket.yaml"
    tpl_file.write_text(_BUCKET_TEMPLATE)

    from core.template_registry import get_registry, TemplateInfo, ParameterInfo, OutputInfo
    registry = get_registry()
    original = registry.get_template("s3-research-bucket")
    registry._catalog["s3-research-bucket"] = TemplateInfo(
        template_id="s3-research-bucket",
        category="storage",
        display_name=original.display_name,
        description=original.description,
        file_path=str(tpl_file),
        parameters=[ParameterInfo(name="ProjectName", type="String", description="x", required=True)],
        outputs=[OutputInfo(name="BucketName", description="bucket")],
        use_case_summary=original.use_case_summary,
        prerequisites=original.prerequisites,
        related_templates=original.related_templates,
    )

    with mock_aws():
        cfn = boto3.client("cloudformation", region_name="us-east-1")
        monkeypatch.setattr(deployer_module, "get_deployer",
                            lambda region=None: DirectDeployer(cfn_client=cfn))
        import tools.deployment as dep_mod
        monkeypatch.setattr(dep_mod, "get_deployer",
                            lambda region=None: DirectDeployer(cfn_client=cfn))
        mcp = MCPServer("test")
        register_deployment_tools(mcp)
        yield {name: t.fn for name, t in mcp._tool_manager._tools.items()}

    registry._catalog["s3-research-bucket"] = original


class TestGenerateConfig:
    async def test_ready_when_params_present(self, tools):
        result = await tools["generate_deployment_config"]("s3-research-bucket", {"ProjectName": "p"})
        assert result["ready_to_deploy"] is True
        assert result["missing_required_params"] == []

    async def test_flags_missing_params(self, tools):
        result = await tools["generate_deployment_config"]("s3-research-bucket", {})
        assert result["ready_to_deploy"] is False
        assert "ProjectName" in result["missing_required_params"]

    async def test_unknown_template_errors(self, tools):
        result = await tools["generate_deployment_config"]("nope", {})
        assert result["error"] is True


class TestDeployStack:
    async def test_deploy_succeeds(self, tools):
        result = await tools["deploy_stack"]("s3-research-bucket", "my-stack", {"ProjectName": "genomics"})
        assert "stack_id" in result
        assert result["status"] == "CREATE_IN_PROGRESS"
        assert result["deployment_mode"] == "direct"

    async def test_deploy_missing_params_blocked(self, tools):
        result = await tools["deploy_stack"]("s3-research-bucket", "my-stack", {})
        assert result["error"] is True
        assert result["error_type"] == "validation"
        assert "ProjectName" in result["details"]["missing_required_params"]

    async def test_deploy_unknown_template(self, tools):
        result = await tools["deploy_stack"]("nope", "s", {"ProjectName": "p"})
        assert result["error"] is True


class TestStatusAndConnect:
    async def test_status_after_deploy(self, tools):
        await tools["deploy_stack"]("s3-research-bucket", "st1", {"ProjectName": "p"})
        result = await tools["check_stack_status"]("st1")
        assert result["status"] == "CREATE_COMPLETE"

    async def test_status_missing_stack(self, tools):
        result = await tools["check_stack_status"]("ghost")
        assert result["error"] is True

    async def test_connection_info(self, tools):
        await tools["deploy_stack"]("s3-research-bucket", "conn1", {"ProjectName": "p"})
        result = await tools["get_connection_info"]("conn1")
        assert "SSMConnectCommand" in result["outputs"]
        # SSM guidance should be generated from the output key
        assert any("SSM" in s for s in result["next_steps"])


class TestUpdateStack:
    async def test_update_succeeds(self, tools):
        await tools["deploy_stack"]("s3-research-bucket", "up1", {"ProjectName": "orig"})
        result = await tools["update_stack"]("up1", {"ProjectName": "changed"})
        assert result["status"] == "UPDATE_IN_PROGRESS"
        assert result["what_changed"] == {"ProjectName": "changed"}


class TestDeleteStack:
    async def test_delete_requires_confirmation_first(self, tools):
        await tools["deploy_stack"]("s3-research-bucket", "del1", {"ProjectName": "p"})
        result = await tools["delete_stack"]("del1")  # no confirm
        assert result["confirmation_required"] is True
        assert "resources_to_destroy" in result

    async def test_delete_executes_with_confirm(self, tools):
        await tools["deploy_stack"]("s3-research-bucket", "del2", {"ProjectName": "p"})
        result = await tools["delete_stack"]("del2", confirm=True)
        assert result["status"] in ("DELETE_IN_PROGRESS", "DELETE_COMPLETE")

    async def test_deletion_protection_blocks(self, tools, set_config):
        set_config(deletion_protection=True)
        result = await tools["delete_stack"]("anything", confirm=True)
        assert result["error"] is True
        assert result["error_type"] == "permission_denied"

    async def test_delete_missing_stack_errors(self, tools):
        # Ownership is verified before deleting, so a missing stack is reported.
        result = await tools["delete_stack"]("ghost", confirm=True)
        assert result["error"] is True

    async def test_delete_preview_warns_about_s3_data(self, tools_with_bucket):
        # A stack containing an S3 bucket must warn about data loss and the
        # versioned-bucket-blocks-delete gotcha before the user confirms.
        await tools_with_bucket["deploy_stack"]("s3-research-bucket", "del-data", {"ProjectName": "p"})
        result = await tools_with_bucket["delete_stack"]("del-data")  # preview only
        assert "data_warning" in result
        dw = result["data_warning"].lower()
        assert "back up or migrate" in dw
        assert "delete_failed" in dw  # the versioned-bucket gotcha, surfaced up front

    async def test_delete_preview_no_data_warning_without_storage(self, tools):
        # The default stub stack (SNS topic only) must NOT emit a data warning.
        await tools["deploy_stack"]("s3-research-bucket", "del-nodata", {"ProjectName": "p"})
        result = await tools["delete_stack"]("del-nodata")
        assert "data_warning" not in result


class TestOwnershipScoping:
    """Agent-facing behavior when it names a stack ResearchStack didn't create:
    a clear not_managed error, and the stack is left untouched."""

    @pytest.fixture
    def foreign_stack(self, tools):
        # Same moto backend as the tools; created directly, so it has no
        # ResearchStack ownership tag.
        cfn = boto3.client("cloudformation", region_name="us-east-1")
        cfn.create_stack(
            StackName="prod-payments",
            TemplateBody=_MINIMAL_TEMPLATE,
            Parameters=[{"ParameterKey": "ProjectName", "ParameterValue": "payments"}],
        )
        return cfn

    @pytest.mark.parametrize("tool,args,kwargs", [
        ("check_stack_status", ("prod-payments",), {}),
        ("get_connection_info", ("prod-payments",), {}),
        ("update_stack", ("prod-payments", {"ProjectName": "x"}), {}),
        ("delete_stack", ("prod-payments",), {}),
        ("delete_stack", ("prod-payments",), {"confirm": True}),
    ])
    async def test_foreign_stack_refused(self, tools, foreign_stack, tool, args, kwargs):
        result = await tools[tool](*args, **kwargs)
        assert result["error"] is True
        assert result["error_type"] == "not_managed"
        assert "prod-payments" in result["message"]
        status = foreign_stack.describe_stacks(StackName="prod-payments")["Stacks"][0]["StackStatus"]
        assert status == "CREATE_COMPLETE"

    async def test_deployed_stack_still_manageable(self, tools):
        await tools["deploy_stack"]("s3-research-bucket", "ours", {"ProjectName": "p"})
        assert (await tools["check_stack_status"]("ours"))["status"] == "CREATE_COMPLETE"


class TestErrorPaths:
    async def test_deploy_duplicate_stack_rejected(self, tools):
        """Deploying the same stack name twice → CFN rejects → aws_rejected error."""
        await tools["deploy_stack"]("s3-research-bucket", "dup", {"ProjectName": "p"})
        result = await tools["deploy_stack"]("s3-research-bucket", "dup", {"ProjectName": "p"})
        assert result["error"] is True
        assert result["error_type"] == "aws_rejected"

    async def test_update_nonexistent_stack_errors(self, tools):
        result = await tools["update_stack"]("ghost", {"ProjectName": "x"})
        assert result["error"] is True
        assert result["error_type"] == "aws_rejected"

    async def test_connection_info_missing_stack(self, tools):
        result = await tools["get_connection_info"]("ghost")
        assert result["error"] is True


class TestConnectionGuidance:
    def test_guidance_for_various_outputs(self):
        from tools.deployment import _connection_guidance
        # SSH + bucket + filesystem + domain each produce a step
        steps = _connection_guidance({
            "SSHConnectCommand": "ssh ...",
            "BucketName": "b",
            "EfsFileSystemId": "fs-1",
            "DomainId": "d-1",
        })
        joined = " ".join(steps)
        assert "SSH" in joined
        assert "S3 bucket" in joined
        assert "filesystem" in joined
        assert "SageMaker" in joined

    def test_guidance_fallback(self):
        from tools.deployment import _connection_guidance
        steps = _connection_guidance({"SomeRandomOutput": "x"})
        assert len(steps) == 1  # fallback message

    def test_ssm_guidance_includes_login_user(self):
        # When the instance is reachable via SSM, guidance must tell the user to
        # switch to the default login user (ec2-user/ubuntu) — SSM lands as
        # ssm-user, but the mounted storage is owned by the login user, so
        # writing as ssm-user re-creates the root-owned-files problem.
        from tools.deployment import _connection_guidance
        steps = _connection_guidance({"SSMConnectCommand": "aws ssm start-session ..."})
        joined = " ".join(steps).lower()
        assert "ec2-user" in joined and "ubuntu" in joined
        assert "ssm-user" in joined
        assert "/mnt/s3files" in joined


class TestCredentialErrorHandling:
    """Every deployment tool must surface expired/missing credentials as a
    friendly permission_denied message, not a raw exception. We inject a
    deployer whose calls raise NoCredentialsError and assert each tool catches it."""

    @pytest.fixture
    def creds_failing_tools(self, monkeypatch, set_config):
        from botocore.exceptions import NoCredentialsError

        set_config()

        class _CredsFailingDeployer:
            def create(self, *a, **k): raise NoCredentialsError()
            def status(self, *a, **k): raise NoCredentialsError()
            def outputs(self, *a, **k): raise NoCredentialsError()
            def update(self, *a, **k): raise NoCredentialsError()
            def delete(self, *a, **k): raise NoCredentialsError()
            def list_resources(self, *a, **k): raise NoCredentialsError()

        import tools.deployment as dep_mod
        monkeypatch.setattr(dep_mod, "get_deployer", lambda region=None: _CredsFailingDeployer())

        mcp = MCPServer("test")
        register_deployment_tools(mcp)
        return {name: t.fn for name, t in mcp._tool_manager._tools.items()}

    async def test_deploy_stack_handles_creds(self, creds_failing_tools):
        # Pass all required params (ProjectName + CostCenter) so we get PAST
        # validation and reach the credential-failing deployer.
        result = await creds_failing_tools["deploy_stack"](
            "s3-research-bucket", "s", {"ProjectName": "p", "CostCenter": "grant-1"})
        assert result["error"] is True
        assert result["error_type"] == "permission_denied"

    async def test_check_status_handles_creds(self, creds_failing_tools):
        result = await creds_failing_tools["check_stack_status"]("s")
        assert result["error_type"] == "permission_denied"

    async def test_connection_info_handles_creds(self, creds_failing_tools):
        result = await creds_failing_tools["get_connection_info"]("s")
        assert result["error_type"] == "permission_denied"

    async def test_update_handles_creds(self, creds_failing_tools):
        result = await creds_failing_tools["update_stack"]("s", {"ProjectName": "x"})
        assert result["error_type"] == "permission_denied"

    async def test_delete_handles_creds(self, creds_failing_tools):
        result = await creds_failing_tools["delete_stack"]("s", confirm=True)
        assert result["error_type"] == "permission_denied"
