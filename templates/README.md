# ResearchStack on AWS Templates

CloudFormation templates optimized for research workloads. Each template can be deployed directly via the AWS Console or CLI, or governed via the optional [Service Catalog](../docs/service-catalog-guide.md) layer.

## Getting Started

Most templates require a VPC (a virtual network in AWS) and a subnet (a segment within that network). If you don't have one, deploy `research-vpc.yaml` first — it creates a ready-to-use network with public and private subnets, a NAT gateway for internet access, and an S3 endpoint. Then deploy compute, storage, or ML templates into that VPC using the VPC ID and subnet IDs from the stack outputs.

If your institution already provides a VPC (common with [Landing Zone Accelerator](https://aws.amazon.com/solutions/implementations/landing-zone-accelerator-on-aws/) or [Control Tower](https://aws.amazon.com/controltower/)), use those VPC and subnet IDs directly — no need to deploy the VPC template.

Have questions about connecting, costs, data transfer, or security? See the [FAQ](../docs/faq.md).

## Available Templates

### Networking (`networking/`)
- **research-vpc.yaml** — Reusable VPC with public/private subnets, NAT gateway, S3 gateway endpoint, and configurable AZs (spans 3 AZs by default, so scarce instance types like GPUs have more AZs to land in; set `AvailabilityZones=2` for a smaller footprint). Note: a NAT gateway costs about $33/month at its hourly rate ($0.045/hr, us-east-1 list price) plus $0.045 per GB processed ([VPC pricing](https://aws.amazon.com/vpc/pricing/)) — delete the stack when not in use to avoid idle costs.

### Storage (`storage/`)
- **s3-research-bucket.yaml** — Secure S3 bucket with encryption, Intelligent-Tiering, and HTTPS-only policy. Objects not read for 90 days move to archive tiers and must be restored before they can be read again (hours), so don't use this bucket behind `s3-files.yaml` unless you remove the archive tiers
- **efs-shared-storage.yaml** — Network file system for shared access across multiple instances.
- **s3-files.yaml** — Mount an S3 bucket as a POSIX filesystem via NFS. Data stays in S3 at S3 storage rates, plus S3 Files charges for the active working set and data access ([S3 pricing](https://aws.amazon.com/s3/pricing/)). Full read/write support. Auto-creates a bucket or uses an existing one. A new bucket uses Intelligent-Tiering without archive tiers (S3 Files can't read archived objects) and is versioned, as S3 Files requires; old file versions are deleted 30 days after they're replaced, which bounds the extra storage cost. With an existing bucket, archived files can't be read through the mount until restored, and the bucket's own lifecycle rules apply.
- **fsx-lustre.yaml** — High-throughput parallel filesystem for compute-intensive workloads. Optionally links to an S3 bucket so files appear automatically on the filesystem without manual copying — see [Data Repository Associations](https://docs.aws.amazon.com/fsx/latest/LustreGuide/fsx-data-repositories.html).

### Compute (`compute/`)
- **ec2-general-purpose.yaml** — M-series instances for balanced workloads (data processing, web apps, dev environments)
- **ec2-compute-optimized.yaml** — C-series instances for compute-intensive tasks (simulations, batch processing, modeling)
- **ec2-memory-optimized.yaml** — R-series instances for memory-intensive workloads (genomics, large datasets, in-memory DBs)
- **ec2-accelerated-gpu.yaml** — GPU (G/P-series) instances for ML training and inference
- **ec2-spot-fleet.yaml** — Cost-optimized Spot instances across multiple instance generations and AZs. Pick a family (general/compute/memory) and size — the fleet automatically selects the best available Spot pool. Discounts of up to 90% vs On-Demand ([Spot](https://aws.amazon.com/ec2/spot/)).
- **parallelcluster-hpc.yaml** — Full HPC cluster with Slurm scheduler, shared storage, and optional DCV remote desktop. See the [ParallelCluster Guide](../docs/parallelcluster-guide.md) for deployment, job submission, and post-deploy customization (adding queues, multi-user, login nodes).

All EC2 templates require a VPC and subnet — deploy the Research VPC template first if you don't have one. Storage is decoupled from compute: an EC2 instance is created with no shared storage unless you ask for it, so you choose the option that fits your workload (see [Storage Options for EC2](#storage-options-for-ec2) below). ParallelCluster auto-creates an EFS volume at `/shared` unless you provide an existing `EfsFileSystemId`. Instance types are constrained by family (e.g., M-series for general purpose) but not pinned to specific generations, so new instance types work automatically as AWS releases them.

### Storage Options for EC2

Storage is **decoupled from compute**: an EC2 template never creates a bucket or filesystem. You deploy a storage template first, then hand its ID to the EC2 template, which only *mounts or references* what already exists. This keeps storage lifecycle independent of the instance — you can delete and recreate the instance without touching your data. All three options are optional (an instance with none just has its EBS root volume).

| Option | EC2 parameter | Mount / access | How to get it |
|--------|---------------|----------------|---------------|
| **S3 Files** (POSIX mount over S3, data billed at S3 storage rates) | `S3FilesFileSystemId` | `/mnt/s3files` | Deploy `s3-files.yaml` first — it wraps an S3 Files filesystem around a **new or existing** bucket and outputs a `FileSystemId` (`fs-xxxx`). The default mounted-filesystem choice: a single instance, or multiple instances that mostly read or write to separate files. Supports 1–3 AZs. |
| **EFS** (concurrent multi-writer) | `EfsFileSystemId` | `/mnt/efs` | Deploy `efs-shared-storage.yaml` first. Choose over S3 Files only when multiple instances write the **same** files concurrently and need real-time consistency. |
| **Plain S3 (CLI, no mount)** | `S3BucketName` | `aws s3 cp/sync` | Any existing bucket (e.g. from `s3-research-bucket.yaml`). Grants CLI read/write; no mounted folder. Good for high-I/O jobs: sync to fast local EBS, compute, sync results back. |

Recipe — **mount your existing plain S3 bucket** at `/mnt/s3files`:
1. Deploy `s3-files.yaml` with `ExistingS3BucketName=<your-bucket>` → note the `FileSystemId` output.
2. Deploy the EC2 template with `S3FilesFileSystemId=<fs-xxxx>`.

(If you only need CLI access to that bucket, skip step 1 and just set `S3BucketName` — no mount.)

### Machine Learning (`ml/`)
- **sagemaker-studio.yaml** — Managed Jupyter environment with GPU support. Configured for [IAM Identity Center](https://aws.amazon.com/iam/identity-center/) (IDC) authentication — requires IDC to be enabled in your account. After deployment, [assign users or IDC groups to the domain](https://docs.aws.amazon.com/sagemaker/latest/dg/domain-user-profile-add-remove.html). Deleting the stack keeps the domain's home directory EFS; see [Deleting Resources](#deleting-resources).

### Governance (`governance/`)
- **budget-alert.yaml** — Monthly budget tracking by CostCenter tag with email alerts at 50%, 80%, and 100% thresholds. Optionally scoped to a specific project. Requires cost allocation tags to be activated first — see the [Cost Optimization Guide](../docs/cost-optimization-guide.md).

## Template Standards

All templates follow these conventions:

- **Required parameters**: ProjectName, CostCenter (Owner is optional but recommended for FinOps traceability)
- **Auto-applied tags**: Every resource gets tagged with Project, CostCenter, ManagedBy (`ResearchStack`), and Environment (`Research`). Project and CostCenter come from your parameters; ManagedBy and Environment are set automatically.
- **Security defaults**: Encryption enabled, public access blocked, least privilege where applicable
- **Naming**: S3 buckets include account ID and region for global uniqueness. Other resources (security groups, IAM roles) use the CloudFormation stack name as a prefix.

## EC2 Parameter Reference

All four EC2 templates (general-purpose, compute-optimized, memory-optimized, GPU) share the same parameters, plus a separate Spot Fleet template for cost-optimized multi-type deployments. Fill in the required parameters; the rest have sensible defaults.

**Required:**

| Parameter | What to enter |
|-----------|---------------|
| ProjectName | Your research project name (e.g., `genomics-lab`). Used in resource names and cost tags. |
| CostCenter | Department or grant number for billing (e.g., `grant-12345`). |
| VpcId | VPC to launch in. Get this from the Research VPC stack outputs or your institution's VPC. |
| SubnetId | Subnet within the VPC. Use a private subnet for production, public for quick experiments. |

**Optional — safe to leave as defaults:**

| Parameter | Default | When to change |
|-----------|---------|----------------|
| Owner | (blank) | PI or researcher email — helps FinOps trace resources to a person |
| InstanceName | `{ProjectName}-instance` | When running multiple instances for the same project |
| InstanceType | Varies by template | Scale up/down based on workload. See [Choosing an Instance Type](#choosing-an-instance-type). |
| PricingModel | on-demand | Set to `spot` for discounts of up to 90% vs On-Demand ([Spot](https://aws.amazon.com/ec2/spot/)). Instance can be interrupted — use for batch jobs, not interactive work. Note: unlike the Spot Fleet template, this requests a single specific instance type in one AZ, so Spot capacity may be unavailable. If launch fails, try the Spot Fleet template or switch to on-demand. |
| OperatingSystem | Amazon Linux 2023 | Ubuntu 24.04 if your software requires it |
| AMI | Latest AL2023 x86_64 | Match to your OS + architecture (arm64 for Graviton) |
| CustomAmiId | (blank) | Provide a custom AMI ID (e.g., `ami-xxx`) to override the OS/AMI selection. Use for golden AMIs with pre-installed software. |
| VolumeSize | 100 GB (200 for GPU) | Increase if storing data locally instead of EFS/S3 |
| EfsFileSystemId | (blank) | Provide an EFS ID to mount shared storage at `/mnt/efs` |
| S3BucketName | (blank) | Provide a bucket name to grant the instance read/write access |
| KeyPairName | (blank) | Provide for SSH access (file transfers, VS Code Remote, port forwarding). SSM works without this. |
| SSHAllowedIps | (blank) | CIDR for SSH access (e.g., `203.0.113.0/24`). Required when key pair is provided. |
| EnableIdleShutdown | yes | Automatically stops the instance after a period of low CPU usage. Saves costs on forgotten instances. Data on EBS is preserved — just restart when needed. |
| IdleMinutesBeforeStop | 120 | Minutes of idle CPU (< 5%) before auto-stop. Min 15, max 1440 (24 hours). |

**Template-specific differences:**

| Template | Instance family | Default type | Default volume | AMI notes |
|----------|----------------|-------------|----------------|-----------|
| ec2-general-purpose | M-series | m8i.xlarge | 100 GB | Standard AL2023 or Ubuntu 24.04 |
| ec2-compute-optimized | C-series | c8i.xlarge | 100 GB | Standard AL2023 or Ubuntu 24.04 |
| ec2-memory-optimized | R-series | r8i.xlarge | 100 GB | Standard AL2023 or Ubuntu 24.04 |
| ec2-accelerated-gpu | G-series | g6.xlarge | 200 GB | Deep Learning Base AMI (NVIDIA drivers + CUDA pre-installed). Ubuntu 22.04 (not 24.04). x86_64 only. Optional `CapacityReservationId` for P-series GPU reservations. |

For ParallelCluster parameters, see the [ParallelCluster Guide](../docs/parallelcluster-guide.md#2-deploy). For SageMaker Studio, S3, EFS, FSx Lustre, VPC, and Budget Alert parameters, see the parameter descriptions in the templates themselves (visible in the CloudFormation console when deploying).

## Choosing an Instance Type

Not sure which instance size to pick? Each EC2 template constrains you to the right family (M for general purpose, C for compute, etc.) but leaves the size up to you. These resources can help:

- [AWS EC2 Instance Types](https://aws.amazon.com/ec2/instance-types/) — official specs and family descriptions
- [Vantage Instance Comparison](https://instances.vantage.sh/?id=421e512ec7fc071920ffc00ca2bc7141ef1c98aa) — community tool for comparing specs, pricing, and availability side-by-side (filter by family, sort by price)

When in doubt, start small (e.g., `m7i.xlarge`) and scale up. You can always stop the instance, change the type, and restart.

For Graviton (arm64) instances (e.g., `m7g`, `c7g`, `r7g`), select the arm64 AMI variant from the dropdown — AWS cites up to 40% better price performance than comparable x86 instances ([Graviton](https://aws.amazon.com/ec2/graviton/)); results vary by workload.

### Available Operating Systems

Each EC2 template offers these AMIs via SSM parameter lookup (always resolves to the latest version):

| Dropdown value | OS | Architecture |
|---|---|---|
| `al2023-ami-kernel-default-x86_64` | Amazon Linux 2023 | x86_64 (Intel/AMD) |
| `al2023-ami-kernel-default-arm64` | Amazon Linux 2023 | arm64 (Graviton) |
| `ubuntu/server/noble/.../amd64` | Ubuntu 24.04 LTS | x86_64 (Intel/AMD) |
| `ubuntu/server/noble/.../arm64` | Ubuntu 24.04 LTS | arm64 (Graviton) |

Amazon Linux 2023 is the default and recommended for most workloads — EFS auto-mounts with TLS encryption and SSM works out of the box. Ubuntu 24.04 is supported for teams that prefer it — EFS also auto-mounts with TLS, but boot takes 3-5 minutes longer because the template builds `amazon-efs-utils` from source (it requires a Rust toolchain on Ubuntu). See the [efs-utils GitHub repo](https://github.com/aws/efs-utils) for details.

### Custom AMIs

All EC2 templates have a `CustomAmiId` parameter to use your own AMI instead of the default.

**EC2 instances:** Launch an instance from a standard AMI, install your software, then [create an AMI](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/creating-an-ami-ebs.html) from it. Use the resulting AMI ID in the `CustomAmiId` parameter. Architecture (x86/ARM) must match your instance type.

**ParallelCluster:** Custom AMIs must be built with [`pcluster build-image`](https://docs.aws.amazon.com/parallelcluster/latest/ug/building-custom-ami-v3.html) from a ParallelCluster base AMI — standard EC2 AMIs won't work (they're missing Slurm, DCV, and other cluster components). The `Os` parameter must match the OS the AMI was built from.

## Accessing Your Resources

After deployment, check the CloudFormation stack outputs for connection details, resource IDs, and next steps. In the console: CloudFormation → your stack → Outputs tab. Via CLI:

```bash
aws cloudformation describe-stacks --stack-name my-stack --query 'Stacks[0].Outputs' --output table
```

EC2 instances use [SSM Session Manager](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager.html) by default — no SSH keys or open ports needed. The connect command is in the stack outputs. Requires the [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html) for the AWS CLI.

## Deploying

### Via AWS Console (recommended)

The console provides dropdowns for VPCs, subnets, and instance types — easiest for most users.

1. Go to [CloudFormation → Create Stack](https://console.aws.amazon.com/cloudformation/home#/stacks/create)
2. Upload the template YAML
3. Fill in parameters (at minimum: ProjectName, CostCenter, VPC, subnet)
4. Create stack

### Via AWS CLI

Use the standard [`aws cloudformation deploy`](https://docs.aws.amazon.com/cli/latest/reference/cloudformation/deploy/) command. Most templates create IAM roles, so include the IAM capabilities. ParallelCluster also needs `CAPABILITY_AUTO_EXPAND`.

```bash
aws cloudformation deploy \
  --template-file templates/storage/s3-research-bucket.yaml \
  --stack-name my-research-bucket \
  --parameter-overrides ProjectName=my-project CostCenter=grant-12345 \
  --capabilities CAPABILITY_IAM CAPABILITY_NAMED_IAM
```

### Via Service Catalog (optional governance layer)
For institutions managing multiple accounts that need standardized IAM permissions and automated sharing. Service Catalog wraps these same templates with per-product launch roles and OU-level access, so admins set permissions once instead of reviewing each deployment. Not required to use these templates. See the [Service Catalog Guide](../docs/service-catalog-guide.md).

## Deleting Resources

Deleting a CloudFormation stack removes all resources the template created. Via console: [CloudFormation](https://console.aws.amazon.com/cloudformation/) → select stack → Delete. Via CLI: `aws cloudformation delete-stack --stack-name STACK_NAME`. For Service Catalog: Provisioned products → select → Actions → Terminate.

S3 buckets with data cannot be deleted by CloudFormation — the stack deletion will fail on the bucket to prevent accidental data deletion. [Empty the bucket](https://docs.aws.amazon.com/AmazonS3/latest/userguide/empty-bucket.html) first, then retry the deletion. Delete stacks in reverse order — compute/storage before the VPC.

Note on `s3-files.yaml`: its backing bucket is versioned (S3 Files requires this), so emptying it means [deleting all object versions and delete markers](https://docs.aws.amazon.com/AmazonS3/latest/userguide/DeletingObjectVersions.html), not just current objects — the console "Empty" button does this. All other ResearchStack buckets are non-versioned, so a plain `aws s3 rm s3://BUCKET --recursive` suffices for those.

Note on `sagemaker-studio.yaml`: Deleting the SageMaker Studio stack keeps the domain's home directory storage: SageMaker retains the domain's EFS file system (the `ManagedEfsId` output) and its two NFS security groups by default, and CloudFormation has no setting to change that. It keeps researchers' notebooks and files, but it keeps billing at EFS rates, and it stops the VPC from being deleted while its mount targets remain. Copy anything you need, then delete it: delete its mount targets and then the file system (EFS console or `aws efs delete-mount-target` and `aws efs delete-file-system`), then in the VPC console delete the security groups named `security-group-for-inbound-nfs-<domain-id>` and `security-group-for-outbound-nfs-<domain-id>`.

## Contributing

See [CONTRIBUTING.md](../CONTRIBUTING.md) for template design guidelines and submission process.
