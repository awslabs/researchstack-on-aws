"""Tests for core/deployer.py — DirectDeployer against moto-mocked CloudFormation.

Written test-first (TDD): the CloudFormation contract is well-defined, so these
tests encode the expected behavior before the implementation exists.

moto intercepts boto3 CloudFormation calls in-memory — no real AWS. We deploy a
minimal real template (not a ResearchStack one) so tests are fast and don't
depend on template file contents.
"""

import pytest
from moto import mock_aws
import boto3

from core.deployer import DirectDeployer, DeploymentError


# A minimal valid CloudFormation template moto can actually "create".
_MINIMAL_TEMPLATE = """
AWSTemplateFormatVersion: '2010-09-09'
Parameters:
  ProjectName:
    Type: String
  BucketBaseName:
    Type: String
    Default: my-bucket
Resources:
  Topic:
    Type: AWS::SNS::Topic
    Properties:
      TopicName: !Ref ProjectName
Outputs:
  TopicArn:
    Description: The SNS topic ARN
    Value: !Ref Topic
"""


@pytest.fixture
def template_file(tmp_path):
    """Write the minimal template to a temp file and return its path."""
    f = tmp_path / "test-template.yaml"
    f.write_text(_MINIMAL_TEMPLATE)
    return str(f)


@pytest.fixture
def deployer():
    """DirectDeployer using a moto-mocked CFN client."""
    with mock_aws():
        client = boto3.client("cloudformation", region_name="us-east-1")
        yield DirectDeployer(cfn_client=client)


class TestCreate:
    def test_create_returns_stack_id(self, deployer, template_file):
        result = deployer.create(
            stack_name="test-stack",
            template_path=template_file,
            parameters={"ProjectName": "genomics"},
            capabilities=[],
        )
        assert "stack_id" in result
        assert result["stack_id"].startswith("arn:aws:cloudformation")

    def test_create_passes_parameters(self, deployer, template_file):
        deployer.create(
            stack_name="param-stack",
            template_path=template_file,
            parameters={"ProjectName": "myproj", "BucketBaseName": "custom"},
            capabilities=[],
        )
        status = deployer.status("param-stack")
        assert status["status"] in ("CREATE_COMPLETE", "CREATE_IN_PROGRESS")


class TestStatus:
    def test_status_of_created_stack(self, deployer, template_file):
        deployer.create("s1", {"ProjectName": "p"}, template_file, [])
        status = deployer.status("s1")
        assert status["status"] == "CREATE_COMPLETE"

    def test_status_includes_events(self, deployer, template_file):
        deployer.create("s2", {"ProjectName": "p"}, template_file, [])
        status = deployer.status("s2")
        assert "recent_events" in status
        assert isinstance(status["recent_events"], list)

    def test_status_of_missing_stack_raises(self, deployer):
        with pytest.raises(DeploymentError):
            deployer.status("does-not-exist")


class TestOutputs:
    def test_outputs_returned(self, deployer, template_file):
        deployer.create("out-stack", {"ProjectName": "p"}, template_file, [])
        outputs = deployer.outputs("out-stack")
        assert "TopicArn" in outputs
        assert outputs["TopicArn"]  # non-empty value


class TestUpdate:
    def test_update_changes_parameter(self, deployer, template_file):
        deployer.create("upd-stack", {"ProjectName": "original"}, template_file, [])
        result = deployer.update("upd-stack", {"ProjectName": "changed"})
        assert "stack_id" in result

    def test_update_preserves_unspecified_params(self, deployer, template_file):
        # Create with both params set
        deployer.create("upd2", {"ProjectName": "proj", "BucketBaseName": "keep-me"},
                        template_file, [])
        # Update only ProjectName — BucketBaseName should be preserved
        deployer.update("upd2", {"ProjectName": "newproj"})
        params = deployer.get_parameters("upd2")
        assert params["BucketBaseName"] == "keep-me"
        assert params["ProjectName"] == "newproj"


class TestDelete:
    def test_delete_returns_status(self, deployer, template_file):
        deployer.create("del-stack", {"ProjectName": "p"}, template_file, [])
        result = deployer.delete("del-stack")
        assert result["status"] in ("DELETE_IN_PROGRESS", "DELETE_COMPLETE")

    def test_list_resources(self, deployer, template_file):
        deployer.create("res-stack", {"ProjectName": "p"}, template_file, [])
        resources = deployer.list_resources("res-stack")
        assert len(resources) > 0
        assert any(r["type"] == "AWS::SNS::Topic" for r in resources)


