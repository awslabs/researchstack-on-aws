---
status: superseded
date: 2026-11-13
subsystem: service-catalog/launch-roles, templates/iam
supersedes:
related: [0001-service-catalog-simplification, 0018-researcher-access-account-isolation]
---

# 0020 - Service Catalog Launch Roles Keep Broad IAM Scope (With a Documented Follow-up)

## Context

Nine products in `service-catalog/portfolios/research-computing.toml` give their
launch role `iam:CreateRole`, `PutRolePolicy`, `AttachRolePolicy`, `PassRole` and
related actions on `Resource: "*"`. Six also grant `s3files:*` and `events:*`,
SageMaker grants `sagemaker:*`, and ParallelCluster attaches `IAMFullAccess` plus
other `FullAccess` managed policies. A content security scan
rated this HIGH under IAM and Authorization, because these actions can be scoped.

The permissions exist because the templates create IAM roles (instance roles,
Lambda roles for custom resources, SageMaker execution roles). A launch role has to
be able to create exactly those roles.

## Decision

Keep the current scope for now and document it where a customer copying the file
will see it (a comment block above the products in the portfolio TOML).

Scoping `iam:*` to a role-name prefix is not available: 8 of the 10 templates that
create IAM roles let CloudFormation generate the role name. Making names
deterministic means setting `RoleName` in every template, which blocks updates that
replace a role (the cfn_nag W28 trade-off already accepted) and requires re-testing
every product in Service Catalog mode.

The risk is bounded. Only Service Catalog can assume a launch role, and only to
provision that product's template; researchers cannot call these actions directly.
The residual risk is for anyone who can change a product's template or administer
the hub account, who can use the launch role to create privileged roles. Hub
account access is already administrator-level (see ADR 0001).

## Consequences

- The portfolio file says plainly that the launch roles are broad and what to do
  before production use.
- The scan finding stays open on this item; we explain rather than hide it.

## Follow-up (not done here)

Add a **permissions boundary** to each launch role and restrict `iam:PassRole` with
the `iam:PassedToService` condition. A boundary caps the privileges of any role the
launch role creates, regardless of its name, so it works with generated names. This
is a design change to the CDK launch-role construct and needs a test of every
product in SC mode, so it should be its own change, not part of a content review.

## Alternatives considered

- **Pin role names and scope `iam:*` to a prefix.** Rejected for the update and
  re-test cost above. The boundary approach covers the same risk better.
- **Remove the IAM permissions.** Not possible: the templates create roles.
