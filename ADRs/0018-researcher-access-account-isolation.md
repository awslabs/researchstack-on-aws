---
status: superseded
date: 2026-11-13
subsystem: examples/researcher-policy, access-control
supersedes:
related: [0001-service-catalog-simplification]
---

# 0018 - Researcher Access Boundary: Account Isolation, Not Tag Scoping

## Context

`examples/researcher-policy.json` is the reference IAM policy for a custom
"Researcher" IAM Identity Center permission set. Commit `712b6f5` (2026-05-20)
removed its resource scoping, so S3 data access, EC2 start/stop and SSM sessions
apply to all resources in the account. That decision was documented in the README
and Service Catalog guide ("the account boundary is the access control") but never
recorded as an ADR. A security review asked whether tag scoping
could come back.

Neither earlier scoping attempt ever worked:

- **`aws:ResourceTag/ManagedBy` on S3** only evaluates bucket tags once ABAC is
  enabled on the bucket, and ABAC is off by default for general purpose buckets.
  The condition therefore denied all S3 data access.
- **A `researchstack-*` bucket-name prefix** matched none of the template bucket
  names (`${BucketBaseName}-…`, `${ProjectName}-s3files-…`, `sagemaker-…`).

Restoring tag scoping correctly (bucket `AbacStatus: Enabled` plus tag conditions)
was evaluated and rejected because it breaks core research workflows:

- Reading public and collaborator datasets (e.g. AWS Open Data such as 1000 Genomes,
  buckets shared by other labs). These buckets don't carry the ResearchStack tag, so
  a tag-scoped `s3:GetObject` denies them.
- Buckets not created by the templates, including `ExistingS3BucketName` inputs and
  stacks deployed before ABAC was enabled.
- SSM sessions and start/stop on instances the lab created outside ResearchStack.

## Decision

The primary access boundary for researchers is the **AWS account**: one account per
lab or research group, with IAM Identity Center permission sets granting access.
Within that account, `researcher-policy.json` grants broad data and instance access
because everything in the account belongs to the lab. We do not tag-scope S3, EC2 or
SSM in the reference policy.

The policy still removes grants that serve no purpose. `sagemaker:CreatePresignedDomainUrl`,
`CreateApp` and `DeleteApp` were removed: the SageMaker Studio template uses
`AuthMode: SSO`, and presigned domain URLs only work in IAM auth mode. Service
Catalog actions remain scoped to the caller's own provisioned products
(`servicecatalog:userLevel = self`) and CloudFormation actions to `SC-*` stacks.

## Consequences

- Institutions must follow the one-account-per-lab model for this policy to be
  appropriate. Placing multiple labs in one shared account gives every researcher
  access to every lab's data and instances. The README and Service Catalog guide
  state this.
- Institutions that need shared multi-lab accounts must write their own tag- or
  ABAC-scoped policy, and enable `AbacStatus: Enabled` on buckets for S3 tag
  conditions to take effect.
- No template changes are required.

## Alternatives considered

- **Full tag scoping with S3 ABAC.** Rejected: breaks reads of public and
  collaborator datasets and of non-template buckets.
- **Hybrid: broad reads, tag-scoped writes, deletes, start/stop and sessions.**
  Limits the blast radius of mistakes or a misled AI agent acting under researcher
  credentials. Deferred: more moving parts (bucket ABAC on every template, tagging
  for non-template resources), and the account boundary already contains the
  damage. Revisit if institutions commonly share accounts across labs.
