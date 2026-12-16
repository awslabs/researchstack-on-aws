# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""IAM permissions boundary shared by the products' roles (ADR 0025).

The policy document lives in policies/permissions-boundary.json. The hub account gets it
from the portfolio stack and spoke accounts get it from a StackSet, both through this
construct, so every account has the same policy under the same name.
"""

import json
from pathlib import Path
from typing import Any

from aws_cdk import Aws
from aws_cdk import aws_iam as iam
from constructs import Construct

BOUNDARY_DOCUMENT = Path(__file__).resolve().parent.parent / "policies" / "permissions-boundary.json"


def _expand_account(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace("{account}", Aws.ACCOUNT_ID)
    if isinstance(value, list):
        return [_expand_account(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand_account(v) for k, v in value.items()}
    return value


def load_boundary_document(name: str) -> dict:
    """Return the boundary policy with the account and its own name filled in.

    The boundary refers to itself: a role under it may only create or change roles that
    carry the same boundary, so the cap propagates to every role created downstream.
    """
    text = BOUNDARY_DOCUMENT.read_text(encoding="utf-8").replace("BOUNDARY_NAME", name)
    return _expand_account(json.loads(text))


class PermissionsBoundaryConstruct(Construct):
    """Creates the permissions boundary managed policy in the current account."""

    def __init__(self, scope: Construct, construct_id: str, *, name: str) -> None:
        super().__init__(scope, construct_id)
        self.policy = iam.ManagedPolicy(
            self,
            "Boundary",
            managed_policy_name=name,
            description="ResearchStack permissions boundary: caps what roles created by "
            "Service Catalog products can do. Managed by the ResearchStack portfolio stack.",
            document=iam.PolicyDocument.from_json(load_boundary_document(name)),
        )
