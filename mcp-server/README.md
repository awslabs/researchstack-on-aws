# ResearchStack MCP Server

An [MCP](https://modelcontextprotocol.io/) server that lets agentic tools (Kiro, Claude Desktop, and others) help researchers use ResearchStack: recommend templates for a workload, estimate real AWS costs, deploy infrastructure, and manage it — all through conversation, without needing to know CloudFormation.

It exposes the ResearchStack templates and documentation as tools an agent can call, and can deploy either directly via CloudFormation or through an institution's Service Catalog (governed) portfolio.

> **Note:** This is sample/reference code provided as-is, not production-certified software. Because it lets an AI agent deploy and delete real AWS resources under your credentials, review it and evaluate it against your organization's security and operational requirements before production use. Prefer least-privilege credentials and, for shared or production accounts, Service Catalog mode and/or `deletion_protection`.

## What it does

- **Recommends templates** for a natural-language workload ("I'm running RNA-seq on 2TB")
- **Estimates monthly cost** deterministically using the live AWS Pricing API
- **Answers questions** from the ResearchStack docs (connecting, cost optimization, data transfer, security)
- **Deploys, monitors, connects to, updates, and deletes** stacks (the full lifecycle)
- Works in **direct mode** (CloudFormation) or **Service Catalog mode** (governed launch roles), transparently

## Requirements

- Python 3.11+
- AWS credentials in your environment (see [Credentials](#credentials))
- An AWS account
- For Service Catalog mode, a ResearchStack portfolio already deployed by an admin.

## Install

You don't install this manually. Like other AWS MCP servers, it's run via [`uvx`](https://docs.astral.sh/uv/), which fetches and runs it in a cached, isolated environment on first launch — no venv or `pip install` step. You just need `uv` installed ([install guide](https://docs.astral.sh/uv/getting-started/installation/)) and the config block below.

## Credentials

**The server never stores or manages AWS credentials.** It uses whatever your environment already provides via the standard boto3 credential chain — your local profile, SSO session, or environment variables. This means zero credential surface area: the server can't leak what it never holds.

If credentials are missing or expired, tools return a clear message telling you to refresh them (e.g. `aws sso login --profile <your-profile>`), rather than a stack trace.

## Which stacks it can touch

The server only reads or changes stacks ResearchStack created, even if the agent names some other stack in the account:

- **Direct mode:** `deploy_stack` tags each stack `ManagedBy=ResearchStack`. Status, connection info, update and delete refuse any stack without that tag.
- **Service Catalog mode:** the same tools refuse any provisioned product that isn't one of the ResearchStack products in the portfolio config.

Stacks deployed from the console, the AWS CLI, or a server version before this check don't carry the stack tag. To manage one through the server, add the stack tag `ManagedBy=ResearchStack` (console: **Update stack → Use current template → Tags**).

## What the AI model sees

The server runs on your machine, but everything that passes through it is part of your conversation with the AI assistant, and the assistant sends the conversation to its model provider. That includes:

- **Tool arguments the assistant fills in:** stack names, regions and every template parameter, such as project names, cost centers, owner emails, VPC and subnet IDs, allowed IP ranges and, for ParallelCluster with DCV, the `DCVPassword`.
- **Tool results:** account IDs inside ARNs, stack names and status, CloudFormation event messages, stack outputs (instance IDs, IP addresses, bucket names, connection commands) and price estimates.

The server never reads your data in S3, EFS or FSx, and never returns AWS credentials.

If you work with controlled or regulated data (for example CUI, FERPA or HIPAA data), check that your AI assistant and model provider are approved for the identifiers and metadata above, under your institution's policy. Data stored in the resources you deploy doesn't pass through the assistant. Don't type secrets into the chat. For ParallelCluster DCV, deploy with a temporary password and change it afterwards on the head node with `sudo passwd ec2-user` (`ubuntu` on Ubuntu), or deploy that product from the console.

### Prompt injection

Text the assistant reads from other sources (web pages, documents, other MCP servers or files) can contain instructions that try to make it call tools you didn't ask for. This server limits what such an instruction can do:

- It deploys only the bundled ResearchStack templates. The assistant cannot supply a template body or URL.
- It only updates, deletes or reads stacks that ResearchStack created (see above).
- `deletion_protection: true` disables `delete_stack` entirely.

Keep `deploy_stack`, `update_stack` and `delete_stack` **off** your client's auto-approve list, as the setup examples do, so every change waits for your confirmation. Read the parameters in each confirmation prompt before you approve it. Use an AWS profile with only the permissions you need, because the server acts with whatever credentials your profile provides.

## Setup — Kiro

Add to your `.kiro/settings/mcp.json` (workspace) or `~/.kiro/settings/mcp.json` (user):

```json
{
  "mcpServers": {
    "researchstack": {
      "command": "uvx",
      "args": ["awslabs.researchstack-mcp-server@latest"],
      "env": {
        "AWS_PROFILE": "your-profile",
        "FASTMCP_LOG_LEVEL": "ERROR"
      },
      "autoApprove": [
        "list_templates",
        "get_template_details",
        "recommend_templates",
        "get_guidance",
        "estimate_cost"
      ]
    }
  }
}
```

Then ask Kiro things like *"What should I deploy for a genomics pipeline, and what will it cost?"*

The `autoApprove` list above covers the read-only tools (guidance and pricing). Deployment tools (`deploy_stack`, `update_stack`, `delete_stack`) are intentionally left off so they prompt for confirmation.

The block above is **direct mode** (deploys via CloudFormation into your own account). If your institution runs ResearchStack through a Service Catalog portfolio, use the block your operator gives you instead — see [Configuring for an institution](#configuring-for-an-institution-operators). As a researcher, the only thing you set is `AWS_PROFILE` (your account); the operator decides the deployment mode.

## Setup — Claude Desktop

Add to `claude_desktop_config.json` (Settings → Developer → Edit Config), then restart Claude Desktop:

```json
{
  "mcpServers": {
    "researchstack": {
      "command": "uvx",
      "args": ["awslabs.researchstack-mcp-server@latest"],
      "env": { "AWS_PROFILE": "your-profile", "FASTMCP_LOG_LEVEL": "ERROR" }
    }
  }
}
```

## Run from source

Until the package is on PyPI, run it straight from the public GitHub repository. `uvx` can install and run from a git source:
```json
{
  "mcpServers": {
    "researchstack": {
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/awslabs/researchstack-on-aws.git#subdirectory=mcp-server",
        "researchstack-mcp-server"
      ],
      "env": { "AWS_PROFILE": "your-profile", "FASTMCP_LOG_LEVEL": "ERROR" }
    }
  }
}
```
Once it is published to PyPI, switch to the `awslabs.researchstack-mcp-server@latest` form shown above.
## Configuration (`config.yaml`)

For single-account / open-source use, the defaults work with no changes. Institutions using Service Catalog set the SC section.

```yaml
# Deployment mode: "direct" (CloudFormation) or "service-catalog" (ProvisionProduct)
deployment_mode: direct

# Prevent AI-initiated stack deletion (default: false).
deletion_protection: false

# Only used when deployment_mode is "service-catalog"
service_catalog:
  region: us-east-1        # Region where the SC portfolio lives
  # portfolio_id: ""       # Optional: auto-discovered if omitted
  # access_mode: end-user  # "end-user" (researcher on a shared portfolio) or "admin" (portfolio owner / hub account)
```

| Field | Default | Description |
|-------|---------|-------------|
| `deployment_mode` | `direct` | `direct` uses CloudFormation; `service-catalog` provisions through a governed portfolio |
| `deletion_protection` | `false` | When `true`, `delete_stack` is blocked (use for environments where the AI shouldn't tear down resources) |
| `service_catalog.region` | `us-east-1` | Region of the SC portfolio (SC mode only) |
| `service_catalog.portfolio_id` | (auto) | Pin a specific portfolio; otherwise the ResearchStack portfolio is discovered |
| `service_catalog.access_mode` | `end-user` | `end-user`: caller is a researcher on a *shared* portfolio in a spoke account (discovery uses the end-user Service Catalog APIs — the common case). `admin`: caller has portfolio-admin visibility (typically the hub account) |

### How Service Catalog mode maps templates to products

In SC mode, the server maps a template (e.g. `ec2-general-purpose`) to its Service Catalog product by reading the portfolio TOML (`service-catalog/portfolios/*.toml`) — the source of truth for product names — then resolving that to a product ID in the portfolio. If a template isn't published as a product, the server says so clearly rather than guessing. Deployment then goes through the product's launch role (least-privilege, admin-defined).

## Configuring for an institution (operators)

This section is for whoever stands up ResearchStack for an institution — **not** for individual researchers. Researchers don't configure the deployment mode; they receive a ready-made `mcp.json` block and only set their own `AWS_PROFILE`.

There are two ways to run ResearchStack for an org, and two ways to set its configuration:

**Distribution:**
- **Public package** (`uvx awslabs.researchstack-mcp-server@latest`) — simplest; direct mode, single account. Good for an individual or a lab running in their own account.
- **Org fork** — clone this repo, edit `service-catalog/portfolios/*.toml` for your portfolio(s), deploy the portfolio (see `service-catalog/`), and have researchers run the server from your fork's source (`uvx --from <your-git-source>`). This is how you get an org-specific, Service-Catalog-governed setup.

**Setting deployment mode / access mode** — either channel works; they coexist, with **environment variables overriding `config.yaml`**:
- **Bake it into your fork's `config.yaml`** (recommended for an org fork): commit `deployment_mode: service-catalog` and the `service_catalog` block. It travels with your build; researchers inherit it and never think about mode.
- **Set environment variables** in the `mcp.json` block you distribute (useful for the public package, for testing, or to override a baked-in default). These take precedence over `config.yaml`:

| Env var | Overrides |
|---------|-----------|
| `RESEARCHSTACK_DEPLOYMENT_MODE` | `deployment_mode` (`direct` / `service-catalog`) |
| `RESEARCHSTACK_SC_ACCESS_MODE` | `service_catalog.access_mode` (`end-user` / `admin`) |
| `RESEARCHSTACK_SC_REGION` | `service_catalog.region` |
| `RESEARCHSTACK_SC_PORTFOLIO_ID` | `service_catalog.portfolio_id` |
| `RESEARCHSTACK_DELETION_PROTECTION` | `deletion_protection` (`true` / `false`) |

A ready-to-distribute **Service Catalog `mcp.json`** block for researchers (end-user mode, spoke account):

```json
{
  "mcpServers": {
    "researchstack": {
      "command": "uvx",
      "args": ["--from", "<your-org-git-source>", "researchstack-mcp-server"],
      "env": {
        "AWS_PROFILE": "your-spoke-account-profile",
        "RESEARCHSTACK_DEPLOYMENT_MODE": "service-catalog",
        "RESEARCHSTACK_SC_REGION": "us-east-1",
        "RESEARCHSTACK_SC_ACCESS_MODE": "end-user",
        "FASTMCP_LOG_LEVEL": "ERROR"
      }
    }
  }
}
```

**`AWS_PROFILE` must target the account where deployments should land** — for end-user mode that is the researcher's **spoke** account (where the portfolio is shared), not the hub. This is the one value each researcher sets for themselves.

> **Governance is enforced by IAM, not by this setting.** The deployment-mode config is a convenience/UX choice — it is *not* a security boundary. A researcher can always run raw AWS calls (or a differently-configured build) regardless of what the MCP is set to. The real control is IAM/SCPs on the researcher's principal: deny direct resource creation and grant only the Service Catalog launch role, so provisioning *must* go through the governed portfolio. Set that up in your account/OU; don't rely on the MCP mode to prevent out-of-band deploys.

## Tools

| Tool | Purpose |
|------|---------|
| `list_templates` | List available templates, optionally by category |
| `get_template_details` | Full parameters, defaults, constraints, prerequisites for a template |
| `recommend_templates` | Recommend templates for a natural-language workload |
| `get_guidance` | Answer a question from the ResearchStack documentation |
| `estimate_cost` | Estimate monthly cost from live AWS pricing |
| `generate_deployment_config` | Produce a deployment config and flag missing required params (no deploy) |
| `deploy_stack` | Deploy a template (CloudFormation or Service Catalog) |
| `check_stack_status` | Current status, recent events, and failure root-cause if it failed |
| `get_connection_info` | Access details (SSM command, URLs, mount points) after deployment |
| `update_stack` | Change parameters on a running stack (preserves the rest) |
| `delete_stack` | Delete a stack — previews resources first, requires `confirm=true` to execute |

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| "AWS credentials not found or expired" | Refresh: `aws sso login --profile <profile>` or `aws configure` |
| Server not discovered by Kiro | Ensure `uv` is installed and on PATH; check the `command` is `uvx` and the package/git source in `args` is correct |
| `uvx` can't fetch the git source | Check network access to `github.com` and that `git` is installed |
| "Template not found" | Use `list_templates` to see valid IDs |
| SC mode: "product not found in portfolio" | The template isn't published as a product — check the portfolio config, or use direct mode |
| SC mode: "Could not find a ResearchStack portfolio" | Set `service_catalog.portfolio_id` in config, or verify the portfolio is shared with your account |
| SC mode: products missing, or deploys land in the wrong account | Check `AWS_PROFILE` targets the intended account — for `end-user` access mode that's the spoke account the portfolio is shared with, not the hub |
| "Stack deletion is disabled" | An admin set `deletion_protection: true` — delete via console/CLI or ask them to disable it |
| "was not created by ResearchStack" | The stack lacks the `ManagedBy=ResearchStack` stack tag (or isn't a ResearchStack SC product). See [Which stacks it can touch](#which-stacks-it-can-touch) |

## Development

Users run the server via `uvx` (above). Contributors working *on* the server
set up a local environment:

```bash
cd mcp-server
uv venv                                   # or: python3 -m venv .venv
source .venv/bin/activate
uv pip install -e ".[dev]"                # editable install + test tooling

pytest                                    # run the suite
pytest --cov=core --cov=tools --cov-report=term-missing   # with coverage
```

Tests run fully offline — deployment uses moto-mocked CloudFormation and a stub Service Catalog client; pricing uses stubbed responses plus one captured real fixture. See `tests/MANUAL_TEST_SCRIPT.md` for validating AI (LLM) behavior, which unit tests can't cover.
