# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""IAM launch role for a Service Catalog product.

Creates a role that SC assumes to launch CloudFormation stacks on behalf of users.
One role per product for least-privilege. Always includes CloudFormationFullAccess
plus whatever managed policies the product declares.
"""

import copy
from typing import Dict, List, Optional

from aws_cdk import Aws, CfnOutput
from aws_cdk import aws_iam as iam
from constructs import Construct

from utils.resource_naming import ServiceCatalogRoleNaming


def _expand_account(value):
    """Replace "{account}" with the deploy-time account ID in a nested condition block."""
    if isinstance(value, str):
        return value.replace("{account}", Aws.ACCOUNT_ID)
    if isinstance(value, list):
        return [_expand_account(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand_account(v) for k, v in value.items()}
    return value


# Roles a launch role may pass: roles its product creates (Service Catalog stack names start
# with "SC-") and the ParallelCluster provider and cluster roles.
PASSABLE_ROLE_PATTERNS = ("SC-*", "parallelcluster/*", "ParallelClusterLambdaRole-*")


# IAM actions that create or change a role's permissions. With a permissions boundary these
# only succeed on roles that carry the boundary (iam:PermissionsBoundary condition).
BOUNDED_ACTIONS = {
    "iam:CreateRole",
    "iam:PutRolePolicy",
    "iam:DeleteRolePolicy",
    "iam:AttachRolePolicy",
    "iam:DetachRolePolicy",
}


def apply_permissions_boundary(custom_policy: List[Dict], boundary_name: str) -> List[Dict]:
    """Require the boundary on role-changing statements and forbid removing it.

    Statements that mix bounded and other actions are split, so only the bounded actions
    gain the iam:PermissionsBoundary condition. "{account}" is expanded later.
    """
    boundary_arn = f"arn:aws:iam::{{account}}:policy/{boundary_name}"
    out: List[Dict] = []
    for stmt in custom_policy:
        actions = list(stmt["actions"])
        bounded = [a for a in actions if a in BOUNDED_ACTIONS]
        if stmt.get("effect", "Allow") != "Allow" or not bounded:
            out.append(stmt)
            continue
        others = [a for a in actions if a not in BOUNDED_ACTIONS]
        if others:
            out.append({**stmt, "actions": others})
        conditions = copy.deepcopy(stmt.get("conditions") or {})
        conditions.setdefault("StringEquals", {})["iam:PermissionsBoundary"] = [boundary_arn]
        out.append({**stmt, "actions": bounded, "conditions": conditions})
    out += [
        {
            "effect": "Deny",
            "actions": ["iam:DeleteRolePermissionsBoundary"],
            "resources": ["arn:aws:iam::{account}:role/*"],
        },
        {
            "effect": "Deny",
            "actions": ["iam:PutRolePermissionsBoundary"],
            "resources": ["arn:aws:iam::{account}:role/*"],
            "conditions": {"StringNotEquals": {"iam:PermissionsBoundary": [boundary_arn]}},
        },
        {
            "effect": "Deny",
            "actions": [
                "iam:CreatePolicyVersion",
                "iam:DeletePolicy",
                "iam:DeletePolicyVersion",
                "iam:SetDefaultPolicyVersion",
            ],
            "resources": [boundary_arn],
        },
    ]
    return out


class LaunchRoleConstruct(Construct):
    """Creates an IAM role for SC launch constraints."""

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        product_name: str,
        portfolio_name: str,
        managed_policy_names: Optional[List[str]] = None,
        custom_policy: Optional[List[Dict]] = None,
        permissions_boundary: Optional[str] = None,
    ) -> None:
        super().__init__(scope, construct_id)

        role_name = ServiceCatalogRoleNaming.get_launch_role_name(
            product_name=product_name,
            portfolio_name=portfolio_name,
        )

        policies = list(managed_policy_names or [])
        if "AWSCloudFormationFullAccess" not in policies:
            policies.append("AWSCloudFormationFullAccess")

        # S3 access for SC template artifacts
        inline_policies: Dict[str, iam.PolicyDocument] = {
            "S3AssetsBucketAccess": iam.PolicyDocument(
                statements=[
                    iam.PolicyStatement(
                        effect=iam.Effect.ALLOW,
                        actions=["s3:GetObject"],
                        resources=["*"],
                        conditions={
                            "StringEquals": {
                                "s3:ExistingObjectTag/servicecatalog:provisioning": "true",
                            },
                        },
                    ),
                ]
            ),
        }

        # Managed policies such as AWSLambda_FullAccess grant iam:PassRole on "*". This explicit
        # deny overrides them, so a launch role can only pass the product roles it creates.
        inline_policies["PassRoleGuard"] = iam.PolicyDocument(
            statements=[
                iam.PolicyStatement(
                    effect=iam.Effect.DENY,
                    actions=["iam:PassRole"],
                    not_resources=[f"arn:aws:iam::{Aws.ACCOUNT_ID}:role/{p}" for p in PASSABLE_ROLE_PATTERNS],
                ),
            ]
        )

        if permissions_boundary and custom_policy:
            custom_policy = apply_permissions_boundary(custom_policy, permissions_boundary)

        # Custom inline policy statements from TOML
        if custom_policy:
            inline_policies["CustomPolicy"] = iam.PolicyDocument(
                statements=[
                    iam.PolicyStatement(
                        effect=iam.Effect.ALLOW if stmt.get("effect", "Allow") == "Allow" else iam.Effect.DENY,
                        actions=stmt["actions"],
                        # "{account}" expands to the account the role is created in, so the
                        # same TOML works for the hub role and the spoke StackSet roles.
                        resources=[r.replace("{account}", Aws.ACCOUNT_ID) for r in stmt["resources"]],
                        conditions=_expand_account(stmt.get("conditions")) or None,
                    )
                    for stmt in custom_policy
                ]
            )

        self.role = iam.Role(
            self,
            "LaunchRole",
            role_name=role_name,
            assumed_by=iam.ServicePrincipal("servicecatalog.amazonaws.com"),
            description=f"SC launch role for {product_name} in {portfolio_name}",
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name(name)
                for name in policies
            ],
            inline_policies=inline_policies,
        )

        CfnOutput(self, "LaunchRoleArn", value=self.role.role_arn)
