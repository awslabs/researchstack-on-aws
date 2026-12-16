# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Launch-role IAM scoping (ADR 0023).

Guards the least-privilege properties of the launch roles defined in
portfolios/research-computing.toml, and that conditions and the {account}
placeholder survive CDK synthesis.
"""

import tomllib
from pathlib import Path

import pytest
from aws_cdk import App, Environment, Stack
from aws_cdk.assertions import Template

from sc_constructs.launch_role import LaunchRoleConstruct

PORTFOLIO = Path(__file__).resolve().parent.parent / "portfolios" / "research-computing.toml"
PRODUCTS = tomllib.loads(PORTFOLIO.read_text(encoding="utf-8"))["portfolio"]["products"]
STATEMENTS = [
    (p["name"], s) for p in PRODUCTS for s in p.get("custom_policy", [])
]
IAM_WRITE = {
    "iam:CreateRole", "iam:PutRolePolicy", "iam:AttachRolePolicy", "iam:PassRole",
    "iam:CreatePolicy", "iam:CreateInstanceProfile",
}


@pytest.mark.parametrize("product,stmt", STATEMENTS, ids=lambda v: v if isinstance(v, str) else "")
def test_iam_write_actions_are_never_granted_on_all_resources(product, stmt):
    if IAM_WRITE & set(stmt["actions"]):
        assert "*" not in stmt["resources"], f"{product}: IAM write action on '*'"


@pytest.mark.parametrize("product,stmt", STATEMENTS, ids=lambda v: v if isinstance(v, str) else "")
def test_pass_role_is_limited_to_named_services(product, stmt):
    if "iam:PassRole" in stmt["actions"]:
        services = stmt.get("conditions", {}).get("StringEquals", {}).get("iam:PassedToService")
        assert services, f"{product}: iam:PassRole without iam:PassedToService"


@pytest.mark.parametrize("product,stmt", STATEMENTS, ids=lambda v: v if isinstance(v, str) else "")
def test_attach_role_policy_is_limited_to_named_policies(product, stmt):
    if "iam:AttachRolePolicy" in stmt["actions"]:
        cond = stmt.get("conditions", {})
        arns = (cond.get("ArnEquals") or cond.get("ArnLike") or {}).get("iam:PolicyARN")
        assert arns, f"{product}: iam:AttachRolePolicy without iam:PolicyARN"


@pytest.mark.parametrize("product,stmt", STATEMENTS, ids=lambda v: v if isinstance(v, str) else "")
def test_role_and_policy_resources_are_name_scoped(product, stmt):
    if IAM_WRITE & set(stmt["actions"]):
        for res in stmt["resources"]:
            assert res.startswith("arn:aws:iam::{account}:"), f"{product}: {res}"
            assert not res.endswith("/*") or any(
                token in res for token in ("SC-*", "ParallelCluster", "parallelcluster")
            ), f"{product}: {res}"


@pytest.mark.parametrize("product,stmt", STATEMENTS, ids=lambda v: v if isinstance(v, str) else "")
def test_no_service_wildcard_actions(product, stmt):
    wild = [a for a in stmt["actions"] if a.endswith(":*")]
    assert not wild, f"{product}: wildcard actions {wild}"


WRITE_PREFIXES = ("Create", "Delete", "Update", "Put")


@pytest.mark.parametrize("product,stmt", STATEMENTS, ids=lambda v: v if isinstance(v, str) else "")
def test_sagemaker_and_sso_write_actions_are_resource_scoped(product, stmt):
    # These actions support resource-level permissions; "*" would let the launch role
    # change or delete resources it did not create. sso:CreateApplication and
    # sagemaker:CreateDomain are scoped to ARNs and conditions too.
    writes = [
        a for a in stmt["actions"]
        if a.split(":")[0] in ("sagemaker", "sso") and a.split(":")[1].startswith(WRITE_PREFIXES)
    ]
    if writes:
        assert "*" not in stmt["resources"], f"{product}: {writes} on '*'"


def test_sagemaker_domain_changes_require_the_managed_by_tag():
    sm = next(p for p in PRODUCTS if p["name"] == "sagemaker-studio")
    for stmt in sm["custom_policy"]:
        if {"sagemaker:DeleteDomain", "sagemaker:UpdateDomain"} & set(stmt["actions"]):
            assert stmt["conditions"]["StringEquals"]["aws:ResourceTag/ManagedBy"] == ["ResearchStack"]
        if "sagemaker:CreateDomain" in stmt["actions"]:
            assert stmt["conditions"]["StringEquals"]["aws:RequestTag/ManagedBy"] == ["ResearchStack"]


def test_iam_full_access_is_not_attached_to_any_launch_role():
    for p in PRODUCTS:
        assert "IAMFullAccess" not in p.get("launch_role_policies", []), p["name"]


def _synth(custom_policy):
    app = App()
    stack = Stack(app, "T", env=Environment(account="123456789012", region="us-east-1"))
    LaunchRoleConstruct(
        stack, "LR", product_name="p", portfolio_name="pf",
        managed_policy_names=["AmazonS3FullAccess"], custom_policy=custom_policy,
    )
    return Template.from_stack(stack)


def _custom_statements(template):
    role = next(iter(template.find_resources("AWS::IAM::Role").values()))
    policies = {p["PolicyName"]: p for p in role["Properties"]["Policies"]}
    return policies["CustomPolicy"]["PolicyDocument"]["Statement"]


def test_conditions_and_account_placeholder_survive_synthesis():
    stmts = _custom_statements(_synth([{
        "actions": ["iam:PassRole"],
        "resources": ["arn:aws:iam::{account}:role/SC-*"],
        "conditions": {"StringEquals": {"iam:PassedToService": ["ec2.amazonaws.com"]}},
    }, {
        "actions": ["iam:AttachRolePolicy"],
        "resources": ["arn:aws:iam::{account}:role/SC-*"],
        "conditions": {"ArnLike": {"iam:PolicyARN": ["arn:aws:iam::{account}:policy/SC-*"]}},
    }]))
    assert stmts[0]["Condition"] == {"StringEquals": {"iam:PassedToService": ["ec2.amazonaws.com"]}}
    # The account stays a token so the same TOML works in the hub and in StackSet spoke accounts.
    account_arn = {"Fn::Join": ["", ["arn:aws:iam::", {"Ref": "AWS::AccountId"}, ":role/SC-*"]]}
    assert stmts[0]["Resource"] == account_arn
    policy_arn = {"Fn::Join": ["", ["arn:aws:iam::", {"Ref": "AWS::AccountId"}, ":policy/SC-*"]]}
    assert stmts[1]["Condition"]["ArnLike"]["iam:PolicyARN"] == [policy_arn]


def test_statement_without_conditions_has_no_condition_block():
    stmts = _custom_statements(_synth([{"actions": ["events:ListRules"], "resources": ["*"]}]))
    assert "Condition" not in stmts[0]
