---
status: accepted
date: 2026-12-11
subsystem: service-catalog/launch-roles, templates/iam
supersedes: 0020-sc-launch-role-iam-scope
related: [0020-sc-launch-role-iam-scope, 0021-sc-single-account-mode, 0023-researcher-policy-tag-scoped-writes, 0025-permissions-boundary]
---

# 0024 - Launch Roles Scoped to SC- Names, Services and Actions

## Context

ADR 0020 kept launch-role IAM broad (`iam:*` on `*`, `s3files:*`, `events:*`,
`sagemaker:*`, and `IAMFullAccess` for ParallelCluster). It reasoned that generated role
names give no stable prefix to scope to. That was wrong. CloudFormation builds a generated
physical name from the stack name, and Service Catalog stack names start with `SC-`. The
templates' roles are named `SC-<account>-pp-<id>-<LogicalId>-<random>` (verified in the
hub account). Nested stacks inherit the same prefix. The security review
asked for these permissions to be scoped.

## Decision

Scope each product's launch role as follows (`service-catalog/portfolios/research-computing.toml`):

- **Names:** role, policy and instance-profile actions apply only to `SC-*` (plus
  `ParallelClusterLambdaRole-*` and `ParallelCluster*`, `DefaultParallelCluster*`,
  `parallelcluster-*` policies for the AWS-hosted ParallelCluster provider stack).
- **`iam:AttachRolePolicy`:** limited with `iam:PolicyARN` to the AWS managed policies each
  template attaches (SSM core, Lambda basic execution, Spot Fleet tagging, SageMaker full
  access; X-Ray and the provider's own `SC-*`/`ParallelCluster*` policies for ParallelCluster).
- **`iam:PassRole`:** limited with `iam:PassedToService` to the services each template
  passes roles to (for example `ec2.amazonaws.com`, `lambda.amazonaws.com`,
  `elasticfilesystem.amazonaws.com` for S3 Files).
- **Service actions:** `s3files:*`, `events:*` and `sagemaker:*` become explicit action
  lists. S3 Files EventBridge rules are limited to `DO-NOT-DELETE-S3-Files-*`. The EC2
  templates create no S3 Files or EventBridge resources, so those grants are removed.
  `s3files:CreateFileSystem`, `events:ListRules`, the SageMaker `List*` actions and
  `sso:ListInstances`/`ListRegions` do not support resource-level permissions and stay on `*`.
- **ParallelCluster:** `IAMFullAccess` is removed. The provider's Lambda role manages
  cluster roles under `/parallelcluster/` with AWS's own scoped policy, so the launch role
  only needs the provider stack's roles and policies.
- **SageMaker:** two additions found while testing. The first domain in an account needs
  `iam:CreateServiceLinkedRole` for `sagemaker.amazonaws.com`, and domain creation now
  needs IAM Identity Center permissions (`sso:*Application*`, `sso:ListInstances`,
  `sso:ListRegions`, `kms:Decrypt` via `sso`). The old broad role failed the same way.
  Domain actions are scoped: `CreateDomain` requires `aws:RequestTag/ManagedBy`,
  `UpdateDomain`/`DeleteDomain` require `aws:ResourceTag/ManagedBy` (the template tags the
  domain), and app, space and user-profile deletes are limited to ARNs in the account.
  Identity Center write actions apply to application ARNs with `sso:ApplicationAccount` set
  to the account. (An earlier version of this change left these on `*`; a security scan
  flagged it and it was fixed before approval.)
  The execution role's fixed name (`${DomainName}-studio-role`) is dropped so it gets a
  generated `SC-` name.

The launch-role code now accepts a `conditions` block per statement and expands an
`{account}` placeholder to the account the role is created in, so the same TOML works for
the hub role and for StackSet-deployed spoke roles.

## Consequences

- Verified by provisioning and terminating each product through Service Catalog in a
  non-production test account under the scoped roles: S3 Files, EFS, FSx for Lustre, EC2
  general purpose, CPU-optimized, memory-optimized and GPU, Spot Fleet, SageMaker Studio
  (including first-time service-linked role creation), ParallelCluster with DCV (cluster
  reached `CREATE_COMPLETE`) and the Research Networking VPC. The storage bucket and budget
  alert products have no launch-role IAM changes and were not re-run.
- **Remaining risk:** `iam:PutRolePolicy` on `SC-*` roles still lets a launch role write an
  arbitrary inline policy to a role it created, and the AWS managed launch policies (for
  example `AmazonEC2FullAccess`) stay broad. Closing the first gap needs a permissions
  boundary on the created roles. It remains the follow-up from ADR 0020 and is not part of
  this change.
- The SageMaker role is replaced on update because its name changed.
- A regression test (`service-catalog/tests/test_launch_role_scoping.py`) fails if an IAM
  write action is granted on `*`, if `PassRole` or `AttachRolePolicy` lose their
  conditions, if a service wildcard returns, or if `IAMFullAccess` is attached.
- Service-linked roles that other products need in a brand-new account (for example EC2
  Spot Fleet) were not tested in a fresh account.

## Alternatives considered

- **Permissions boundary now.** Deferred: it needs a boundary policy in every spoke
  account, a change to every template with an IAM role, and tuning so products still work.
- **Fixed role names.** Not needed: the `SC-` prefix is already stable.
