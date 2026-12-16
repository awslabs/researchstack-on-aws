---
status: accepted
date: 2026-07-24
subsystem: mcp-server, api/deployment
related: [0001-service-catalog-simplification, 0007-cost-governance-budgets-and-idle-shutdown]
---

# 0008 - GenAI Integration: ResearchStack MCP Server

## Context

Academic research has never found AWS particularly sticky. The recurring reason isn't capability — the templates already exist and work — it's cognitive overhead. A researcher who wants to run an analysis must figure out which of ~200 AWS services to use, how to configure a VPC and subnets, what an instance type means, what it will cost, and how to connect once it's running. ResearchStack lowers this bar with hardened templates and documentation, but a researcher still has to *read the docs* and *manually translate* their needs into CloudFormation parameters.

Modern AI assistants (Kiro, Claude Desktop, Amazon Quick) can collapse that translation step into a conversation — *if* they have structured, trustworthy access to ResearchStack's knowledge and deployment capabilities. The [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) is the emerging standard for exactly this: a way to expose tools, data, and actions to any MCP-compatible AI host.

The question was how to add a GenAI layer without bloating the project, duplicating AWS's pricing catalog, or building a bespoke UI we'd have to maintain.

## Decision

Add a standalone MCP server (`mcp-server/`) that exposes ResearchStack templates, documentation, cost estimation, and deployment as tools for AI assistants. The AI is the interface; the server is a thin, well-tested layer over the existing repo assets and AWS APIs.

### Why MCP (vs a custom API or embedding only in one product)

- **One backend, many frontends.** MCP is consumed by Kiro, Claude Desktop, and Amazon Quick (via MCP Actions) without per-client work. Building a custom REST API or a bespoke chat UI would mean maintaining a frontend, auth, hosting, and conversation state — competing with tools that already do this well. The MCP protocol is the abstraction layer.
- **The AI is the UX.** We don't build a UI. Researchers use whatever assistant they already have.

### Tool design: rich, intent-level tools (not thin API wrappers)

Following current guidance (Anthropic's "rich, deep tools over flat, shallow ones"), each tool maps to a *user intent* — `recommend_templates`, `estimate_cost`, `deploy_stack` — not a single API call. A tool may do several internal steps, but the AI sees one coherent action. Tools are deterministic: the LLM does the reasoning, the tools provide structured data to reason over (e.g. `recommend_templates` returns template metadata + a guidance string; it does not itself "decide").

### Knowledge base: structured file reads, no vector store

The docs corpus is small (a handful of markdown files). The server sections them by heading, indexes FAQ Q&A pairs, and does keyword-overlap matching. A vector database would be over-engineering at this size (KISS). If the corpus grows substantially, semantic search can be added behind the same `get_guidance` tool. For hosted retrieval (e.g. Amazon Quick knowledge bases), Quick does its own indexing from an S3 source — no change needed here.

### Pricing: live AWS Pricing API, not pre-computed estimates

`estimate_cost` calls the AWS Pricing API directly (session-cached) rather than shipping hardcoded price ranges that drift and mislead. Costs are accurate to published on-demand rates. Spot is presented as the on-demand price with a "60-70% savings" qualifier rather than a live spot price (which fluctuates minute to minute).

**Scope boundary:** the server prices what ResearchStack templates provision and the obvious immediate usage of them. It does **not** attempt to model AWS's entire pricing catalog. For usage-based services this is explicit — e.g. a SageMaker Studio domain is free; the server surfaces notional per-usage costs (app compute on ml instances, gp3-backed Studio storage, S3 datasets) clearly labeled "cost if used," and defers advanced SageMaker features (Feature Store, Pipelines, JumpStart, etc.) to the AWS Pricing Calculator and AWS docs/pricing MCP servers.

### Deployment: two modes behind one interface

The server supports both deployment paths through a shared deployer interface, chosen once at startup by config:

- **Direct mode** (default): `DirectDeployer` calls CloudFormation (`create_stack`, etc.). Appropriate for single accounts.
- **Service Catalog mode**: `SCDeployer` calls Service Catalog (`provision_product`, etc.), routing deployments through the governed launch roles an admin set up via the existing `service-catalog/` CDK (see ADR-0001). Researchers get least-privilege provisioning transparently.

Both deployers expose identical method names and return shapes, so the six deployment tools are mode-agnostic — the mode branch happens once in a factory, not scattered across tools.

**SC product mapping (chosen: TOML-driven, deterministic).** In SC mode the server maps a `template_id` to a Service Catalog product by reading the portfolio TOML (`service-catalog/portfolios/*.toml`) — the source of truth for product names — then resolving that display name to a product ID in the portfolio. It keys by template filename stem so it matches `template_id` even when the TOML product name differs (e.g. `parallelcluster-slurm` vs `parallelcluster-hpc`). If a template isn't published as a product, the server fails loudly ("not in portfolio") rather than guessing. Fuzzy/normalized name matching was rejected: for an action that creates billable infrastructure, silently deploying the wrong resource is far worse than a clear failure.

### Credentials: the server holds none

The server never stores or manages AWS credentials. It uses the host environment's standard boto3 credential chain (the user's local profile/SSO session). This gives it zero credential surface area — it cannot leak what it never holds — and is a deliberate security property. Missing/expired credentials produce a friendly "run `aws sso login`" message, not a stack trace.

### Safety: guarded deletion

`delete_stack` is two-step: the first call previews the resources that will be destroyed and requires an explicit `confirm=true` to execute. Admins can set `deletion_protection: true` to block AI-initiated teardowns entirely. This keeps a costly/destructive action from happening on a single ambiguous instruction.

## Consequences

**Positive:**
- Researchers go from "what should I run?" to a running, tagged, connectable resource through conversation, in any MCP-compatible assistant.
- The server is additive — it reuses the existing templates, docs, and Service Catalog layer without modifying them.
- Deterministic tools + live pricing + fail-loud deployment make it trustworthy for an action-taking tool.
- Zero credential surface area simplifies the security story.

**Negative / trade-offs:**
- **LLM behavior is non-deterministic** and can't be unit-tested. Mitigated by a manual test script (`tests/MANUAL_TEST_SCRIPT.md`) run before releases, and by steering behavior through tool descriptions rather than code.
- **Pricing API drift** is possible; guarded by a captured real fixture in tests plus periodic live verification.
- **`moto` has incomplete Service Catalog support**, so SC deployment is tested against a stub client backed by real captured API shapes rather than a full simulation.
- **The MCP ecosystem is young** and evolving (the SDK went from FastMCP to MCPServer during development). Some churn in the protocol/SDK is expected.

**Distribution:** the MCP server was held back from the public repository until a security review was complete, given its credential-adjacent and deployment surface area. The templates and Service Catalog layer were already public.

## Alternatives Considered

- **Custom web app / chat UI** — rejected: high maintenance (UI, auth, hosting, state) and competes with polished assistants that already exist. Revisit only if an embeddable institutional widget is specifically needed.
- **Embed only in Amazon Quick** — rejected as the sole path: ties the tool to one product and its subscription. MCP keeps it host-agnostic; Quick is one supported frontend among several.
- **Pre-computed pricing tables** — rejected: drifts, misleads, and creates a maintenance burden. Live API is the source of truth.
- **Fuzzy template→product name matching in SC mode** — rejected: non-determinism is dangerous for actions that provision billable infrastructure.
- **Managing account creation / landing zone** — out of scope: that's Control Tower / LZA / Research and Engineering Studio territory, owned by central IT, not this tool.
