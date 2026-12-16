# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""StackSet template that deploys the permissions boundary policy into target accounts."""

from constructs import Construct

from sc_constructs.base_stackset_template import BaseStacksetTemplate
from sc_constructs.permissions_boundary import PermissionsBoundaryConstruct


class PermissionsBoundaryStacksetTemplate(BaseStacksetTemplate):
    """Synthesizes a CFN template that creates the boundary policy in target accounts."""

    def __init__(self, scope: Construct, id: str, props: dict, **kwargs) -> None:
        super().__init__(scope, id, props, **kwargs)
        PermissionsBoundaryConstruct(self, "PermissionsBoundary", name=self.props["permissions_boundary"])
