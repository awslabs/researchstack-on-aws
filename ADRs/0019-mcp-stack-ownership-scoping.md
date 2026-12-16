---
status: accepted
date: 2026-11-13
subsystem: mcp-server/deployer, mcp-server/tools
supersedes:
related: [0008-genai-mcp-server, 0017-mcp-sc-access-mode-and-env-config, 0018-researcher-access-account-isolation]
---

# 0019 - MCP Server Only Manages Stacks ResearchStack Created

## Context

`check_stack_status`, `get_connection_info`, `update_stack` and `delete_stack`
accepted any stack name. The calling agent can be steered by untrusted content
(prompt injection), so it could name an unrelated stack in the account and the
server would read, update or delete it. Direct-mode `update_stack` also passes
`CAPABILITY_NAMED_IAM`, so it could re-deploy an unrelated stack with IAM changes.
This was threat T003 in the MCP delta threat model and item 2 in the security
review.

## Decision

The server verifies ownership before every read or change of an existing stack:

- **Direct mode:** `create` adds the stack tag `ManagedBy=ResearchStack`, the same
  key and value the templates already put on every resource, so tag propagation
  changes nothing. `status`, `outputs`, `get_parameters`/`update`, `delete` and
  `list_resources` call `describe_stacks` (which they already did) and raise
  `StackNotManagedError` if the tag is missing or has another value.
- **Service Catalog mode:** a provisioned product is owned if its `ProductId` is one
  of the ResearchStack products named in the portfolio TOML. End-user
  `search_products` returns every product the user can see across all shared
  portfolios, so visibility alone doesn't count.
- **Tools** return `error_type: "not_managed"` with an instruction not to retry,
  instead of a misleading "not found".

`StackNotManagedError` subclasses `DeploymentError`, so any caller that only
catches `DeploymentError` still refuses safely.

## Consequences

- Stacks created from the console, `deploy.sh`, or a server version before this
  change can't be managed through the server until they get the stack tag. The MCP
  README explains how to add it.
- Deleting a stack that doesn't exist now returns an error instead of a silent
  no-op, because ownership is checked first.
- The tag is not a security boundary against a principal who can tag stacks: IAM
  remains the authorization boundary. The check stops the agent from acting on
  stacks outside ResearchStack by mistake or through injected instructions.
- Verified against real AWS (s3-files and efs-shared-storage): stack tags propagate
  without errors, the tag survives `update`, and every operation refuses an
  untagged stack and leaves it unchanged.

## Alternatives considered

- **Stack-name prefix** (e.g. `researchstack-`): rejected. Users choose stack names,
  and a prefix is trivially matched by unrelated stacks.
- **Only scope update/delete:** rejected. Status and connection info expose stack
  outputs (resource IDs, connection commands) for stacks the user never asked the
  server to manage.