class TestCapabilitiesMapping:
    def test_ec2_template_gets_iam_capabilities(self):
        from core.deployer import get_capabilities_for_template
        caps = get_capabilities_for_template("ec2-general-purpose")
        assert "CAPABILITY_IAM" in caps
        assert "CAPABILITY_NAMED_IAM" in caps

    def test_parallelcluster_gets_auto_expand(self):
        from core.deployer import get_capabilities_for_template
        caps = get_capabilities_for_template("parallelcluster-hpc")
        assert "CAPABILITY_AUTO_EXPAND" in caps

    def test_s3_template_no_iam_capabilities(self):
        from core.deployer import get_capabilities_for_template
        caps = get_capabilities_for_template("s3-research-bucket")
        assert caps == []


class TestErrorPaths:
    def test_create_duplicate_raises_deployment_error(self, deployer, template_file):
        deployer.create("dupe", {"ProjectName": "p"}, template_file, [])
        with pytest.raises(DeploymentError):
            deployer.create("dupe", {"ProjectName": "p"}, template_file, [])

    def test_update_missing_stack_raises(self, deployer):
        with pytest.raises(DeploymentError):
            deployer.update("ghost", {"ProjectName": "x"})

    def test_delete_missing_stack_raises(self, deployer):
        # Ownership is verified before deleting, so a missing stack is reported
        # rather than silently "succeeding" (CFN delete_stack alone is idempotent).
        with pytest.raises(DeploymentError):
            deployer.delete("ghost")

    def test_outputs_missing_stack_raises(self, deployer):
        with pytest.raises(DeploymentError):
            deployer.outputs("ghost")

    def test_list_resources_missing_stack_raises(self, deployer):
        with pytest.raises(DeploymentError):
            deployer.list_resources("ghost")


class TestOwnershipScoping:
    """The server must only read or change stacks ResearchStack created.

    When the agent names a stack the server didn't deploy (e.g. an unrelated
    production stack in the same account), every lifecycle operation refuses
    with StackNotManagedError and leaves the stack untouched. This also keeps
    update()'s CAPABILITY_NAMED_IAM away from stacks we don't own.
    """

    def _foreign_stack(self, deployer, name, tags=None):
        """Create a stack directly via CFN, bypassing the deployer (no tag)."""
        kwargs = {"StackName": name, "TemplateBody": _MINIMAL_TEMPLATE,
                  "Parameters": [{"ParameterKey": "ProjectName", "ParameterValue": name}]}
        if tags is not None:
            kwargs["Tags"] = tags
        deployer._cfn.create_stack(**kwargs)

    def test_create_tags_stack_as_managed(self, deployer, template_file):
        from core.deployer import MANAGED_TAG_KEY, MANAGED_TAG_VALUE
        deployer.create("tagged", {"ProjectName": "p"}, template_file, [])
        tags = deployer._cfn.describe_stacks(StackName="tagged")["Stacks"][0]["Tags"]
        assert {"Key": MANAGED_TAG_KEY, "Value": MANAGED_TAG_VALUE} in tags

    @pytest.mark.parametrize("op", ["status", "outputs", "get_parameters", "list_resources"])
    def test_read_ops_refuse_foreign_stack(self, deployer, op):
        from core.deployer import StackNotManagedError
        self._foreign_stack(deployer, "foreign-read")
        with pytest.raises(StackNotManagedError, match="foreign-read"):
            getattr(deployer, op)("foreign-read")

    def test_update_refuses_foreign_stack(self, deployer):
        from core.deployer import StackNotManagedError
        self._foreign_stack(deployer, "foreign-upd")
        with pytest.raises(StackNotManagedError):
            deployer.update("foreign-upd", {"ProjectName": "hijacked"})
        params = deployer._cfn.describe_stacks(StackName="foreign-upd")["Stacks"][0]["Parameters"]
        assert {"ParameterKey": "ProjectName", "ParameterValue": "foreign-upd"} in params

    def test_delete_refuses_foreign_stack_and_leaves_it(self, deployer):
        from core.deployer import StackNotManagedError
        self._foreign_stack(deployer, "foreign-del")
        with pytest.raises(StackNotManagedError):
            deployer.delete("foreign-del")
        status = deployer._cfn.describe_stacks(StackName="foreign-del")["Stacks"][0]["StackStatus"]
        assert status == "CREATE_COMPLETE"

    def test_wrong_tag_value_is_not_managed(self, deployer):
        from core.deployer import StackNotManagedError, MANAGED_TAG_KEY
        self._foreign_stack(deployer, "lookalike",
                            tags=[{"Key": MANAGED_TAG_KEY, "Value": "SomethingElse"}])
        with pytest.raises(StackNotManagedError):
            deployer.delete("lookalike")

    def test_not_managed_is_a_deployment_error(self):
        # Callers that only catch DeploymentError still get a safe refusal.
        from core.deployer import StackNotManagedError
        assert issubclass(StackNotManagedError, DeploymentError)


