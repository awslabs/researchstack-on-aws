---
status: accepted
date: 2026-12-11
subsystem: examples/researcher-policy, templates/storage
supersedes: 0018-researcher-access-account-isolation
related: [0018-researcher-access-account-isolation, 0024-launch-role-iam-scoping]
---

# 0023 - Researcher Policy: Broad Reads, Tag-Scoped Writes

## Context

ADR 0018 kept `examples/researcher-policy.json` broad (S3, EC2 start/stop and SSM
sessions on all resources) and relied on one account per lab as the boundary. It
listed a hybrid as deferred: broad reads, scoped writes, start/stop and sessions.
The security review flagged the broad write, start/stop and session
grants as HIGH and asked for that hybrid. It also accepted broad reads, which resolves
the objection in ADR 0018: reading public and collaborator datasets keeps working.

## Decision

Reads stay on `*` (`s3:GetObject`, `ListBucket`, `ec2:Describe*`). Actions that change
or reach into resources are limited to resources tagged `ManagedBy=ResearchStack`,
which every template already applies:

- `s3:PutObject` and `s3:DeleteObject` use `aws:ResourceTag/ManagedBy` on the bucket.
  The S3, S3 Files and SageMaker buckets set `AbacStatus: Enabled`, because S3 ignores
  bucket tags in IAM conditions without ABAC. The ParallelCluster bootstrap bucket is
  left without ABAC on purpose: it holds scripts that nodes run as root, so researchers
  must not be able to write to it.
- `ec2:StartInstances` and `StopInstances` use `aws:ResourceTag/ManagedBy`.
- `ssm:StartSession` uses `ssm:resourceTag/ManagedBy` on the instance, plus the
  default shell document.
- `ssm:TerminateSession` and `ResumeSession` use the AWS-documented pattern
  `ssm:resourceTag/aws:ssmmessages:session-id = ${aws:userid}`, so a researcher can
  manage only their own sessions. Session resources carry no `ManagedBy` tag, so the
  tag condition used for instances cannot apply here.

Account-per-lab stays the primary boundary. Tag scoping limits mistakes and the reach of
an AI agent acting with researcher credentials inside that account.

Verified against real AWS (a non-production test account) with a role holding this policy:
writes allowed on an ABAC-enabled tagged bucket and denied on a tagged bucket without
ABAC and on an untagged bucket; reads allowed everywhere; stop and start allowed on a
tagged instance and denied after removing the tag; `StartSession` denied on an untagged
instance and authorized on a tagged one; `TerminateInstances` always denied. IAM Access
Analyzer `validate-policy` reports no findings.

## Consequences

- **Existing buckets need ABAC enabled** before researchers can write to them:
  `aws s3api put-bucket-abac --bucket NAME --abac-status Status=Enabled`. Buckets not
  created by these templates (including `ExistingS3BucketName` inputs) stay read-only for
  researchers unless they are tagged `ManagedBy=ResearchStack` and ABAC is enabled.
- Instances launched outside the templates cannot be started, stopped or connected to by
  researchers unless tagged.
- `TerminateSession` and `ResumeSession` are not covered by the real-AWS test, because
  starting a session needs a managed instance. They follow the AWS sample policy.
- A regression test (`service-catalog/tests/test_researcher_policy.py`) fails if a scoped
  action is granted unconditionally.

## Alternatives considered

- **Bucket-name pattern with the account ID.** Rejected: IAM `*` also matches `/`, so
  object keys in other buckets could match.
- **Keep ADR 0018 as is.** Rejected: the reviewer's compromise removes its objection.
