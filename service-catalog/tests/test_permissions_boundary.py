# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Permissions boundary (ADR 0025).

When a portfolio sets permissions_boundary, every role a product creates must carry it and
the launch roles must not be able to create or change a role without it.
"""

import json
import re
import tomllib
from pathlib import Path

import pytest
import yaml
from aws_cdk import App, Environment, Stack
from aws_cdk.assertions import Template

from sc_constructs.launch_role import BOUNDED_ACTIONS, LaunchRoleConstruct, apply_permissions_boundary
from sc_constructs.permissions_boundary import BOUNDARY_DOCUMENT, PermissionsBoundaryConstruct
from utils.template_render import MARKER, render_template

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
PORTFOLIO = tomllib.loads((ROOT / "portfolios" / "research-computing.toml").read_text(encoding="utf-8"))["portfolio"]
BOUNDARY = json.loads(BOUNDARY_DOCUMENT.read_text(encoding="utf-8"))


class _CfnLoader(yaml.SafeLoader):
    pass


def _any_tag(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return {suffix: loader.construct_scalar(node)}
    if isinstance(node, yaml.SequenceNode):
        return {suffix: loader.construct_sequence(node, deep=True)}
    return {suffix: loader.construct_mapping(node, deep=True)}


_CfnLoader.add_multi_constructor("!", _any_tag)


def _template(path):
    return yaml.load(path.read_text(encoding="utf-8"), _CfnLoader)


ROLE_TEMPLATES = sorted(
    p for p in (REPO / "templates").glob("*/*.yaml")
    if any(r.get("Type") == "AWS::IAM::Role" for r in (_template(p).get("Resources") or {}).values())
)


def test_portfolio_enables_the_boundary_for_every_product():
    assert PORTFOLIO["permissions_boundary"] == "ResearchStackBoundary"
    assert all(p.get("enforce_permissions_boundary", True) for p in PORTFOLIO["products"])


@pytest.mark.parametrize("path", ROLE_TEMPLATES, ids=lambda p: p.name)
def test_every_role_in_every_template_carries_the_boundary(path):
    t = _template(path)
    assert MARKER in path.read_text(encoding="utf-8"), "PermissionsBoundaryName default marker missing"
    assert t["Parameters"]["PermissionsBoundaryName"]["Default"] == ""
    for name, res in t["Resources"].items():
        if res["Type"] == "AWS::IAM::Role":
            assert "PermissionsBoundary" in res["Properties"], f"{path.name}:{name} has no boundary"


def test_parallelcluster_passes_the_boundary_to_the_provider_and_cluster():
    path = REPO / "templates" / "compute" / "parallelcluster-hpc.yaml"
    res = _template(path)["Resources"]
    params = res["PclusterPolicies"]["Properties"]["Parameters"]
    assert "PermissionsBoundaryPolicy" in params
    assert "CustomLambdaRole" in res["PclusterClusterProvider"]["Properties"]["Parameters"]
    assert "Iam" in res["PclusterCluster"]["Properties"]["ClusterConfiguration"]


def test_parallelcluster_extra_policy_matches_the_provider_bucket_name():
    # AWS's provider stack names its bucket from the logical ID PclusterCustomResourceBucket,
    # which CloudFormation lowercases and truncates (e.g. "...-pclustercustomresourcebu-<id>").
    path = REPO / "templates" / "compute" / "parallelcluster-hpc.yaml"
    stmts = _template(path)["Resources"]["PclusterProviderExtraPolicy"]["Properties"]["PolicyDocument"]["Statement"]
    s3 = next(s for s in stmts if any(a.startswith("s3:") for a in s["Action"]))
    patterns = [r["Sub"] for r in s3["Resource"]]
    bucket = "sc-123456789012-pp-abcdef-pclustercustomresourcebu-z7mpfwljb5xd"
    regexes = [re.compile("^" + re.escape(p.replace("arn:${AWS::Partition}:s3:::", "")).replace(r"\*", ".*") + "$")
               for p in patterns]
    assert any(r.match(bucket) for r in regexes)
    assert any(r.match(bucket + "/rsvfull/event.json") for r in regexes)


def test_render_sets_the_default_only_when_a_boundary_is_configured(tmp_path):
    src = REPO / "templates" / "storage" / "efs-shared-storage.yaml"
    assert render_template(src, "") == src
    out = render_template(src, "MyBoundary")
    assert out != src
    assert _template(out)["Parameters"]["PermissionsBoundaryName"]["Default"] == "MyBoundary"
    assert MARKER in src.read_text(encoding="utf-8"), "source template must not be modified"


ROLE_CHANGES = {"iam:CreateRole", "iam:PutRolePolicy", "iam:DeleteRolePolicy", "iam:AttachRolePolicy", "iam:DetachRolePolicy"}


def _actions(stmt):
    return set(stmt["Action"] if isinstance(stmt["Action"], list) else [stmt["Action"]])


def test_boundary_only_allows_role_changes_that_keep_the_same_boundary():
    # A role under the boundary may create or change roles only if they carry this boundary,
    # so the cap propagates to every role created downstream (e.g. by ParallelCluster).
    for stmt in BOUNDARY["Statement"]:
        if stmt["Effect"] == "Allow" and ROLE_CHANGES & _actions(stmt):
            assert stmt["Condition"]["StringEquals"]["iam:PermissionsBoundary"].endswith(":policy/BOUNDARY_NAME")


def test_boundary_never_allows_iam_wildcards_or_unscoped_writes():
    allowed = {a for s in BOUNDARY["Statement"] if s["Effect"] == "Allow" for a in _actions(s)}
    assert not [a for a in allowed if a in ("iam:*", "*") or a.startswith("iam:Create*") or a.startswith("iam:Put*")]


def test_boundary_limits_pass_role_to_product_roles_and_named_services():
    # A role runs with the permissions of the role it is passed, so passing an existing
    # unbounded role would step outside the boundary.
    stmts = [s for s in BOUNDARY["Statement"] if s["Effect"] == "Allow" and "iam:PassRole" in _actions(s)]
    assert len(stmts) == 1
    stmt = stmts[0]
    assert "*" not in json.dumps(stmt["Resource"]).replace("SC-*", "").replace("parallelcluster/*", "").replace("ParallelClusterLambdaRole-*", "")
    assert set(stmt["Condition"]["StringEquals"]["iam:PassedToService"]) <= {
        "ec2.amazonaws.com", "lambda.amazonaws.com", "spotfleet.amazonaws.com", "sagemaker.amazonaws.com"}


def test_launch_roles_deny_pass_role_outside_product_roles():
    # AWSLambda_FullAccess and similar managed policies grant iam:PassRole on "*"; the
    # explicit deny overrides them.
    app = App()
    stack = Stack(app, "T", env=Environment(account="123456789012", region="us-east-1"))
    LaunchRoleConstruct(stack, "LR", product_name="p", portfolio_name="pf", managed_policy_names=["AWSLambda_FullAccess"])
    role = next(iter(Template.from_stack(stack).find_resources("AWS::IAM::Role").values()))
    guard = next(p for p in role["Properties"]["Policies"] if p["PolicyName"] == "PassRoleGuard")["PolicyDocument"]["Statement"][0]
    assert guard["Effect"] == "Deny" and guard["Action"] == "iam:PassRole"
    allowed = json.dumps(guard["NotResource"])
    for pattern in ("role/SC-*", "role/parallelcluster/*", "role/ParallelClusterLambdaRole-*"):
        assert pattern in allowed


def test_boundary_denies_escalation_paths():
    denied = {a for s in BOUNDARY["Statement"] if s["Effect"] == "Deny" for a in _actions(s)}
    for a in ("iam:CreateUser", "iam:CreateAccessKey", "iam:CreatePolicy", "iam:CreatePolicyVersion",
              "iam:UpdateAssumeRolePolicy", "iam:DeleteRolePermissionsBoundary", "iam:PutRolePermissionsBoundary",
              "organizations:*", "cloudtrail:Stop*"):
        assert a in denied, a
    attach_deny = next(s for s in BOUNDARY["Statement"] if s.get("Sid") == "DenyAttachingPrivilegedManagedPolicies")
    assert "arn:aws:iam::aws:policy/AdministratorAccess" in attach_deny["Condition"]["ArnLike"]["iam:PolicyARN"]


def test_apply_boundary_conditions_only_role_changing_actions():
    out = apply_permissions_boundary([
        {"actions": ["iam:CreateRole", "iam:GetRole"], "resources": ["arn:aws:iam::{account}:role/SC-*"]},
        {"actions": ["iam:PassRole"], "resources": ["arn:aws:iam::{account}:role/SC-*"],
         "conditions": {"StringEquals": {"iam:PassedToService": ["ec2.amazonaws.com"]}}},
    ], "B")
    arn = ["arn:aws:iam::{account}:policy/B"]
    bounded = [s for s in out if BOUNDED_ACTIONS & set(s["actions"]) and s.get("effect", "Allow") == "Allow"]
    assert bounded and all(s["conditions"]["StringEquals"]["iam:PermissionsBoundary"] == arn for s in bounded)
    unbounded = [s for s in out if s.get("effect", "Allow") == "Allow" and not BOUNDED_ACTIONS & set(s["actions"])]
    assert all("iam:PermissionsBoundary" not in json.dumps(s.get("conditions", {})) for s in unbounded)
    assert {"iam:GetRole"} in [set(s["actions"]) for s in unbounded]


def test_apply_boundary_adds_denies_against_removing_or_editing_it():
    out = apply_permissions_boundary([{"actions": ["iam:CreateRole"], "resources": ["*"]}], "B")
    denied = {a for s in out if s.get("effect") == "Deny" for a in s["actions"]}
    assert {"iam:DeleteRolePermissionsBoundary", "iam:PutRolePermissionsBoundary",
            "iam:CreatePolicyVersion", "iam:SetDefaultPolicyVersion", "iam:DeletePolicy"} <= denied


def test_existing_conditions_are_kept_when_the_boundary_is_added():
    out = apply_permissions_boundary([{
        "actions": ["iam:AttachRolePolicy"], "resources": ["arn:aws:iam::{account}:role/SC-*"],
        "conditions": {"ArnEquals": {"iam:PolicyARN": ["arn:aws:iam::aws:policy/X"]}},
    }], "B")
    stmt = out[0]
    assert stmt["conditions"]["ArnEquals"] == {"iam:PolicyARN": ["arn:aws:iam::aws:policy/X"]}
    assert "iam:PermissionsBoundary" in stmt["conditions"]["StringEquals"]


def _launch_role_statements(boundary):
    app = App()
    stack = Stack(app, "T", env=Environment(account="123456789012", region="us-east-1"))
    LaunchRoleConstruct(stack, "LR", product_name="p", portfolio_name="pf", permissions_boundary=boundary,
                        custom_policy=[{"actions": ["iam:CreateRole"], "resources": ["arn:aws:iam::{account}:role/SC-*"]}])
    role = next(iter(Template.from_stack(stack).find_resources("AWS::IAM::Role").values()))
    return next(p for p in role["Properties"]["Policies"] if p["PolicyName"] == "CustomPolicy")["PolicyDocument"]["Statement"]


def test_launch_role_synthesizes_the_boundary_condition():
    stmts = _launch_role_statements("B")
    create = next(s for s in stmts if s["Action"] == "iam:CreateRole")
    assert "iam:PermissionsBoundary" in create["Condition"]["StringEquals"]
    assert any(s["Effect"] == "Deny" for s in stmts)


def test_launch_role_without_boundary_is_unchanged():
    stmts = _launch_role_statements(None)
    assert all("Condition" not in s for s in stmts)
    assert all(s["Effect"] == "Allow" for s in stmts)


def test_boundary_construct_creates_the_named_policy():
    app = App()
    stack = Stack(app, "T", env=Environment(account="123456789012", region="us-east-1"))
    PermissionsBoundaryConstruct(stack, "PB", name="ResearchStackBoundary")
    policies = Template.from_stack(stack).find_resources("AWS::IAM::ManagedPolicy")
    assert [p["Properties"]["ManagedPolicyName"] for p in policies.values()] == ["ResearchStackBoundary"]

