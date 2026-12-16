---
status: accepted
date: 2026-11-20
subsystem: deployment/cli, docs
supersedes:
related: [0008-genai-mcp-server, 0009-mcp-server-data-bundling, 0019-mcp-stack-ownership-scoping]
---

# 0022 - Remove the deploy.sh Helper and params/ Files

## Context

ResearchStack shipped `deploy.sh`, a 261-line Bash wrapper around
`aws cloudformation create-stack`, plus 10 JSON parameter files in `params/`. The files
used a script-specific format (short template keys such as `ec2-gp`), so they only
worked with the script.

Three other deployment paths now cover the same needs:

- The CloudFormation console, which offers dropdowns for VPCs, subnets and instance types.
- The MCP server, which validates parameters, picks capabilities and tags stacks it
  manages (ADR 0019).
- Service Catalog, for governed multi-account use.

The script was one more path to keep in step with every template change: template
keys, capabilities and the parameter files. Users who want scripted deployments can
use `aws cloudformation deploy` directly.

## Decision

Remove `deploy.sh` and `params/`, and every reference to them in the READMEs, MCP
server docs and code comments. The Templates README shows a plain
`aws cloudformation deploy` example in place of the script.

## Alternatives Considered

- **Keep `deploy.sh`.** Rejected because of the ongoing maintenance for a path the
  console, the MCP server and the AWS CLI already cover.
- **Keep `params/` as example parameter files.** Rejected because the format only
  works with the script, and a converted copy would be another set of files that drifts
  from the templates.

## Consequences

- Deployment paths are the console (or AWS CLI), the MCP server, and Service Catalog.
- ADRs 0009 and 0019 mention `deploy.sh`. ADRs are immutable, so those mentions stay
  and are historical. Where they say "console / `deploy.sh` users", read it as console
  and AWS CLI users.
- Anyone who scripted against `deploy.sh` switches to `aws cloudformation deploy`,
  passing `CAPABILITY_IAM CAPABILITY_NAMED_IAM` (and `CAPABILITY_AUTO_EXPAND` for
  ParallelCluster).
