---
status: accepted
date: 2026-07-24
subsystem: mcp-server/tools, mcp-server/core, templates/compute
supersedes:
related: [0008-genai-mcp-server, 0012-research-vpc-default-3-azs]
---

# 0013 - MCP Pre-Deployment Instance Capacity Check

## Context

GPU instance launches fail often, and the failure is expensive in the
AI-assisted flow. Observed during MCP-driven testing of a `g7e.2xlarge`
deployment: each attempt ran ~3 minutes of IAM/stack setup, then failed at the
instance-launch step and rolled the whole stack back. Over ~15 minutes the
deploy loop burned several attempts bouncing between AZs before the assistant
diagnosed a genuine, region-wide capacity shortage (Spot placement scores of
1/10 across `us-east-1` for both `g7e` and the `g6e` fallback).

Two distinct failure modes drive this, both invisible until CloudFormation
tries:

1. **Not offered in an AZ** — `InvalidRequest` ("not supported in your requested
   Availability Zone"). Deterministic per (type, AZ).
2. **Capacity shortage** — `InsufficientInstanceCapacity` (ICE), either
   transient/single-AZ or region-wide.

ADR 0012 (default VPC to 3 AZs) addresses case 1 and the single-AZ variant of
case 2 by ensuring there is a subnet in every AZ. It explicitly does **not**
address a region-wide shortage. The remaining gap: the deploy path is
*reactive* — it discovers unavailability only by attempting a deploy and rolling
back. Nothing consults the capacity signals that AWS exposes *before* a launch.

Notably, the AI assistant eventually reached for the right signals on its own
(`describe-instance-type-offerings`, `get-spot-placement-scores`) — but only
after several failed deploys. Those signals belong *up front*.

## Decision

Add a **pre-deployment capacity check** to the MCP server: a new read-only tool
`check_instance_capacity(instance_type, region)` backed by a small
`core/capacity_client.py` (`CapacityChecker`).

It combines two **standard, public EC2 APIs** (no Amazon-internal access, no
cost — both are ordinary `ec2:Describe*`/`ec2:Get*` read permissions available
to any AWS customer):

- `DescribeInstanceTypeOfferings` (location-type = availability-zone) — which
  AZs offer the type at all (answers failure mode 1, deterministically).
- `GetSpotPlacementScores` (single-AZ) — a 1-10 likelihood that a Spot launch
  succeeds (best available proxy for failure mode 2).

The tool returns offering AZs, per-AZ Spot scores, and a bucketed verdict
(`not_offered` / `likely_available` / `constrained` / `scarce`) with a
plain-language recommendation. On a `scarce` verdict it steers the caller toward
a Capacity Reservation / EC2 Capacity Block, a different family/size, or another
region — instead of repeated blind retries.

**Design choices:**

- **Standalone tool, not baked into `deploy_stack`.** Keeps the deploy path
  simple and side-effect-free, avoids adding latency/EC2 permissions to every
  deploy, and lets the assistant decide when a pre-check is warranted (i.e. for
  GPU/scarce types). The assistant is *steered* to call it via the GPU template
  `InstanceType` description (the same MCP-surfaced-metadata channel used to fix
  storage confusion in ADR 0010 and AZ guidance in ADR 0012) rather than by
  hardcoding a call.
- **Return data + a light recommendation**, mirroring `recommend_templates`.
  The verdict is advisory; the raw offerings and scores are included so the
  assistant can reason further.

## Consequences

**Positive:**
- Converts a slow, opaque "deploy → 3-min setup → rollback → repeat" loop into a
  fast, upfront read that says where (or whether) a launch can succeed.
- Portable to the public release: both APIs are standard EC2 read calls; the
  only requirement is `ec2:DescribeInstanceTypeOfferings` and
  `ec2:GetSpotPlacementScores` in the caller's policy (a trivial, read-only
  addition; most researcher policies already grant `ec2:Describe*`).
- Uses the existing credential chain and error-handling conventions
  (credentials-error passthrough) — no new credential surface (consistent with
  ADR 0008).
- Additive only: no changes to templates' resources, data bundling, or SC mode.

**Negative / limitations (stated plainly):**
- **No public API reports On-Demand capacity ahead of time.** Spot placement
  scores are the closest proxy; uniformly low Spot scores usually imply
  On-Demand pressure too, but this is a heuristic, not a guarantee. The check
  makes failures *less likely and better-explained*, not impossible.
- Spot scores are probabilistic and can change minute-to-minute.
- `GetSpotPlacementScores` returns AZ **IDs** (e.g. `use1-az1`), which are
  account-specific and differ from AZ **names** (`us-east-1a`). The tool returns
  IDs as-is and labels them as such rather than guessing a mapping; the offering
  AZ **names** (from the deterministic API) are what the caller picks a subnet
  by.
- Adds one tool to the surface (11 → 12); the integration test asserting the
  tool set was updated accordingly.

## Alternatives Considered

- **Capacity-aware ICE retry inside `deploy_stack`** (auto-try another subnet on
  ICE). Rejected as the primary mechanism (also the deferred item in ADR 0012):
  retrying across AZs cannot succeed during a region-wide shortage, so it
  optimizes the wrong step, and it couples retry/capacity logic into the deploy
  path. The pre-check gives the caller the information to make a better decision
  (including *not* deploying) before spending a deploy cycle.
- **Bake the pre-check into `deploy_stack` as a hard gate.** Rejected: adds
  latency and an EC2-permission requirement to every deploy, and a probabilistic
  Spot score is the wrong thing to *block* a deploy on (a `constrained` verdict
  can still succeed). Advisory-and-steered is the right strength.
- **Do nothing; rely on the raw ICE error passthrough** (already present via
  `first_failure_event`). Insufficient on its own: it's reactive and only fires
  after a full deploy-and-rollback; the observed loop shows that is slow and
  wasteful for scarce GPUs.
