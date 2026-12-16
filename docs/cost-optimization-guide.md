# Cost Optimization Guide

## Understanding Research Computing Costs

AWS costs vary by region, usage patterns, and pricing changes. Instead of static estimates, focus on optimization strategies and tools to control costs.

### Cost Components
- **Compute**: [EC2](https://aws.amazon.com/ec2/pricing/), [SageMaker](https://aws.amazon.com/sagemaker/pricing/), [ParallelCluster](https://aws.amazon.com/hpc/parallelcluster/) (uses EC2 pricing)
- **Storage**: [S3](https://aws.amazon.com/s3/pricing/), [EFS](https://aws.amazon.com/efs/pricing/), [EBS volumes](https://aws.amazon.com/ebs/pricing/)
- **Networking**: [Data transfer](https://aws.amazon.com/ec2/pricing/on-demand/#Data_Transfer), [NAT gateways](https://aws.amazon.com/vpc/pricing/)

## Cost Optimization Strategies

Cost optimization matters at every phase of the research lifecycle — from choosing the right instance size during exploration to archiving data after publication. Small decisions compound: an idle instance left running over a weekend costs the same as a week of active use. See the [Research Lifecycle Guide](research-lifecycle-guide.md) for how templates map to each research phase.

### Storage Optimization

**S3 Intelligent Tiering** (Automatic)
- Moves data between access tiers automatically based on usage patterns — frequently accessed data stays in a fast tier, infrequently accessed data moves to cheaper tiers
- Infrequently accessed data moves to lower-cost tiers automatically ([S3 pricing](https://aws.amazon.com/s3/pricing/)). Objects of 128 KB or more pay a small monthly monitoring fee per object; smaller objects stay in S3 Standard
- **All ResearchStack S3 templates use this by default.** A lifecycle rule moves uploads into Intelligent-Tiering on day 0
- **Archive tiers (research and SageMaker buckets only):** objects not read for 90 days move to Archive Access, and after 180 days to Deep Archive Access. Archived objects can't be read until you restore them. A standard restore is free and takes 3–5 hours from Archive Access or up to 12 hours from Deep Archive Access; expedited restores from Archive Access take minutes and cost extra ([restore options](https://docs.aws.amazon.com/AmazonS3/latest/userguide/restoring-objects-retrieval-options.html)). Restored objects move back to the Frequent Access tier. Restore one object with `aws s3api restore-object --bucket BUCKET --key KEY --restore-request '{}'`, or many with S3 Batch Operations. If you need every file readable at all times, remove the archive tiers from the bucket (S3 console → bucket → Properties → Intelligent-Tiering Archive configurations)

**EFS Lifecycle Management**
- Moves files not accessed for 30 days to the Infrequent Access tier ($0.025 vs $0.30 per GB-month for Standard, us-east-1 list prices; see [EFS pricing](https://aws.amazon.com/efs/pricing/))
- About 90% less per GB for inactive files
- Transparent to applications — files move back to Standard automatically on next access
- **The ResearchStack EFS template enables this by default** (`TransitionToIA: AFTER_30_DAYS`)

**S3 Files (Filesystem on S3)**
- Mount an S3 bucket as a POSIX filesystem — read/write files directly while the data stays in S3, billed at S3 storage rates plus S3 Files charges for the active working set and data access ([S3 pricing](https://aws.amazon.com/s3/pricing/))
- Best for single-instance workloads or read-heavy access patterns
- **The recommended mounted-storage choice for EC2** — deploy `s3-files.yaml` (it wraps a new or existing bucket) and pass its `FileSystemId` to the EC2 template's `S3FilesFileSystemId` parameter to mount it at `/mnt/s3files`. Storage is decoupled from compute, so choose it deliberately — see [Storage Options for EC2](../templates/README.md#storage-options-for-ec2)
- **Versioning is required on the backing bucket.** S3 Files won't create a filesystem on a bucket without versioning. A new bucket (leave `ExistingS3BucketName` blank) is created with versioning enabled automatically. If you point at an existing bucket, enable it first: `aws s3api put-bucket-versioning --bucket <name> --versioning-configuration Status=Enabled`. (This is the one exception to ResearchStack's versioning-off default — see ADR 0015.)
- **Versioning costs storage.** Every time a file is overwritten or deleted, S3 keeps the old version, billed like any other object. Workloads that rewrite large files (checkpoints, intermediate results) can multiply storage cost. A new S3 Files bucket deletes old versions 30 days after they're replaced, so the extra cost is at most about 30 days of overwritten data; deleted or overwritten files can be recovered for those 30 days. An existing bucket keeps whatever lifecycle rules it already has, so add a noncurrent-version expiration rule yourself if it has none.
- **A new S3 Files bucket uses Intelligent-Tiering without archive tiers**, because S3 Files can't read objects in the Archive Access or Deep Archive Access tiers. If you point S3 Files at an existing bucket that uses archive tiers or S3 Glacier storage classes (a bucket from `s3-research-bucket.yaml` does), archived files fail to read through the mount until you restore them with the S3 console or CLI (see the restore note above). Restoring from the mount itself isn't possible.
- Use EFS instead when multiple instances need concurrent write access to the same files

**Delete Unused Resources**
- Old [EBS snapshots](https://docs.aws.amazon.com/ebs/latest/userguide/ebs-snapshots.html) (charged per GB stored)
- Unused EBS volumes (charged even when not attached to an instance)
- Abandoned S3 buckets and EFS volumes

### Compute Optimization

**Stop Instances When Not in Use**
- **SageMaker**: SageMaker Studio apps (JupyterLab, Code Editor) auto-stop when idle — compute only runs during active sessions, training jobs, or inference. No manual action needed for most workloads.
- **EC2**: ResearchStack EC2 templates include an idle shutdown feature that automatically stops instances when CPU utilization stays below 5% for a configurable period (default: 120 minutes). This catches the common case of a researcher finishing for the day and forgetting to stop the instance. You can disable it or adjust the duration via template parameters.
- **ParallelCluster**: Compute nodes auto-terminate after idle timeout (default: 10 minutes). The head node stays running — stop it manually via the EC2 console or CLI when the cluster isn't in use.
- Savings depend on usage: an instance used 8 hours a day on weekdays runs about a quarter of the hours in a month

**Use Spot Instances** (discounts of up to 90% vs On-Demand)
- [Spot Instances](https://aws.amazon.com/ec2/spot/) use spare EC2 capacity at a steep discount, but AWS can reclaim them with 2 minutes notice. Use for fault-tolerant workloads only — batch jobs, training runs with checkpointing, or any work that can be interrupted and restarted.
- EC2 templates: set `PricingModel` to `spot` — instance stops (not terminates) on interruption, preserving your data
- Spot Fleet template (`ec2-spot-fleet.yaml`): spreads across multiple instance types and AZs for better availability
- ParallelCluster: set `ComputePricingModel` to `SPOT` — Slurm automatically requeues interrupted jobs
- Not recommended for: interactive sessions, long-running simulations without checkpointing, or anything where interruption means lost work

**Right-Size Instances**
- Start small (e.g., `m7i.xlarge`), scale up if CPU or memory is consistently maxed out
- Use [AWS Compute Optimizer](https://aws.amazon.com/compute-optimizer/) for right-sizing recommendations based on actual usage patterns (free service, no setup required — just enable it in the [Compute Optimizer console](https://console.aws.amazon.com/compute-optimizer/))
- Monitor CPU/memory utilization in [CloudWatch](https://console.aws.amazon.com/cloudwatch/) — if utilization is consistently below 30%, you're likely over-provisioned

**Savings Plans** (up to 72% savings)
- [Savings Plans](https://aws.amazon.com/savingsplans/) offer significant discounts in exchange for committing to a consistent amount of compute usage (measured in $/hour) for 1 or 3 years. Two types:
  - **Compute Savings Plans**: Most flexible — discounts apply automatically to any EC2 instance (any family, size, OS, region), Lambda, and Fargate usage. Best for research workloads where instance types change frequently.
  - **EC2 Instance Savings Plans**: Higher discount (up to 72%) but locked to a specific instance family and region. Best for stable, predictable workloads that won't change instance types.
- Discounts apply automatically to eligible usage — no code changes or tagging needed
- Use the [Savings Plans estimator](https://aws.amazon.com/savingsplans/compute-pricing/) to model costs based on your historical usage
- **Recommended over Reserved Instances** for most research workloads — Savings Plans are more flexible and easier to manage

### Research Phase Strategies

Cost optimization isn't a one-time activity — it should be considered at every phase of the research lifecycle. Different phases have different cost profiles, and the strategies that save money during exploration are different from those that matter in production. For a full mapping of research phases to templates, see the [Research Lifecycle Guide](research-lifecycle-guide.md).

**Phase 2A (Data Collection)**
- Use [S3 Standard](https://aws.amazon.com/s3/storage-classes/) for active uploads — data is immediately accessible
- Intelligent Tiering handles long-term storage automatically (no manual tier management)
- Minimal compute costs — data ingestion is typically lightweight

**Phase 2B (Exploration)**
- Use [Spot Instances](https://aws.amazon.com/ec2/spot/) for fault-tolerant experimentation (discounts of up to 90% vs On-Demand) — if a job gets interrupted, just rerun it
- Idle shutdown (enabled by default on EC2 templates) catches forgotten instances
- Start with smaller instance types and scale up only if needed — exploration rarely needs the largest instances
- Delete failed experiments and their resources promptly — unused EBS volumes and snapshots accumulate cost silently

**Phase 2C (Production)**
- Consider [Savings Plans](https://aws.amazon.com/savingsplans/) for stable, predictable workloads running months or longer — a 1-year commitment only pays off if you would otherwise run that compute for most of the year, so short-term projects won't benefit
- Use ParallelCluster auto-scaling — compute nodes launch on job submission and terminate when idle, so you only pay for active computation
- Keep compute and data in the same region to minimize [data transfer costs](https://aws.amazon.com/ec2/pricing/on-demand/#Data_Transfer)

**Phase 3 (Archival)**
- Move final datasets to [S3 Glacier Deep Archive](https://aws.amazon.com/s3/storage-classes/glacier/) (~$0.00099/GB-month in us-east-1, the lowest-cost S3 storage class)
- Delete all compute resources (EC2 instances, ParallelCluster stacks, SageMaker domains). Deleting a SageMaker domain keeps its home directory EFS, which keeps billing until you delete it; see [Deleting Resources](../templates/README.md#deleting-resources)
- Keep only final results and raw data — intermediate outputs can be regenerated if needed

### Networking Optimization

**Minimize Data Transfer**
- Keep compute and storage in the same AWS region — [cross-region data transfer](https://aws.amazon.com/ec2/pricing/on-demand/#Data_Transfer) is charged per GB
- Use [VPC endpoints for S3](https://docs.aws.amazon.com/vpc/latest/privatelink/vpc-endpoints-s3.html) (free, included in the Research VPC template) — traffic stays on the AWS network instead of going through the NAT gateway
- Avoid unnecessary cross-region transfers — if your data is in `us-east-1`, run your compute there too

**NAT Gateway Costs**
- A NAT gateway costs about $33/month at its hourly rate ($0.045/hr, us-east-1 list price), plus $0.045 per GB processed ([VPC pricing](https://aws.amazon.com/vpc/pricing/))
- The Research VPC template includes a NAT gateway for private subnet internet access
- To reduce costs: use [VPC endpoints](https://docs.aws.amazon.com/vpc/latest/privatelink/what-is-privatelink.html) for AWS services (S3, DynamoDB endpoints are free), and delete the VPC stack when not in use

## Cost Tracking

### Required Tags (All Templates)
All ResearchStack templates automatically tag resources for cost allocation:
- **Project**: Research project name
- **CostCenter**: Department or grant number
- **Owner**: PI or researcher email
- **ManagedBy**: ResearchStack
- **Environment**: Research

These tags enable filtering in [Cost Explorer](https://aws.amazon.com/aws-cost-management/aws-cost-explorer/), [Budgets](https://aws.amazon.com/aws-cost-management/aws-budgets/), and [Data Exports](https://docs.aws.amazon.com/cur/latest/userguide/what-is-data-exports.html) for per-project and per-grant chargeback reporting.

### Cost Attribution Models

There are two common approaches to attributing cloud costs to grants. ResearchStack supports both — choose based on your institution's account structure:

**Tags per resource (shared accounts):** Multiple researchers or grants share an AWS account. The `CostCenter` tag on each resource identifies which grant pays for it. Use Cost Explorer tag filters for per-grant reporting. Best for institutions with a small number of accounts or where researchers share infrastructure. Requires tagging discipline — every resource must be tagged correctly.

**Account per grant (isolated accounts):** Each grant gets its own AWS account within an [AWS Organization](https://aws.amazon.com/organizations/). All spend in the account belongs to one grant — no resource-level tagging needed for attribution because the account IS the cost boundary. Use [account tags](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_tagging.html) to label the account with its cost center. When the grant ends, reassign the account to a new grant (update the account tag), or freeze/close the account if no longer needed. Simpler and more reliable than per-resource tagging, but requires account lifecycle management.

Both models work with ResearchStack templates. All templates require `CostCenter` as a parameter — in the account-per-grant model this is redundant but harmless, and useful if you later need project-level granularity within a single-grant account.

### Activating Cost Allocation Tags

AWS resources are tagged automatically by ResearchStack templates, but tags don't appear in Cost Explorer or Budgets until you activate them as **cost allocation tags** in the Billing console. This is a one-time setup per account (or per management account if using AWS Organizations).

1. Go to **Billing and Cost Management → Cost Allocation Tags** ([direct link](https://console.aws.amazon.com/billing/home#/tags))
2. Find the tags: `Project`, `CostCenter`, `Owner`, `ManagedBy`, `Environment`
3. Select them and click **Activate**
4. Wait 24 hours — activated tags take up to 24 hours before cost data starts appearing in Cost Explorer and Budgets. Tags only apply to costs incurred *after* activation (not retroactive).

If you're using AWS Organizations, activate tags in the **management account** — this enables them across all member accounts. Individual member accounts cannot activate cost allocation tags independently.

Without this step, tag-based budget filtering and Cost Explorer breakdowns won't work, even though the tags exist on the resources.

### Cost Reporting

For day-to-day cost visibility, use [AWS Cost Explorer](https://console.aws.amazon.com/cost-management/home#/cost-explorer) — filter by `CostCenter` or `Project` tags to see spending per grant or research activity.

For detailed chargeback reporting, grant reconciliation, or integration with institutional finance systems, set up [AWS Data Exports](https://docs.aws.amazon.com/cur/latest/userguide/what-is-data-exports.html). Data Exports delivers detailed cost and usage data (hourly granularity, per-resource breakdowns) to an S3 bucket on a recurring schedule. From there, you can query it with [Amazon Athena](https://aws.amazon.com/athena/) or visualize it in [Amazon QuickSight](https://aws.amazon.com/quicksight/). This is the AWS-recommended approach for institutional cost reporting — it replaces the legacy Cost and Usage Reports (CUR).

For organizations managing multiple accounts, [Cloud Intelligence Dashboards](https://docs.aws.amazon.com/guidance/latest/cloud-intelligence-dashboards/getting-started.html) provide pre-built QuickSight dashboards on top of Data Exports — including cost breakdowns by account, service, tag, and usage type. They simplify cross-organization cost visibility without building dashboards from scratch.

### Budget Alerts

Use the **Budget Alert** template (`templates/governance/budget-alert.yaml`) to create automated budget tracking. It sends email alerts at 50% (actual), 80% (actual), 100% (forecasted), and 100% (actual) of your monthly budget.

It has two modes:

**Account-wide (default, no prerequisites).** Leave `CostCenter` blank and the budget tracks total account spend. Nothing to activate, works immediately — the simplest way to put a guardrail on a lab/project account. Best when you use one account per lab or grant (the recommended isolation model).
```bash
aws cloudformation create-stack \
  --stack-name lab-monthly-budget \
  --template-body file://templates/governance/budget-alert.yaml \
  --parameters \
    ParameterKey=BudgetName,ParameterValue=lab-monthly \
    ParameterKey=BudgetAmountUSD,ParameterValue=5000 \
    ParameterKey=NotificationEmail,ParameterValue=researcher@example.com
```

**Per cost center (tag-filtered).** Set `CostCenter` (optionally `ProjectName`) to track spend for a specific grant across a shared account. This **requires the cost allocation tag to be activated first** — see [Activating Cost Allocation Tags](#activating-cost-allocation-tags). Until the tag is activated, a filtered budget silently tracks $0 (the template's stack outputs flag this). Activation is a management-account action and takes ~24h.
```bash
    ParameterKey=CostCenter,ParameterValue=grant-12345    # add to the parameters above
```

Note: AWS Budgets evaluates cost data with a 12-24 hour lag. Budget alerts are safety nets, not real-time spending caps.

For Service Catalog deployments, you can also enforce valid cost center values at provisioning time using [TagOptions](service-catalog-guide.md#enforcing-tag-values-with-tagoptions) — researchers select from a dropdown instead of typing free text.
