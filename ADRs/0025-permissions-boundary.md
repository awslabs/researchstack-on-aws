---
status: accepted
date: 2026-12-14
subsystem: service-catalog/launch-roles, templates/iam
supersedes:
related: [0020-sc-launch-role-iam-scope, 0024-launch-role-iam-scoping]
---

# 0025 - Permissions Boundary on Every Role a Product Creates

## Context

ADR 0024 scoped the launch roles to `SC-*` names, specific policies and specific services. One
gap remained. A launch role could still call `iam:PutRolePolicy` on an `SC-*` role it created and
write any inline policy, including administrator access. The security review
asked for a permissions boundary on every role the launch role creates, required by an
`iam:PermissionsBoundary` condition.

## Decision

- **One self-propagating boundary policy**, `ResearchStackBoundary`, defined in
  `service-catalog/policies/permissions-boundary.json`. A role's effective permissions are the
  intersection of its own policies and the boundary.
  - It allows the services the products' roles and the ParallelCluster API use (S3, S3 Files,
    EFS, FSx, EC2, Auto Scaling, Load Balancing, SSM, CloudWatch, EventBridge, DynamoDB,
    Route 53, Lambda, CloudFormation, SageMaker, Secrets Manager reads and similar).
  - `iam:CreateRole`, `PutRolePolicy`, `DeleteRolePolicy`, `AttachRolePolicy` and
    `DetachRolePolicy` are allowed only when the target role carries this same boundary. A
    role under the boundary can therefore only create roles that are also under it, so the cap
    reaches every role created downstream (ParallelCluster's head node and compute roles, for
    example).
  - It explicitly denies creating users, groups, access keys and policies, editing trust
    policies, removing or replacing any boundary, attaching `AdministratorAccess`,
    `IAMFullAccess`, `PowerUserAccess` or Organizations full access, Organizations, account and
    billing changes, and turning off CloudTrail, Config, GuardDuty or Security Hub.
    `sts:AssumeRole` is not allowed.
  - `iam:PassRole` is allowed only to product roles (`SC-*`, `parallelcluster/*`,
    `ParallelClusterLambdaRole-*`) and only to EC2, Lambda, Spot Fleet and SageMaker
    (`iam:PassedToService`). A service runs with the permissions of the role it is passed, so
    passing an existing unbounded role would step outside the boundary.
- **Deployment.** The portfolio stack creates the policy in the hub account. When the portfolio
  is shared with OUs, a StackSet creates it, with the same name, in every target account
  before products launch there.
- **Templates.** Every template with an IAM role (10 templates, 13 roles) has an optional
  `PermissionsBoundaryName` parameter, and every role sets `PermissionsBoundary` from it. The
  default is empty, so templates still deploy on their own. When the portfolio enables the
  boundary, CDK publishes a copy of each template with the boundary name as the default.
  Researchers enter nothing.
- **Launch roles.** `iam:CreateRole`, `PutRolePolicy`, `DeleteRolePolicy`, `AttachRolePolicy`
  and `DetachRolePolicy` require `iam:PermissionsBoundary` equal to the boundary ARN. Explicit
  denies stop the launch role from removing a boundary, setting a different one, or editing or
  deleting the boundary policy. Every launch role also has an explicit deny on `iam:PassRole`
  outside the product role names above. That overrides managed policies such as
  `AWSLambda_FullAccess`, which grant `PassRole` on `*` and would otherwise undo the
  `iam:PassedToService` scoping from ADR 0024.
- **ParallelCluster.** The AWS-hosted provider stack creates its own Lambda role without a
  boundary. With a boundary configured, the template instead deploys AWS's ParallelCluster
  policies stack (`policies.yaml`, same version) with its `PermissionsBoundaryPolicy` parameter
  set, and passes that stack's Lambda role to the provider as `CustomLambdaRole`. That policies
  stack conditions the Lambda's IAM permissions on the boundary. The cluster configuration also
  sets `Iam.PermissionsBoundary`, so head node, compute and cleanup roles carry it. The two
  small policies the provider would attach to its own role (EventBridge rules, provider
  bucket) are attached by our template.
- **Configuration.** `permissions_boundary = "ResearchStackBoundary"` in the portfolio TOML
  turns it on. An empty value turns it off. A product can set
  `enforce_permissions_boundary = false` if a future provider cannot attach a boundary. No
  product uses that today.

## Consequences

- The privilege-escalation path from ADR 0024 is closed. Verified in a non-production account:
  - IAM policy simulation of a launch role: `CreateRole` and `PutRolePolicy` are allowed with
    the boundary and denied without it or with a different one. Removing or swapping a
    boundary, and editing the boundary policy, are explicitly denied.
  - A real role with `AdministratorAccess` under the boundary can use the workload services
    but cannot create users, policies or keys, edit trust policies, assume roles or stop
    CloudTrail. It can create a role only if that role carries the same boundary, and cannot
    attach `AdministratorAccess` even then.
  - 30 of 30 checks pass.
  - Every product provisioned and terminated through Service Catalog with the boundary
    enforced. All 17 roles in the account carried it, including the 4 roles ParallelCluster
    created itself and its provider Lambda role. ParallelCluster reached `CREATE_COMPLETE`
    with DCV. The GPU product was tested on `g5.xlarge` because `g6.xlarge` had no capacity
    in the test VPC's AZs.
  - Testing found a delete-order bug: CloudFormation removed the provider's extra S3 policy
    before the cluster, so cluster deletion failed. The provider stack now references that
    policy, so it is deleted last, and a full launch-and-terminate cycle passes unaided.
- The boundary is a second list of allowed services. A new template that needs a service the
  boundary doesn't allow fails at runtime with AccessDenied, even if its own policy grants the
  action. Add the service to the boundary in the same change as the template.
- The AWS managed launch policies (for example `AmazonEC2FullAccess`) are still broad. The
  boundary limits the roles the launch role creates, not the launch role itself.
- Spoke accounts were also tested by launching there. After a fresh hub deploy, the StackSets
  recreated the boundary and launch roles in a spoke account in the shared OU. A role with
  `examples/researcher-policy.json` then launched all 13 products through the shared
  portfolio, used them and terminated them, and all 18 roles those products created carried
  the boundary.
- The boundary does not constrain a created role's trust policy (who can assume it). Use a
  service control policy (SCP) if you need to control that.
- A first version of the boundary denied all IAM writes. It broke ParallelCluster, whose API
  has to create cluster roles, so the self-propagating condition replaced the blanket deny.

**Revision (before publication):** an earlier version of this ADR allowed `iam:PassRole` to
any role in the account under the boundary and said passing a role "does not widen what that
role can do". That was wrong, because a service runs with the permissions of the role it is
passed. It also said the spoke account was not launched in. The security review caught both.
The boundary's `PassRole` is now scoped as described above, the launch roles deny `PassRole`
outside product roles, and the spoke results are recorded.

## Alternatives considered

- **Document a boundary and let customers attach it.** Rejected: a boundary only protects if
  the launch role is forced to use it, so documentation alone is not a control.
- **Exempt ParallelCluster.** Considered as a fallback. Not needed: AWS's own policies stack
  supports a boundary, so every product is covered.
