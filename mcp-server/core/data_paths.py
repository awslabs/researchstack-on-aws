"""Resolves the server's runtime data directories (templates, docs, portfolios).

The server needs static data (CloudFormation templates, docs, portfolio TOMLs)
that lives at the repo root — outside the `mcp-server/` package. Two layouts:

1. **Packaged install (uvx/wheel):** a build hook copies the data into
   `mcp-server/researchstack_data/` so it ships inside the wheel. This is the
   authoritative location at runtime for an installed server.
2. **Local dev (running from source):** no bundled copy exists; the data is read
   directly from the repo root, so template/doc edits are picked up instantly
   with no rebuild.

`resolve_data_dir` checks the bundled location first, then falls back to the
repo-root layout. See ADR 0009.
"""

from pathlib import Path

# mcp-server/core/data_paths.py -> parents[1] = mcp-server/
_MCP_SERVER_DIR = Path(__file__).resolve().parents[1]
# -> parents[2] = repo root
_REPO_ROOT = Path(__file__).resolve().parents[2]

_BUNDLED_ROOT = _MCP_SERVER_DIR / "researchstack_data"


def resolve_data_dir(name: str) -> Path:
    """Resolve a runtime data directory by logical name.

    name is one of: "templates", "docs", "portfolios".

    Returns the bundled path if present (packaged install), otherwise the
    repo-root path (local dev). Returns the repo-root path even if it doesn't
    exist, so callers get a consistent (possibly-empty) Path rather than None.
    """
    bundled = _BUNDLED_ROOT / name
    if bundled.exists():
        return bundled
    return _repo_fallback(name)


def _repo_fallback(name: str) -> Path:
    """The repo-root location for a data dir when no bundled copy exists."""
    if name == "portfolios":
        return _REPO_ROOT / "service-catalog" / "portfolios"
    # templates, docs
    return _REPO_ROOT / name
