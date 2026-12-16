# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/), and this project adheres to [Semantic Versioning](https://semver.org/).

## [2.0.0] - 2026-12-16

### Removed
- S3 versioning on all buckets — removed to simplify teardown (a non-empty versioned bucket blocks stack deletion) and avoid noncurrent-version cost accrual, especially on S3 Files backing buckets. Users needing overwrite recovery should enable versioning deliberately with a noncurrent-version expiry rule. (ADR 0015)

- Deploy helper script (`deploy.sh`) and the `params/` parameter files. Deploy with the CloudFormation console, `aws cloudformation deploy`, the MCP server, or Service Catalog. (ADR 0022)

### Added
- MCP server (`mcp-server/`) so AI assistants such as Kiro or Claude can recommend, estimate and deploy ResearchStack templates. Tools: `list_templates`, `get_template_details`, `recommend_templates`, `get_guidance`, `estimate_cost` (AWS Price List), `check_instance_capacity`, `generate_deployment_config`, `deploy_stack`, `check_stack_status`, `get_connection_info`, `update_stack` and `delete_stack`. Deploys directly through CloudFormation or as Service Catalog products. It deploys only the bundled templates, and only reads, updates or deletes stacks it created (`ManagedBy=ResearchStack`) or ResearchStack portfolio products. Uses your existing AWS credentials and never stores them. `deletion_protection` disables `delete_stack`. The README covers what the AI model sees and prompt injection. (ADRs 0008, 0009, 0017, 0019)
- Permissions boundary for Service Catalog products. Every IAM role a product creates carries `ResearchStackBoundary` (`service-catalog/policies/permissions-boundary.json`), and the launch roles can only create or change roles that have it. Roles under the boundary can only create or change roles that carry the same boundary, and cannot create users, keys or policies, assume roles, attach administrator policies or make account-level changes. CDK deploys it to the hub and, through a StackSet, to every target account. Templates with IAM roles gain an optional `PermissionsBoundaryName` parameter, which Service Catalog fills in automatically. ParallelCluster uses AWS's ParallelCluster policies stack so its own roles carry the boundary too. Roles under the boundary can pass only product roles (`SC-*`, `parallelcluster/*`, `ParallelClusterLambdaRole-*`), and only to EC2, Lambda, Spot Fleet and SageMaker. Turn it off with `permissions_boundary = ""` in the portfolio TOML. (ADR 0025)
### Changed
- `s3-files.yaml`: a new backing bucket moves objects into S3 Intelligent-Tiering (no archive tiers, because S3 Files can't read archived objects) and deletes old object versions 30 days after they're replaced. Versioning is required by S3 Files, and old versions are billed like any other object. Existing buckets keep their own lifecycle rules; files in archive tiers can't be read through the mount until restored.
- Docs: deleting a SageMaker Studio stack keeps the domain's home directory EFS (SageMaker's default, not configurable in CloudFormation). It keeps billing and blocks deleting the VPC; the templates README explains how to remove it.
- Researcher policy allows `s3:RestoreObject` on ResearchStack-tagged buckets, so researchers can restore their own archived objects.
- SSH and DCV ingress parameters (`SSHAllowedIps` on the EC2 templates, `AllowedIps` on ParallelCluster) only accept IPv4 CIDRs with a /8 to /32 prefix. Open or near-open ranges (/0 to /7) are rejected, and examples no longer suggest `0.0.0.0/0`. Use your IP as /32 or your campus range. SSM Session Manager needs no inbound rule.
- Researcher policy (`examples/researcher-policy.json`) now limits S3 writes, EC2 start/stop and SSM sessions to resources tagged `ManagedBy=ResearchStack`. Reads stay broad. The S3, S3 Files and SageMaker buckets enable S3 ABAC (`AbacStatus: Enabled`) so the bucket tag applies. For existing buckets run `aws s3api put-bucket-abac --bucket NAME --abac-status Status=Enabled`. (ADR 0023)
- Service Catalog launch roles are scoped: IAM actions apply to `SC-*` names, `iam:AttachRolePolicy` and `iam:PassRole` carry `iam:PolicyARN` and `iam:PassedToService` conditions, `s3files:*`, `events:*` and `sagemaker:*` are explicit action lists, and ParallelCluster no longer attaches `IAMFullAccess`. Launch-role statements accept `conditions` and an `{account}` placeholder in the portfolio TOML. Every launch role has an explicit deny on `iam:PassRole` outside product roles, which overrides managed policies such as `AWSLambda_FullAccess` that grant it on `*`. The SageMaker execution role no longer has a fixed name. (ADR 0024, ADR 0025)
- Service Catalog `organization_id` is now optional. Leaving it empty (with no OUs) deploys in single-account mode for workshops and evaluation: no OU sharing, StackSets, or org-wide bucket policy. Setting `available_ous` without `organization_id` now fails validation. (ADR 0021)
- EC2 storage fully decoupled from compute — the EC2 templates no longer create storage. The `SharedStorageBucketName` auto-create parameter (and its inline S3 Files bucket/filesystem/mount-target resources) was removed. To attach a mounted filesystem, deploy `s3-files.yaml` (which wraps a new or existing bucket) and pass its `FileSystemId` to the EC2 template's `S3FilesFileSystemId`. EC2 templates now only reference existing storage via `S3FilesFileSystemId`, `EfsFileSystemId`, or `S3BucketName` (CLI-only). (ADR 0016)
- Research VPC now defaults to 3 Availability Zones (was 2) so scarce instance types have more AZs to land in; the parameter still accepts 2. (ADR 0012)
- Budget alert defaults to account-wide tracking with `CostCenter` optional — a filtered budget (which needs cost allocation tags activated) is now opt-in. (ADR 0011)
- `s3-files.yaml` takes a `SubnetIds` list and creates one mount target per subnet (1–3 AZs), fixing the prior "described 2+ but hardcoded exactly 2" behavior.

