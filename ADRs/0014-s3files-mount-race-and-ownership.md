---
status: accepted
date: 2026-09-15
subsystem: templates/compute
supersedes:
related: [0010-ec2-storage-decoupled-opt-in, 0012-research-vpc-default-3-azs]
---

# 0014 - Fix S3 Files First-Boot Mount Race and Mount Ownership

## Context

Two defects made opt-in storage unusable on a freshly deployed EC2 instance, and
both presented as *success*: the stack reached `CREATE_COMPLETE` and
`/mnt/s3files` existed.

**Defect 1 — first-boot mount race.** The EC2 templates create the S3 Files
filesystem and mount target, and mount the filesystem from UserData. But the
instance's UserData only referenced `AutoS3FilesFileSystem`, which creates an
implicit dependency on the *filesystem* and **not** on the *mount target*. So
CloudFormation built the instance and the mount target **in parallel**. The
mount target's DNS name does not resolve until the mount target is live, so
UserData's bounded retry (20 x 15s = 5 min) could expire first:

```
Failed to resolve "use1-az2.fs-xxxx.s3files.us-east-1.on.aws"
S3 Files mount retry 20/20, waiting 15s...
```

Measured on a live deployment, the mount target took **5m09s** to create — the
entire race window. The retry loop then **fell through and wrote the fstab entry
anyway**, leaving `/mnt/s3files` as a plain directory on the root EBS volume.

The failure mode is what makes this serious. Writes to that directory land on
the root volume and look fine until the disk fills or the instance is
terminated. It is not even cleanly silent: an unprivileged write returns
`permission denied` (the directory is root-owned), which reads like a
permissions problem. The natural next step — `sudo chown` the directory — then
converts a confusing error into genuine silent data misplacement.

**Defect 2 — mount ownership.** Independently, a *successful* mount is unusable
by the default login user. Verified on a live instance: the mount was correct
(`nfs4`, 0 retries) but the filesystem root was `root:root 755`, so
`sudo -u ec2-user touch /mnt/s3files/...` failed. `chown ec2-user:ec2-user`
resolved it. The EFS path (`/mnt/efs`) had the same missing `chown`.

Both defects affected all five EC2 templates (10 S3 Files mount sites and 10 EFS
sites, since each template has separate AL2023 and Ubuntu UserData branches).

## Decision

### 1. Order the instance after the mount target using a `Metadata` guard

`DependsOn` is the natural fix but cannot be used here: `AutoS3FilesMountTarget`
is conditional (`Condition: AutoCreateS3Files`), and `DependsOn` rejects `!If`
with `Every DependsOn value must be a string`. An unconditional `DependsOn` on a
conditional resource was **not** adopted because that behavior was unverified
and the blast radius (every deployment that does not auto-create storage) was
unacceptable for an assumption.

Instead, a conditional `!Ref` in the resource's `Metadata` creates a real
implicit dependency, and resolves to `AWS::NoValue` when the condition is false:

```yaml
Instance:
  Type: AWS::EC2::Instance
  Metadata:
    S3FilesMountTargetOrderingGuard: !If
      - AutoCreateS3Files
      - !Ref AutoS3FilesMountTarget
      - !Ref 'AWS::NoValue'
```

Applied to `Instance` on the four single-instance templates and to `SpotFleet`
on `ec2-spot-fleet.yaml` (the resource that actually launches instances).

**Verified on a live deployment:** mount target `CREATE_COMPLETE` at
`00:10:52.006`, instance `CREATE_IN_PROGRESS` at `00:10:52.544` — strictly
serialized, 0.5s apart, versus parallel before. The instance then mounted
successfully on the **first attempt (0 retries)**.

### 2. Harden the mount, and fail loudly instead of silently

- Write the `fstab` entry **before** attempting the mount, so a later
  `mount -a` or a reboot recovers with no manual steps.
- Widen the retry window from 5 to 10 minutes (40 x 15s) to absorb residual DNS
  propagation after the mount target is live.
- On total failure: log an error, `chmod 000 /mnt/s3files` so a stray write
  fails fast rather than landing on root EBS, and write
  `/mnt/S3FILES-MOUNT-FAILED.txt` explaining the state and the one-line fix.

### 3. Give the default login user ownership of successful mounts

After a successful mount, `chown` the mount root to the default user for both
`/mnt/s3files` and `/mnt/efs`. The owner is resolved at runtime with
`id -un 1000` (ec2-user on AL2023, ubuntu on Ubuntu, and correct for custom
AMIs) rather than hardcoded per OS branch.

## Consequences

**Positive:**
- Storage that reports as deployed is actually mounted and writable by the user.
- The dangerous silent-success path is removed: either the mount works, or the
  failure is loud and self-describing with the mountpoint made unwritable.
- Recovery is automatic on reboot / `mount -a` because fstab is written first.
- The EFS ownership fix removes the same class of defect on that path.

**Negative / trade-offs:**
- **Stacks take longer.** Serializing the instance after the mount target adds
  roughly the mount-target creation time (~5 min measured) to deployments that
  auto-create S3 Files. This is the correct trade: a slower deploy that works
  beats a fast one that silently doesn't.
- A 10-minute worst-case UserData wait if something is genuinely wrong.
- `chown` on the filesystem root persists on the filesystem, so an S3 Files or
  EFS filesystem shared across instances takes the ownership of whichever
  instance mounted it last. Acceptable for the single-instance workloads this
  storage is recommended for (ADR 0010); multi-user setups should manage
  permissions deliberately.
- Reliability is improved, not guaranteed: mount-target DNS propagation is
  service-side. Ordering removes the structural race and testing showed 0
  retries needed, but the retry + loud-failure path remains as the backstop.

## Alternatives Considered

- **Unconditional `DependsOn` on the conditional mount target.** Rejected:
  behavior unverified, and if CloudFormation does not ignore a false-condition
  dependency, every non-auto-storage deployment across five templates breaks.
- **`CreationPolicy` + `cfn-signal` so the stack fails when the mount fails.**
  Rejected for now. It would guarantee no false-success stack, but a transient
  propagation delay would roll back and destroy the instance, which is worse UX
  for a researcher than a loud, recoverable warning. Reconsider if the loud
  marker proves insufficient in practice.
- **A systemd retry unit to keep mounting after cloud-init exits.** Rejected as
  unnecessary complexity once ordering was fixed: with the guard in place the
  mount succeeded on the first attempt, and the fstab entry already makes reboot
  self-healing.
- **Mount by mount-target IP to bypass DNS entirely.** Rejected: relies on an
  undocumented attribute of `AWS::S3Files::MountTarget` (the type is not even in
  the cfn-lint spec yet), and efs-utils' TLS path expects the DNS name.
