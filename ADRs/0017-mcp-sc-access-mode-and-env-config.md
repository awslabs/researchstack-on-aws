---
status: accepted
date: 2026-09-16
subsystem: mcp-server/config, mcp-server/deployer
supersedes:
related: [0008-genai-mcp-server, 0001-service-catalog-simplification]
---

# 0017 - MCP Service Catalog End-User Access Mode and Env-Var Config Overrides

## Context

The MCP server can deploy either directly via CloudFormation (`direct` mode) or
through an institution's Service Catalog portfolio (`service-catalog` mode). Two
problems surfaced when trying to actually turn on SC mode against a portfolio
that had already been deployed from this repo:

**1. Deployment mode was only settable in the packaged `config.yaml`.**
`get_config()` read `deployment_mode` (and the SC region/portfolio) solely from
`config.yaml`, which lives *inside* the installed package. Users run the server
via `uvx` from a git/PyPI source, so the running server is a cached build, not
the user's working tree. There was no way to flip modes from the one file a user
can freely edit — their MCP client config (`mcp.json`) — without editing the
shared repo's `config.yaml` and rebuilding for everyone.

**2. `SCDeployer` assumed portfolio-admin access, but the real users are
end users in spoke accounts.** Product discovery called `search_products_as_admin`
(scoped to a portfolio ID), and portfolio auto-discovery called `list_portfolios`.
Both are **admin-side** APIs. In this project's actual deployment model, the
portfolio is created in a hub account and *shared* to spoke accounts via an OU,
with access granted to principals like the AWS-managed
`AWSServiceCatalogEndUserAccess` permission set (and a custom Researcher role).
Those principals:

- are granted the **end-user** APIs (`search_products`, `list_launch_paths`,
  `provision_product`), not `search_products_as_admin`; and
- do not see a *shared* (imported) portfolio via `list_portfolios` — that returns
  portfolios the account *owns*, so name-based auto-discovery would fail in a
  spoke.

So a researcher provisioning from their own spoke account — the whole point of
the SC sharing model, and where resources should land — would hit AccessDenied
on discovery even though they can provision the products fine from the console.
Running the MCP with hub-admin credentials "works" but lands all resources in the
hub account and only exercises the admin path, so it neither matches nor
validates the intended model.

## Decision

**1. Environment variables override `config.yaml`, with precedence
env > yaml > default.** `get_config()` now layers env vars on top of the file
(and applies them even when no `config.yaml` exists, so a packaged install with
no bundled config still honors them):

- `RESEARCHSTACK_DEPLOYMENT_MODE`
- `RESEARCHSTACK_DELETION_PROTECTION`
- `RESEARCHSTACK_SC_REGION`
- `RESEARCHSTACK_SC_PORTFOLIO_ID`
- `RESEARCHSTACK_SC_ACCESS_MODE`

This lets an operator flip modes entirely from `mcp.json`'s `env` block — the
file they can edit — without touching the packaged `config.yaml` or rebuilding.
`deletion_protection` is parsed with explicit presence + boolean handling so
"set to false" is distinguishable from "not set".

**2. `SCDeployer` is end-user-first via a new `access_mode`
(`end-user` default, `admin` optional).**

- **`end-user`** (default) discovers products with `search_products` — the
  API a researcher's access principal is granted on a shared portfolio. It
  returns a flat `ProductViewSummaries` list of everything the caller can see,
  is *not* portfolio-scoped, and needs no portfolio ID. Products are matched by
  display name (ResearchStack product display names are distinct). Auto-discovery
  via `list_portfolios` is never called in this mode.
- **`admin`** retains the original `search_products_as_admin` path scoped to a
  portfolio ID (with `list_portfolios` name-based auto-discovery), for a caller
  with portfolio-admin visibility — typically running in the hub account.

The lifecycle APIs (`list_launch_paths`, `list_provisioning_artifacts`,
`provision_product`, `update`, `terminate`, `describe`) are end-user-callable and
unchanged in both modes. The "product not found" error now names sharing/
acceptance as the likely cause in end-user mode instead of a portfolio ID.

The default is `end-user` because that is the common ResearchStack model: a
researcher deploying into their own spoke account from a portfolio shared to them.

## Consequences

**Positive:**
- A researcher on a spoke account can use SC mode with just three env vars in
  `mcp.json` (`RESEARCHSTACK_DEPLOYMENT_MODE=service-catalog`, `SC_REGION`,
  `SC_ACCESS_MODE=end-user`) — no portfolio ID, no admin access, and resources
  land in their own account through the admin-defined launch role.
- Mode is now controllable from the user-editable `mcp.json` rather than the
  packaged `config.yaml`, so different users can run different modes off the same
  build.
- The code now matches the sharing model the `service-catalog/` CDK actually sets
  up, instead of assuming hub-admin.

**Negative / trade-offs:**
- **`AWS_PROFILE` must target the spoke account** in end-user mode. This is a
  correctness requirement, not a default we can enforce — pointing it at the hub
  silently changes where resources land. Documented; not code-guarded.
- Config is read once and cached (singleton), so changing an env var requires a
  server restart — same behavior as editing `config.yaml`, so no new surprise.
- **Not yet validated against a live shared portfolio with a real non-admin
  principal.** The end-user path is built to the documented `search_products`
  API shape and covered by unit tests against a stub, but whether a specific
  institution's permitted principals can call the full
  `search_products` → `list_launch_paths` → `provision_product` chain without a
  policy gap must be confirmed with a live read-only check before relying on it.

## Alternatives Considered

- **Edit `config.yaml` and rebuild (no code change).** Rejected as the primary
  mechanism: it bakes the mode into the shared repo for every user and requires a
  cache refresh/rebuild to take effect. Kept as a valid path for setting an
  institution-wide default, but env vars are the per-user control.
- **Auto-detect access mode at runtime** (try the admin API, fall back to the
  end-user API on AccessDenied). Rejected: it makes an extra live call whose
  failure mode is a permissions error that is slow and noisy to catch reliably,
  and it hides a deliberate operational choice behind implicit behavior. An
  explicit `access_mode` with an `end-user` default is clearer and testable.
- **Fix auto-discovery to use `list_accepted_portfolio_shares` in a spoke.**
  Partially addresses the problem (finding the portfolio) but not the core one:
  `search_products_as_admin` itself is the admin API an end-user principal isn't
  granted. Switching to `search_products` removes the need for portfolio-scoped
  discovery entirely, so the pinned/auto-discovered portfolio ID is only needed
  in admin mode.
