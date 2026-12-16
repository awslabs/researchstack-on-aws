---
status: accepted
date: 2026-11-20
subsystem: service-catalog/config, service-catalog/assets
supersedes:
related: [0001-service-catalog-simplification, 0017-mcp-sc-access-mode-and-env-config, 0018-researcher-access-account-isolation]
---

# 0021 - Service Catalog Single-Account Mode

## Context

The Service Catalog layer assumed hub-and-spoke: `framework_config.yaml` required an
`organization_id`, which the assets stack uses to grant member accounts read access
to the template bucket. Accounts with no Organization (Workshop Studio event accounts,
sandboxes used for evaluation) could not deploy it, because validation failed before
synthesis.

Everything else already worked in one account. The portfolio, products, launch roles
and launch constraints are created in the hub, and `access_principals` grants access in
the hub. OU sharing and the launch-role StackSets only run when `share_target_ous` is
non-empty.

## Decision

Make `organization_id` optional.

- An empty `organization_id` is valid. A non-empty value must still match `o-...`.
- If `available_ous` is non-empty, `organization_id` is required. Portfolio
  `share_target_ous` must be a subset of `available_ous`, so this one check covers
  portfolio sharing as well.
- The assets stack adds the org-wide read statement only when `organization_id` is set.

## Alternatives Considered

- **Put a placeholder org ID in the config.** This works, because an allow statement for
  a nonexistent org matches nothing, but it teaches a hack and hides the intent.
- **Share the portfolio by account ID.** That is not needed when the hub is also the
  consumer. Sharing outside an Organization also requires each recipient to accept the
  share and to have launch roles deployed by some other mechanism. Revisit only if a
  customer needs to share outside their Organization.

## Consequences

- The governance layer can run in a single Workshop Studio or sandbox account, for
  evaluation and for workshops.
- In this mode researchers launch products in the hub account, which goes against the
  account-per-lab model (ADR 0018). The Service Catalog guide labels the mode as
  evaluation only.
- Validated in a non-production account on 2026-11-20: `cdk deploy` with no Organization
  or OUs; products provisioned through the console API and through the MCP server in
  `service-catalog` mode; CloudTrail showed `CreateStack` called by the product's launch
  role; `cdk destroy` left no resources behind.
