"""Configuration loader — reads config.yaml and exposes as a validated singleton.

Precedence (highest first): environment variables, config.yaml, defaults. Env
vars let an operator set the deployment mode from the MCP client's launch
environment (e.g. mcp.json `env`) without editing the packaged config.yaml or
rebuilding from source.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# Environment variables that override config.yaml. Set these in the MCP client's
# launch env (e.g. mcp.json `env`) to flip modes without touching the package.
_ENV_DEPLOYMENT_MODE = "RESEARCHSTACK_DEPLOYMENT_MODE"
_ENV_DELETION_PROTECTION = "RESEARCHSTACK_DELETION_PROTECTION"
_ENV_SC_REGION = "RESEARCHSTACK_SC_REGION"
_ENV_SC_PORTFOLIO_ID = "RESEARCHSTACK_SC_PORTFOLIO_ID"
_ENV_SC_ACCESS_MODE = "RESEARCHSTACK_SC_ACCESS_MODE"


def _env_bool(value: str) -> bool:
    """Parse a boolean from an environment-variable string."""
    return value.strip().lower() in ("1", "true", "yes", "on")


def _default_portfolios_dir() -> Path:
    """Resolve the portfolios dir (bundled in a packaged install, repo root in dev)."""
    from core.data_paths import resolve_data_dir
    return resolve_data_dir("portfolios")


@dataclass(frozen=True)
class ServiceCatalogConfig:
    region: str = "us-east-1"
    portfolio_id: str | None = None
    # How the deployer discovers products, which decides which SC API surface it
    # calls:
    #   "end-user" (default) — the caller is a researcher in a spoke account with
    #     an access principal on a SHARED portfolio (e.g. the AWS-managed
    #     AWSServiceCatalogEndUserAccess permission set). Discovery uses the
    #     end-user APIs (search_products), which is what those principals are
    #     granted. This is the common ResearchStack deployment model.
    #   "admin" — the caller has portfolio-admin visibility (typically running in
    #     the hub account, or an admin role). Discovery uses search_products_as_admin
    #     and can auto-discover the portfolio by name via list_portfolios.
    access_mode: str = "end-user"
    # Directory holding the portfolio TOML(s) — the source of truth for the
    # template_id -> SC product display-name mapping. Resolves to the bundled
    # copy in a packaged install, or service-catalog/portfolios/ in the repo for
    # local dev. Override if the institution restructured.
    portfolios_dir: Path = field(default_factory=lambda: _default_portfolios_dir())


@dataclass(frozen=True)
class ServerConfig:
    deployment_mode: str = "direct"
    deletion_protection: bool = False
    service_catalog: ServiceCatalogConfig = field(default_factory=ServiceCatalogConfig)

    def __post_init__(self):
        if self.deployment_mode not in ("direct", "service-catalog"):
            raise ValueError(
                f"Invalid deployment_mode: '{self.deployment_mode}'. "
                "Must be 'direct' or 'service-catalog'."
            )
        if self.deployment_mode == "service-catalog" and not self.service_catalog.region:
            raise ValueError(
                "service_catalog.region is required when deployment_mode is 'service-catalog'."
            )
        if self.service_catalog.access_mode not in ("end-user", "admin"):
            raise ValueError(
                f"Invalid service_catalog.access_mode: '{self.service_catalog.access_mode}'. "
                "Must be 'end-user' or 'admin'."
            )


_config: ServerConfig | None = None


def get_config() -> ServerConfig:
    """Load and return the server configuration (singleton).

    Values resolve with precedence: environment variables > config.yaml >
    dataclass defaults. Read once and cached — the MCP process launches with
    its env already set, so changing a value requires a server restart (same as
    editing config.yaml).
    """
    global _config
    if _config is not None:
        return _config

    # Start from config.yaml if present, else an empty mapping (defaults). A
    # missing file is not a special case: env vars and defaults apply the same
    # way whether or not the file exists.
    config_path = Path(__file__).parent.parent / "config.yaml"
    if config_path.exists():
        with open(config_path, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    else:
        raw = {}

    sc_raw = raw.get("service_catalog", {}) or {}

    # Layer env-var overrides on top of the file/default values.
    deployment_mode = os.environ.get(_ENV_DEPLOYMENT_MODE) or raw.get("deployment_mode", "direct")

    deletion_protection = raw.get("deletion_protection", False)
    if _ENV_DELETION_PROTECTION in os.environ:
        deletion_protection = _env_bool(os.environ[_ENV_DELETION_PROTECTION])

    sc_region = os.environ.get(_ENV_SC_REGION) or sc_raw.get("region", "us-east-1")
    sc_portfolio_id = (
        os.environ.get(_ENV_SC_PORTFOLIO_ID) or sc_raw.get("portfolio_id") or None
    )
    sc_access_mode = (
        os.environ.get(_ENV_SC_ACCESS_MODE) or sc_raw.get("access_mode", "end-user")
    )

    sc_config = ServiceCatalogConfig(
        region=sc_region,
        portfolio_id=sc_portfolio_id,
        access_mode=sc_access_mode,
    )

    _config = ServerConfig(
        deployment_mode=deployment_mode,
        deletion_protection=deletion_protection,
        service_catalog=sc_config,
    )
    return _config
