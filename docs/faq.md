# Frequently Asked Questions

## Getting Data Into AWS

**How do I upload research data from my local machine to S3?**

The easiest option is the [S3 console](https://console.aws.amazon.com/s3/) — drag-and-drop files up to 160 GB. For larger uploads (up to 50 TB per object), automation, or scripted pipelines, use the [AWS CLI](https://aws.amazon.com/cli/):
```bash
# Upload a single file
aws s3 cp my-dataset.csv s3://amzn-s3-demo-bucket/

# Sync an entire directory (only uploads new/changed files)
aws s3 sync ./my-data/ s3://amzn-s3-demo-bucket/my-data/
```
The CLI handles multipart uploads automatically for large files — no special setup needed.

**How do I get data onto EFS or an EC2 instance?**

The recommended path is S3 Files. Deploy the `s3-files.yaml` template first (it wraps an S3 Files filesystem around a new or existing bucket) and pass its `FileSystemId` output to the EC2 template's `S3FilesFileSystemId` parameter — it mounts at `/mnt/s3files` (storage is decoupled from compute — see [Storage Options for EC2](../templates/README.md#storage-options-for-ec2)). Upload your data to the backing S3 bucket (via console or CLI) and it appears on the filesystem. For other approaches:
- **Copy from S3 to EFS** (if using EFS via `EfsFileSystemId`): connect to your EC2 instance and run `aws s3 sync s3://amzn-s3-demo-bucket/ /mnt/efs/data/`
- **Plain S3 + CLI** (if you set `S3BucketName` for access without a mount): `aws s3 sync s3://amzn-s3-demo-bucket/ /data/` on the instance
- **rsync/scp over SSH** directly to an EC2 instance (requires a key pair and allowed IP): `rsync -avz ./my-data/ ec2-user@<IP>:/home/ec2-user/data/`

**What about very large datasets (multi-TB)?**

For one-time bulk transfers, `aws s3 sync` over a fast connection works well up to a few TB. Beyond that:
- **[Globus](https://www.globus.org/)** — the standard for academic data transfer. If your institution already has Globus endpoints (most universities do), use the [Globus S3 connector](https://www.globus.org/connectors/amazon-s3) to transfer directly from your campus storage to an S3 bucket. Familiar to researchers and handles large transfers reliably.
- **[AWS DataSync](https://aws.amazon.com/datasync/)** — accelerated data transfer between on-prem storage (NFS/SMB), other clouds, and AWS storage services (S3, EFS, FSx). Useful for recurring transfers, migrations, and hybrid workflows — not just one-time migrations.
- **[AWS Data Transfer Terminal](https://aws.amazon.com/data-transfer-terminal/)** — secure physical transfer for petabyte-scale data when network transfer isn't practical.

See the [AWS data transfer documentation](https://aws.amazon.com/cloud-data-migration/) for guidance on choosing the right approach.

## Getting Started

**What do I need before deploying any template?**

Most compute templates require a VPC and subnet. If your institution doesn't provide one, deploy `research-vpc.yaml` first — it creates a ready-to-use network. You'll also need the [AWS CLI](https://aws.amazon.com/cli/) installed (or use the [CloudFormation console](https://console.aws.amazon.com/cloudformation/home#/stacks/create) directly). See the [Templates README](../templates/README.md#getting-started) for details.

**What's the difference between deploying directly vs with Service Catalog?**

Direct deployment means you deploy templates via the CloudFormation console, CLI, or AI assistant — simplest for single accounts and small teams. Service Catalog is an optional governance layer for multi-account institutions: IT admins publish templates as products with per-product launch roles, OU-level sharing, and standardized permissions, so deployments follow the same security configuration without per-deployment review. Both use the same templates. See the [Service Catalog Guide](service-catalog-guide.md) if you need multi-account governance.

**Which template should I start with?**

See the [Research Lifecycle Guide](research-lifecycle-guide.md) — it maps each phase of a research project to the right templates. If you just want to get going: deploy a VPC (`research-vpc.yaml`), then an EC2 instance (`ec2-general-purpose.yaml`).

## Connecting to Resources

**How do I connect to my EC2 instance?**

All EC2 templates use [SSM Session Manager](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager.html) by default — no SSH keys, no open ports, no public IP needed. After deployment, find the connect command in the stack outputs:
```bash
aws ssm start-session --target i-0123456789abcdef0 [--profile your-profile-name]
```
Requires the [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html) for the AWS CLI.

**Why Session Manager instead of SSH?**

SSM is more secure (no inbound ports, no key management, no public IP required) and works through the AWS CLI without any network configuration. SSH is available as an option if you need it for file transfers (SCP/SFTP), VS Code Remote development, or port forwarding — just provide a key pair and allowed IP range when deploying.

**How do I transfer files to/from my instance?**

- **S3 Files (recommended)**: deploy `s3-files.yaml` (it wraps a new or existing bucket) and pass its `FileSystemId` to the EC2 template's `S3FilesFileSystemId` parameter — mounts at `/mnt/s3files`. Upload data to the backing S3 bucket and it appears on the mount; write files to the mount and they sync to S3. (Storage is decoupled — see [Storage Options for EC2](../templates/README.md#storage-options-for-ec2).)
- **S3 via CLI**: Grant the instance access to an existing S3 bucket (via the `S3BucketName` parameter) — no mount — then use `aws s3 cp` or `aws s3 sync` from the instance. Best for high-I/O jobs (sync to local EBS, compute, sync results back).
- **EFS**: Mount shared storage (via the `EfsFileSystemId` parameter) — any instance that mounts the same EFS filesystem sees the same files with real-time consistency.
- **SCP/SFTP**: Provide a key pair when deploying and use a public subnet — port 22 opens automatically when a key pair is set. Then use `scp` or `sftp` from your local machine. Without a key pair, port 22 stays closed.

**How do I access SageMaker Studio?**

The ResearchStack SageMaker Studio template is configured specifically for [IAM Identity Center](https://aws.amazon.com/iam/identity-center/) (IDC) authentication — it won't work without IDC enabled in your account. After deploying the template, an admin assigns users or IDC groups to the domain via the [SageMaker console](https://console.aws.amazon.com/sagemaker/) — see the [user profile docs](https://docs.aws.amazon.com/sagemaker/latest/dg/domain-user-profile-add-remove.html) for instructions. Once assigned, users will see Studio as an application in their IDC portal and can launch it from there or from the SageMaker console directly.

**What is SageMaker Studio?**

[Amazon SageMaker Studio](https://aws.amazon.com/sagemaker/studio/) is a managed environment for machine learning and data science. It provides Jupyter notebooks, code editors, and GPU-accelerated compute — all in the browser, with no infrastructure to manage. You don't install anything locally; the compute runs in AWS and shuts down automatically when idle.

**How do I connect to my ParallelCluster?**

Three options: SSM Session Manager (default, no keys needed), DCV remote desktop (if enabled — full GUI via web browser), or SSH (if a key pair was provided). All connection details are in the stack outputs. See the [ParallelCluster Guide](parallelcluster-guide.md#3-connect) for step-by-step instructions.

## Cost and Billing

**How do I track costs per project or grant?**

Every resource deployed by ResearchStack is automatically tagged with `Project`, `CostCenter`, and `Owner`. Use [AWS Cost Explorer](https://console.aws.amazon.com/cost-management/home#/cost-explorer) to filter by these tags. You must first [activate cost allocation tags](cost-optimization-guide.md#activating-cost-allocation-tags) in the Billing console (one-time setup). See the [Cost Optimization Guide](cost-optimization-guide.md) for full details.

**How do I set up budget alerts?**

Deploy the `budget-alert.yaml` template with a monthly budget amount and notification email. You'll get email alerts at 50%, 80%, and 100% of your budget. By default it's account-wide (no setup needed) — leave `CostCenter` blank. To track a specific grant instead, set `CostCenter`, but that requires activating the cost allocation tag in the management account first (otherwise the budget silently tracks $0). See the [Cost Optimization Guide](cost-optimization-guide.md#budget-alerts) for both modes.

**Will my instances stop automatically if I forget?**

EC2 templates include idle shutdown by default — instances are automatically stopped after 120 minutes of low CPU utilization (configurable). ParallelCluster compute nodes auto-terminate after 10 minutes idle. The ParallelCluster head node does not auto-stop (it runs the Slurm scheduler) — stop it manually when the cluster isn't in use.

## Templates and Configuration

**Can I use my own AMI?**

Yes. All EC2 templates have a `CustomAmiId` parameter — provide your AMI ID (e.g., `ami-0123456789abcdef0`) and it overrides the default OS/AMI selection. For ParallelCluster, the custom AMI must be built with `pcluster build-image` from a ParallelCluster base AMI, and the OS parameter must match the OS the AMI was built from.

**Can I use Spot Instances?**

Yes. EC2 templates include a `PricingModel` parameter — set it to `spot` for discounts of up to 90% vs On-Demand ([Spot](https://aws.amazon.com/ec2/spot/)). The instance stops (not terminates) on interruption, preserving your data. There's also a dedicated Spot Fleet template (`ec2-spot-fleet.yaml`) that spreads across multiple instance types and AZs for better availability. ParallelCluster supports Spot natively — set `ComputePricingModel` to `SPOT`. See the [Cost Optimization Guide](cost-optimization-guide.md#compute-optimization) for Spot guidance.

**What if I need an instance type that's not in the allowed pattern?**

The templates use regex patterns (e.g., `^m[0-9]+[a-z]*\.`) to allow any current or future instance within a family. If you need a different family entirely, use the template that matches your workload (C-series for compute, R-series for memory, G-series for GPU). For instance types outside these families, you'd need to modify the template's `AllowedPattern`.

**How do I delete my resources?**

Delete the CloudFormation stack — this removes all resources the template created. Via console: [CloudFormation](https://console.aws.amazon.com/cloudformation/) → select stack → Delete. Via CLI: `aws cloudformation delete-stack --stack-name STACK_NAME`. For Service Catalog products, go to **Provisioned products** → select → **Actions** → **Terminate**.

Note: S3 buckets cannot be deleted if they contain data. If the stack deletion fails on an S3 bucket, empty it first with `aws s3 rm s3://BUCKET_NAME --recursive`, then retry the deletion. See the [Templates README](../templates/README.md#deleting-resources) for full instructions.

**What if a researcher leaves or I need to clean up an entire account?**

ResearchStack is designed for visibility and prevention — idle shutdown, budget alerts, and cost tracking tags help avoid waste before it happens. For cleanup, every deployment is a CloudFormation stack (or Service Catalog provisioned product), so deleting the stack removes all resources it created. For accounts with resources created outside of templates (console clicks, manual experiments), consider [aws-nuke](https://github.com/ekristen/aws-nuke) (third-party tool, not maintained by AWS) for account-wide cleanup. Always review what will be deleted before running account-level cleanup tools.

## Security and Access

**Who can access resources I deploy?**

By default, only users with access to the AWS account can see or manage deployed resources. EC2 instances are accessible via SSM Session Manager (which uses IAM permissions) or SSH (if a key pair is provided). S3 buckets are private by default. For multi-account setups, see the [access control guidance](../README.md#cost-tracking-and-access-control).

**Is my data encrypted?**

Yes. All templates enable encryption by default — S3 uses AES-256 server-side encryption, EBS volumes use gp3 with encryption enabled, EFS enforces TLS in transit, and FSx Lustre encrypts at rest. No action needed.

**Do I need IAM Identity Center?**

IDC is recommended but not required for most templates. The SageMaker Studio template requires IDC (it uses SSO auth mode). For standalone EC2, S3, EFS, and VPC deployments, any IAM credentials work. IDC becomes important for Service Catalog governance and multi-account access management. See the [main README](../README.md#cost-tracking-and-access-control) for recommendations.
