"""Hatchling build hook — bundles the server's runtime data into the wheel.

The server's static data (CloudFormation templates, docs, portfolio TOMLs) lives
at the repo root, one level ABOVE this `mcp-server/` package. A wheel built from
`mcp-server/` alone would not include them, so the packaged (uvx) server would
find no templates. This hook copies that data into `researchstack_data/` at build
time so it ships inside the wheel. See ADR 0009.

`researchstack_data/` is gitignored — it is regenerated from the repo root on
every build, so there is one source of truth (the repo root) and no committed copy.
"""

import shutil
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


# Source (repo-root) -> destination (inside the package) for each data dir.
_MCP_SERVER_DIR = Path(__file__).parent
_REPO_ROOT = _MCP_SERVER_DIR.parent
_BUNDLE_DIR = _MCP_SERVER_DIR / "researchstack_data"

_COPIES = [
    (_REPO_ROOT / "templates", _BUNDLE_DIR / "templates"),
    (_REPO_ROOT / "docs", _BUNDLE_DIR / "docs"),
    (_REPO_ROOT / "service-catalog" / "portfolios", _BUNDLE_DIR / "portfolios"),
]


class ResearchStackDataBundler(BuildHookInterface):
    """Copies repo-root data into researchstack_data/ before the wheel is built."""

    PLUGIN_NAME = "researchstack-data-bundler"

    def initialize(self, version, build_data):
        # Start clean so stale files never linger in the bundle.
        if _BUNDLE_DIR.exists():
            shutil.rmtree(_BUNDLE_DIR)
        _BUNDLE_DIR.mkdir(parents=True)

        for src, dst in _COPIES:
            if not src.exists():
                raise FileNotFoundError(
                    f"Build hook expected data at {src} but it was not found. "
                    f"The wheel must be built from within the researchstack repo tree."
                )
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

        # researchstack_data/ is included in the wheel via force-include in
        # pyproject.toml (it must, since the dir is gitignored). The hook's job
        # is only to create it fresh from the repo root before file collection.
