---
status: accepted
date: 2026-07-24
subsystem: mcp-server, packaging
supersedes:
related: [0008-genai-mcp-server]
---

# 0009 - MCP Server Runtime Data Bundling

## Context

The MCP server (ADR 0008) needs three static data inputs at runtime: the
CloudFormation `templates/`, the `docs/` (for guidance), and the Service Catalog
portfolio TOML(s) (for SC-mode product mapping). All three live at the repo root,
**outside** the `mcp-server/` directory, because they are shared with the
standalone / console / `deploy.sh` users.

The server is distributed via `uvx --from git+ssh://...#subdirectory=mcp-server`,
which builds a wheel from only the `mcp-server/` subdirectory. The original code
read these inputs by walking up the filesystem (`Path(__file__).parent.parent.parent
/ "templates"`), which resolves correctly when running from the repo tree but
**not** in the packaged install — the data was never included in the wheel. The
result: `list_templates` returned an empty catalog, `get_guidance` returned
nothing, and SC product mapping failed. The bug was invisible in local dev and
was missed because the original packaging verification only confirmed the server
*launched*, not that the packaged install had data.

## Decision

Bundle the static data into the wheel at build time and read it from the
installed package location, with a repo-root fallback for local development.

- **Build hook** copies `../templates`, `../docs`, and `../service-catalog/
  portfolios/*.toml` into `mcp-server/researchstack_data/` when the wheel is
  built. This directory is gitignored — an ephemeral build artifact regenerated
  from the repo root each build. There is one source of truth (the repo root);
  no committed second copy, so no source-tree drift.
- **Runtime resolver** reads the bundled location first (packaged install) and
  falls back to the repo root (running from source). Packaged installs use a
  consistent versioned snapshot; local dev reads live repo files for instant
  iteration.
- **SC mode** treats the live Service Catalog API as the source of truth for
  what products actually exist in an institution's (possibly customized)
  portfolio; the bundled TOML is a naming hint and fallback. Custom portfolios
  therefore do not depend on the public repo's bundled TOML.

## Consequences

**Positive:**
- The packaged server works offline, starts instantly, and needs no network,
  auth, or external fetch to read its own data.
- Data versions with the code — the wheel is a reproducible, consistent snapshot.
- One source of truth in the repo; the bundled copy is derived, never hand-maintained.
- Local dev keeps working unchanged via the fallback.

**Negative / trade-offs:**
- The wheel is a snapshot: updating a template in the repo does not change an
  already-installed server until it is rebuilt/refreshed (`uvx --refresh` or a
  new version). This is the normal packaging/versioning contract, not a defect.
- A build hook adds a small amount of build-time machinery.

## Alternatives Considered

- **Runtime-fetch from GitHub/GitLab** — rejected. Introduces a network
  dependency (fails in restricted/air-gapped research networks), version skew
  between code and data, auth complexity (contradicts the zero-credential-surface
  property from ADR 0008), and rate-limit/latency fragility. Appropriate only for
  genuinely dynamic or user-specific data — templates/docs are static reference
  data that should version with the code.
- **Commit a second copy of templates/docs inside `mcp-server/`** — rejected.
  Two hand-maintained copies guarantee drift. The build-time copy gives the same
  bundling result without a committed duplicate.
- **Restructure so `mcp-server/` is the repo root (or move templates under it)**
  — rejected. Too invasive; breaks the standalone/console/`deploy.sh` users who
  expect `templates/` at the repo root.
- **Require users to configure a local path to the data** — rejected as the
  default; defeats the zero-setup `uvx` experience. Retained only as an optional
  override (e.g. `service_catalog.portfolios_dir`).
