# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Set per-portfolio defaults in product templates before they are published.

Templates that create IAM roles declare an optional PermissionsBoundaryName parameter with
an empty default, so they still deploy on their own. When a portfolio enables a permissions
boundary, researchers must not have to type its name, so the published copy of the template
gets the boundary name as the parameter default (ADR 0025). The source file is not changed.
"""

import tempfile
from pathlib import Path

MARKER = "Default: ''  # permissions-boundary-default"

_render_dir = None


def render_template(template_path: Path, boundary_name: str) -> Path:
    """Return the template to publish: the original, or a copy with the boundary default set."""
    if not boundary_name:
        return template_path
    text = template_path.read_text(encoding="utf-8")
    if MARKER not in text:
        return template_path  # template creates no IAM roles
    global _render_dir
    if _render_dir is None:
        _render_dir = Path(tempfile.mkdtemp(prefix="rs-templates-"))
    out = _render_dir / template_path.parent.name / template_path.name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text.replace(MARKER, f"Default: '{boundary_name}'", 1), encoding="utf-8")
    return out
