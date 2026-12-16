---
status: accepted
date: 2026-09-15
subsystem: templates/storage, templates/compute, templates/ml
supersedes:
related: [0010-ec2-storage-decoupled-opt-in, 0014-s3files-mount-race-and-ownership]
---

# 0015 - Disable S3 Versioning on All Buckets

## Context

Every S3 bucket created by ResearchStack had `VersioningConfiguration: Status:
Enabled` — the `s3-research-bucket` durable store, the S3 Files backing buckets
created by the five EC2 templates and `s3-files.yaml`, and the SageMaker Studio
bucket. None of them had a lifecycle rule to expire noncurrent versions.

That combination caused two real problems, both observed in practice:

1. **Teardown friction for researchers.** A versioned bucket that still contains
   objects cannot be deleted by CloudFormation — the stack delete returns an
   opaque `DELETE_FAILED`, and clearing it requires a version-aware delete of
   every object version *and* every delete marker (a plain `aws s3 rm` does not
   suffice). This surfaced repeatedly during testing and teardown; it is a poor
   experience for the target user, who is a researcher, not a platform engineer.

2. **Silent version pile-up on the S3 Files backing buckets.** S3 Files is a
   POSIX filesystem over S3; ordinary edit-heavy workloads rewrite files
   constantly, and with versioning on (and no expiry) every rewrite created a
   retained version — accruing storage cost for an "undo" nobody asked for on
   what is effectively working/scratch storage.

The countervailing benefit of versioning is recovery from accidental overwrite
or mass-delete, which matters most for a durable "primary data store."

## Decision

**Remove `VersioningConfiguration` from all ResearchStack buckets** (versioning
defaults to off/suspended). Applied to all 8 templates that define a bucket:
`s3-research-bucket`, `s3-files`, `sagemaker-studio`, and the five EC2 templates.

Rationale for going fully off rather than the "versioning + short noncurrent
expiry" middle ground:

- **Simplicity for the user is the priority.** The primary user is a researcher.
  A teardown that just works, with no version-loop and no confusing
  `DELETE_FAILED`, is worth more to them than an infrequently-used recovery
  window.
- For **S3 Files backing buckets** versioning is close to pure downside
  (per-rewrite versions, cost, teardown pain) since the mount is single-instance
  working storage, not the archival system of record.
- For the **durable `s3-research-bucket`**, the ResearchStack workflow generally
  treats the bucket as a landing/sync target from compute rather than the sole
  irreplaceable original, and researchers can enable versioning themselves or
  rely on their institution's backup posture if they need it.

This is a deliberate reversal of a security-relevant default (the "enable
versioning on data buckets" best practice), recorded here so it is a conscious
choice, not drift.

## Consequences

**Positive:**
- Stack deletion is straightforward: an empty or lightly-populated non-versioned
  bucket deletes cleanly, and there are no accumulated versions/delete markers to
  purge first.
- No silent noncurrent-version storage cost, especially on S3 Files buckets.
- Simpler, more predictable behavior for non-expert users.

**Negative / trade-offs:**
- **No recovery from accidental overwrite or mass-delete.** If a script
  overwrites or deletes research data in a bucket, it is not recoverable via S3
  versioning. This is the real cost of the decision and the reason it warrants an
  ADR. Users for whom this matters should enable versioning deliberately (and
  pair it with a noncurrent-version lifecycle rule) or ensure external backups.
- Divergence from the common "versioned data bucket" security baseline; security
  reviewers should be aware this is intentional.

## Alternatives Considered

- **Keep versioning, add a noncurrent-version expiry lifecycle rule (e.g.
  7-30 days).** This was the recommended middle ground: it preserves
  overwrite/mass-delete recovery within a window while keeping teardown easy and
  bounding cost. Rejected in favor of maximum simplicity for the researcher
  audience, but it remains the natural path to revisit if data-loss incidents
  occur — reintroduce versioning with expiry rather than versioning alone.
- **Keep versioning only on `s3-research-bucket` (the durable store), off on S3
  Files buckets.** A role-based split. Rejected for consistency and simplicity —
  one predictable behavior across all buckets is easier to reason about and
  document than a per-bucket-role rule.
- **Auto-empty buckets during `delete_stack`.** Rejected (see ADR-adjacent MCP
  guidance work): destroying a researcher's data on their behalf to make a delete
  succeed is the wrong default. The MCP delete preview instead warns the user to
  back up/migrate first; with versioning off, the manual cleanup it warns about
  is also far simpler.

## Correction (2026-09-16) — s3-files backing bucket is exempt

This decision was **over-applied**. Removing versioning from the `s3-files.yaml`
auto-created bucket broke it: `AWS::S3Files::FileSystem` **requires** its backing
bucket to be versioned and fails to create otherwise with "Your bucket must have
versioning enabled to create a file system." This surfaced in a real deployment
(the `CreateBucket` path rolled back at the FileSystem resource).

The Context above even lists "the S3 Files backing buckets ... created by
`s3-files.yaml`" as a target for removal and argued versioning there was "close
to pure downside" — that reasoning was wrong for S3 Files specifically, because
versioning is a hard service prerequisite, not an optional recovery feature.

**Fix:** versioning is re-enabled on the `s3-files.yaml` auto-created bucket
(`VersioningConfiguration: Status: Enabled`), and the `ExistingS3BucketName`
parameter description now warns that an existing bucket must already be versioned.
The rest of ADR 0015 stands — `s3-research-bucket`, `sagemaker-studio`, and the
EC2 templates' plain buckets remain non-versioned. The teardown consequence
(a versioned s3-files bucket must be emptied of all object versions before stack
deletion) is accepted as unavoidable, since S3 Files leaves no choice.