### Fixed
- S3 Intelligent-Tiering was never in effect on the research and SageMaker buckets. They configured archive tiers but had no lifecycle rule, so uploads stayed in S3 Standard. A lifecycle rule now moves objects into Intelligent-Tiering on day 0. Archived objects (90+ days unread) must be restored before they can be read: 3–5 hours from Archive Access, up to 12 hours from Deep Archive Access.
- SageMaker Studio product: the launch role can now create the SageMaker service-linked role on first use and the IAM Identity Center permissions SageMaker Studio domain creation has required since July 2026. Both failed before.
- S3 Files first-boot mount race and mount ownership — the instance now waits for the mount target (Metadata ordering guard), retries longer, fails loudly instead of silently writing to root EBS, and hands the mount to the default login user. The mount-existing IAM permission gap (`s3files:Client*`) is also fixed. (ADR 0014)
- ParallelCluster DCV no longer falls back to a world-open `0.0.0.0/0` when `AllowedIps` is blank — the `Rules` block already requires it when DCV is enabled.

## [1.0.0] - 2026-05-14

### Added
- EC2 idle shutdown — CloudWatch alarm auto-stops instances after configurable idle period (CPU < 5%). Default 2 hours, user-configurable 15 min to 24 hours. Enabled by default on all EC2 templates.
- EC2 custom AMI support — optional `CustomAmiId` parameter on all EC2 templates and ParallelCluster. Use for golden AMIs with pre-installed software.
- EC2 Spot pricing — `PricingModel` parameter (on-demand/spot) on all EC2 templates. Persistent Spot with stop-on-interruption preserves EBS data.
- EC2 Spot Fleet template (`ec2-spot-fleet.yaml`) — cost-optimized Spot across multiple instance generations and AZs
- EC2 S3 Files shared storage auto-created by default — mounted at `/mnt/s3files` (~$0.023/GB/month). Set `AutoCreateStorage` to `none` to opt out.
- EC2 IMDSv2 enforced on all instances and launch templates
- EC2 start/stop commands in stack outputs
- ParallelCluster `AllowedIps` parameter (renamed from `DCVAllowedIps`) — controls both SSH and DCV access
- Governance budget alert template (`templates/governance/budget-alert.yaml`) — monthly budget tracking by CostCenter tag with email notifications at 50%, 80%, and 100% thresholds
- Deploy helper script (`deploy.sh`) — deploys from parameter files with `--dry-run` support
- Per-template parameter files (`params/`) — 10 configs with AWS resource lookup commands in README
- Researcher IAM policy (`examples/researcher-policy.json`) — least-privilege policy for SC end users, SSM, S3, Cost Explorer
- Service Catalog architecture diagram
- TagOptions enforcement guide in Service Catalog deployment guide
- Custom AMI guide in templates README
- Cost allocation tag activation guide in cost optimization docs
- AWS Open Data Sponsorship Program reference in research lifecycle guide

### Changed
- IAMFullAccess removed from 7 of 8 Service Catalog launch roles — replaced with scoped least-privilege policies. PCluster retains IAMFullAccess (provider manages IAM internally).
- S3 auto-created buckets use DeletionPolicy Delete (non-empty buckets are protected natively by CloudFormation)
- Idle shutdown no longer stops instances prematurely on fresh launches
- EC2 parameter groups reorganized — Storage group with all storage options, Advanced group for power-user settings
- ParallelCluster parameter groups reorganized — Cluster Configuration, Networking, Access, Storage, Advanced
- Documentation overhauled — main README, templates README, FAQ, cost optimization guide, research lifecycle guide, Service Catalog guide, CONTRIBUTING.md
- Parameter validation added across all templates
- SageMaker Studio: Owner parameter made optional

### Fixed
- SageMaker Studio launch role scoped to `sagemaker:*` custom policy
- ParallelCluster DCV secrets policy prefix corrected
- SSH key pair descriptions note public subnet requirement

### Removed
- Empty `examples/` and `scripts/` placeholder directories
- ASH scan artifacts from git tracking

## [0.1.0] - 2026-03-09

### Added
- Initial repository structure with templates-first organization
- CloudFormation templates: S3, EFS, FSx Lustre, EC2 (4 variants), ParallelCluster, SageMaker Studio, Research VPC
- Service Catalog CDK project with portfolio management, launch roles, StackSets, and OU sharing
- Documentation: deployment guide, ParallelCluster guide, research lifecycle guide, cost optimization guide
- ADRs 0001-0006 documenting architectural decisions