class TestFailureEvent:
    def test_first_failure_event_none_when_healthy(self, deployer, template_file):
        deployer.create("healthy", {"ProjectName": "p"}, template_file, [])
        assert deployer.first_failure_event("healthy") is None

    def test_first_failure_event_extracts_earliest_failure(self):
        """first_failure_event returns the EARLIEST FAILED event — the root
        cause — not a later cascading failure. moto can't simulate resource
        rollback, so we test the parsing logic with a stub client returning a
        realistic newest-first event list."""
        import datetime

        class _StubCfn:
            class exceptions:
                class ClientError(Exception):
                    pass

            def describe_stack_events(self, StackName):
                # CloudFormation returns events newest-first. The root cause
                # (S3 bucket name taken) happened first but appears last here.
                return {"StackEvents": [
                    {"LogicalResourceId": "Stack", "ResourceStatus": "ROLLBACK_COMPLETE",
                     "ResourceStatusReason": "rollback", "Timestamp": datetime.datetime(2026, 1, 1, 0, 3)},
                    {"LogicalResourceId": "Stack", "ResourceStatus": "ROLLBACK_IN_PROGRESS",
                     "ResourceStatusReason": None, "Timestamp": datetime.datetime(2026, 1, 1, 0, 2)},
                    {"LogicalResourceId": "S3Bucket", "ResourceStatus": "CREATE_FAILED",
                     "ResourceStatusReason": "bucket name already exists",
                     "Timestamp": datetime.datetime(2026, 1, 1, 0, 1)},
                    {"LogicalResourceId": "S3Bucket", "ResourceStatus": "CREATE_IN_PROGRESS",
                     "ResourceStatusReason": None, "Timestamp": datetime.datetime(2026, 1, 1, 0, 0)},
                ]}

        d = DirectDeployer(cfn_client=_StubCfn())
        failure = d.first_failure_event("failstack")
        assert failure is not None
        assert failure["resource"] == "S3Bucket"
        assert failure["status"] == "CREATE_FAILED"
        assert "already exists" in failure["reason"]


class TestFactory:
    def test_direct_mode_returns_direct_deployer(self, monkeypatch):
        import core.config as config_module
        from core.config import ServerConfig
        from core.deployer import get_deployer, DirectDeployer
        monkeypatch.setattr(config_module, "_config", ServerConfig(deployment_mode="direct"))
        with mock_aws():
            assert isinstance(get_deployer(region="us-east-1"), DirectDeployer)

    def test_sc_mode_returns_sc_deployer(self, monkeypatch):
        import core.config as config_module
        from core.config import ServerConfig, ServiceCatalogConfig
        from core.deployer import get_deployer, SCDeployer

        # Pin a portfolio_id so the factory doesn't try to discover one live.
        monkeypatch.setattr(config_module, "_config",
                            ServerConfig(deployment_mode="service-catalog",
                                         service_catalog=ServiceCatalogConfig(
                                             region="us-east-1", portfolio_id="port-test")))
        # Stub boto3 so no real SC client is created
        import core.deployer as dep_mod
        import boto3
        monkeypatch.setattr(boto3, "client", lambda *a, **k: object())
        with mock_aws():
            deployer = get_deployer()
        assert isinstance(deployer, SCDeployer)
