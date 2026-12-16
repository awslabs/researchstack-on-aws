# Policies

## `permissions-boundary.json`

The IAM permissions boundary (`ResearchStackBoundary`) that every role created by a ResearchStack Service Catalog product carries. See [ADR 0025](../../ADRs/0025-permissions-boundary.md).

**This is a ceiling, not a grant.** A permissions boundary never gives a role access by itself. A role's effective permissions are the intersection of its own policies and the boundary. The service-level wildcards in the first statement (`s3:*`, `ec2:*` and so on) set the widest set of services any product role may use. Each role's own policy, defined in its template, decides what it can actually do.

The protection comes from the other statements:

- Role-changing IAM actions are allowed only on roles that carry this same boundary, so roles created downstream (for example by ParallelCluster) are capped too.
- `iam:PassRole` is limited to product roles (`SC-*`, `parallelcluster/*`, `ParallelClusterLambdaRole-*`) and to the services the products use.
- Explicit denies block creating users, access keys and policies, editing trust policies, removing or replacing a boundary, attaching administrator policies, Organizations and account changes, and turning off CloudTrail, Config, GuardDuty or Security Hub.

**Before production use**, narrow the first statement to the services your products actually use. If you add a template that needs a service not listed, add it here in the same change, or the new role gets AccessDenied at runtime.

The boundary does not constrain a created role's trust policy. Use a service control policy (SCP) if you need to control which principals product roles can trust.

`BOUNDARY_NAME` and `{account}` are filled in by CDK at deploy time.
