---
status: accepted
date: 2026-09-15
subsystem: templates/compute, templates/storage, mcp-server, docs
supersedes:
related: [0010-ec2-storage-decoupled-opt-in, 0014-s3files-mount-race-and-ownership, 0015-disable-s3-versioning]
---

# 0016 - Fully Decouple S3 Storage from the EC2 Templates

## Context

ADR 0010 decoupled storage from compute in principle (storage became opt-in, off
by default). But one coupling remained: the EC2 templates still had a
`SharedStorageBucketName` parameter that, when set, made the *compute* stack
create a full S3 Files stack inline — an S3 bucket, bucket policy, IAM role, S3
Files filesystem, security group, and mount target (the `AutoS3*` resources).

That single convenience feature was the root cause of a recurring stream of
problems, each of which we kept patching in isolation:

- **Versioning (ADR 0015)** was messy to reason about partly because a data
  bucket lived inside a compute stack.
- **Teardown failures**: deleting the *instance* stack tried to delete the
  *bucket*, which fails on a non-empty bucket (`DELETE_FAILED`).
- **The mount race (ADR 0014)** required a Metadata ordering guard specifically
  because the compute stack was creating and then racing its own mount target.
- **"Existing bucket" confusion**: `SharedStorageBucketName` only ever created a
  *new* bucket; there was no way to point the EC2 template at an existing bucket
  and get a mount, which surprised users who expected three symmetric options.
- A **latent IAM bug**: the `s3files:Client*` mount permissions were granted only
  on the `AutoCreateS3Files` condition, so mounting an *existing* S3 Files
  filesystem via `S3FilesFileSystemId` had no permission to mount.

The common thread: the EC2 template was trying to be a storage template too.

## Decision

**Remove the `SharedStorageBucketName` auto-create path from all five EC2
templates.** The compute templates now only ever *mount or reference* storage
that already exists, via three parameters:

- `S3FilesFileSystemId` — mount an existing S3 Files filesystem at `/mnt/s3files`
- `EfsFileSystemId` — mount an existing EFS filesystem at `/mnt/efs`
- `S3BucketName` — CLI read/write to an existing plain bucket (no mount)

Creating an S3 Files filesystem is now solely the job of the `s3-files.yaml`
template, which already supports wrapping a **new or existing** bucket
(`ExistingS3BucketName`) and outputs a `FileSystemId`. This delivers the three
intended storage options cleanly, with no new parameters:

1. CLI to an existing bucket → `S3BucketName`
2. Mount an existing S3 Files filesystem → `S3FilesFileSystemId`
3. Mount a bucket (new or existing) via a new S3 Files setup → deploy
   `s3-files.yaml`, pass its `FileSystemId` to `S3FilesFileSystemId`

Removed from each EC2 template: the `SharedStorageBucketName` parameter, the
`AutoCreateS3Files` condition, the six `AutoS3*` resources, the Instance/SpotFleet
Metadata ordering guard (no longer needed — nothing is created to race), the
`SharedStorageBucket` output, and the interface metadata entries.

**Fixed in passing:** `S3FilesAccessPolicy` is re-gated from `AutoCreateS3Files`
to `HasS3Files`, so the mount-existing path now gets the `s3files:Client*`
permissions it previously lacked.

MCP `recommend_templates` guidance and the docs (`templates/README.md`,
`faq.md`, `cost-optimization-guide.md`) were updated to describe the
deploy-storage-first model and the existing-bucket recipe.

## Consequences

**Positive:**
- Eliminates an entire class of coupling bugs (teardown, versioning, mount race)
  at the source rather than patching each. The `AutoS3*` machinery and the
  ordering guard are simply gone — net *less* template code.
- The three storage options are now symmetric and predictable; the
  existing-bucket case works via `s3-files.yaml`.
- Storage lifecycle is independent of the instance: delete/recreate the instance
  without touching data.
- Fixes the latent mount-existing IAM permission gap.

**Negative / trade-offs:**
- **Breaking change**: `SharedStorageBucketName` no longer exists. Anyone using it must switch to the
  two-step deploy. Before public release only the maintainer used it, so the
  blast radius was minimal.
- **One more deploy step** for "I want a fresh mounted filesystem": deploy
  `s3-files.yaml`, then the instance — instead of one parameter. Judged worth it;
  the user already does multi-step deploys (VPC first), the MCP server can
  orchestrate ordering, and the guidance/README spell out the recipe.

## Alternatives Considered

- **Add an `ExistingSharedBucketName` / `UseExistingBucket` boolean to the EC2
  templates** so `SharedStorageBucketName` could accept an existing bucket.
  Rejected: it keeps the bucket coupled inside the compute stack (so the
  teardown/versioning/mount-race problems persist) and adds parameter surface —
  treating the symptom, not the coupling.
- **Keep the auto-create path and just fix the pieces individually** (versioning,
  ordering guard, IAM gate). Rejected: that is what led here — each fix addressed
  a symptom of the coupling. Removing the coupling removes the class.
