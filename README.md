# ResearchStack on AWS

Deploy research computing infrastructure on AWS in minutes — EC2, S3, EFS, SageMaker, ParallelCluster, and more — with built-in security, cost tracking, and governance. From a single researcher to a multi-account institution.

> **Note:** This project is sample/reference code provided as-is, not production-certified software. The templates follow AWS security best practices (encryption, IMDSv2, least-privilege IAM), but you should review and evaluate all of it — templates and the MCP server — against your institution's security, compliance, and operational requirements before production use.

## Why ResearchStack?

- **Researchers**: Deploy compute and storage in minutes, not days. No networking or IAM knowledge needed — just pick a template, fill in your project name and cost center, and launch.
- **IT admins**: Give researchers self-service access to standardized, security-hardened infrastructure. Every deployment follows the same architecture, making troubleshooting repeatable.
- **FinOps teams**: Every resource is automatically tagged with project, cost center, and owner — ready for [Cost Explorer](https://aws.amazon.com/aws-cost-management/aws-cost-explorer/) or [Data Exports](https://docs.aws.amazon.com/cur/latest/userguide/what-is-data-exports.html) for grant chargeback without manual tagging.

## Templates

| Category | Template | What it does |
|----------|----------|-------------|
| Compute | ec2-general-purpose.yaml | General-purpose (M-series) instances for balanced compute, memory, and networking |
| Compute | ec2-compute-optimized.yaml | Compute-optimized (C-series) instances for simulations and batch processing |
| Compute | ec2-memory-optimized.yaml | Memory-optimized (R-series) instances for genomics and large in-memory datasets |
| Compute | ec2-accelerated-gpu.yaml | GPU instances (G-series for inference, P-series for training via [Capacity Blocks](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-capacity-blocks.html)) |
| Compute | ec2-spot-fleet.yaml | Cost-optimized [Spot](https://aws.amazon.com/ec2/spot/) instances across multiple types and AZs (discounts of up to 90% vs On-Demand) |
| Compute | parallelcluster-hpc.yaml | Slurm HPC cluster with auto-scaling and optional remote desktop |
| Storage | s3-research-bucket.yaml | Encrypted S3 bucket with intelligent tiering |
| Storage | efs-shared-storage.yaml | Shared network filesystem (NFS) across multiple instances |
| Storage | s3-files.yaml | Mount S3 as a POSIX filesystem via NFS (data billed at S3 storage rates) |
| Storage | fsx-lustre.yaml | High-throughput parallel filesystem for compute-intensive I/O |
| ML | sagemaker-studio.yaml | Managed Jupyter environment with GPU support |
| Governance | budget-alert.yaml | Monthly budget tracking by cost center with email alerts |
| Networking | research-vpc.yaml | VPC with public/private subnets, NAT gateway, S3 endpoint |

All templates include cost tracking tags, encryption, and security defaults. EC2 templates also include idle shutdown. See the [Templates README](templates/README.md) for parameter details, instance type guidance, and OS options.

Not sure which template fits your work? See the [Research Lifecycle Guide](docs/research-lifecycle-guide.md) or the [Cost Optimization Guide](docs/cost-optimization-guide.md).

## Quick Start

**Prerequisites**: An AWS account with administrator or [PowerUserAccess](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/PowerUserAccess.html) permissions. If your institution manages accounts via [AWS Organizations](https://aws.amazon.com/organizations/), ask your cloud team which account to use. For CLI deployments, install the [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) and [configure credentials](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sso.html).

### Deploy via AWS Console (recommended)

The console provides dropdowns for VPCs, subnets, and instance types — easiest for most users.

1. Open the [CloudFormation console](https://console.aws.amazon.com/cloudformation/home#/stacks/create)
2. Upload a template YAML from [`templates/`](templates/README.md)
3. Fill in parameters (at minimum: ProjectName, CostCenter, VPC, subnet). Any value works for ProjectName and CostCenter if you're just testing.
4. Create stack

Most templates require a VPC. Deploy the [Research VPC](templates/README.md#networking-networking) template first if you don't have one.

### Deploy via AI assistant (MCP server)

The [ResearchStack MCP server](mcp-server/README.md) lets an agentic tool such as Kiro or Claude Desktop recommend templates, estimate costs, and deploy and manage stacks through conversation. It deploys either directly through CloudFormation or through a Service Catalog portfolio.

### Deploy via Service Catalog (optional governance layer)

For institutions managing multiple AWS accounts that need standardized permissions and automated sharing. Adds IAM launch roles (least-privilege per template), automatic sharing to new accounts, and cost-tagging compliance across many accounts without per-deployment oversight. Not required to use ResearchStack templates. See the [Service Catalog Guide](docs/service-catalog-guide.md).

### Accessing Your Resources

After deployment, check the CloudFormation stack outputs for connection details, resource IDs, and next steps specific to your template. In the console: CloudFormation → your stack → Outputs tab. Via CLI:

```bash
aws cloudformation describe-stacks --stack-name my-stack --query 'Stacks[0].Outputs' --output table
```

For Service Catalog deployments, outputs are under Provisioned Products → your product → Outputs.

### Deleting Resources

Delete the CloudFormation stack to clean up all resources and stop costs. S3 buckets with data must be [emptied first](https://docs.aws.amazon.com/AmazonS3/latest/userguide/empty-bucket.html) — CloudFormation cannot delete a non-empty bucket. Delete compute/storage stacks before the VPC stack.

## Cost Tracking and Access Control

All resources are tagged automatically: Project, CostCenter, Owner, ManagedBy, Environment. Use these in [Cost Explorer](https://console.aws.amazon.com/cost-management/home#/cost-explorer) for quick visibility or [Data Exports](https://docs.aws.amazon.com/cur/latest/userguide/what-is-data-exports.html) for detailed CSV-based per-grant chargeback. If you're just testing, any value works for ProjectName and CostCenter — they're resource tags, not billing constructs. See the [Cost Optimization Guide](docs/cost-optimization-guide.md) for budgets, Savings Plans, and cost strategies.

For access control, we recommend [IAM Identity Center](https://aws.amazon.com/iam/identity-center/) (IDC) as the identity foundation — single sign-on across all your AWS accounts. The simplest model is account-level isolation: one AWS account per lab or research group, with IDC permission sets granting access. The account boundary is the primary access control. See [`examples/researcher-policy.json`](examples/researcher-policy.json) for a ready-to-use researcher IAM policy (Service Catalog, SSM, EC2 start/stop, S3, SageMaker Studio, and Cost Explorer access). It lets researchers read any bucket, but only write to buckets, and start, stop or connect to instances, tagged `ManagedBy=ResearchStack` (which the templates apply). It still assumes one account per lab, not accounts shared by multiple labs. Buckets that existed before this policy need S3 ABAC enabled before researchers can write to them: `aws s3api put-bucket-abac --bucket NAME --abac-status Status=Enabled` ([ADR 0023](ADRs/0023-researcher-policy-tag-scoped-writes.md)). For Service Catalog deployments, see [Granting Portfolio Access](docs/service-catalog-guide.md#granting-portfolio-access).

## Architecture

ResearchStack supports multiple deployment paths:

```mermaid
graph LR
    subgraph Standalone
        R1[Researcher] -->|Log in| Acct[Individual Account]
    end

    subgraph "Service Catalog"
        Admin[IT Admin] -->|"cdk deploy"| Hub[Hub Account]
        Hub -->|"OU sharing + StackSets"| Spoke[Spoke Accounts]
        R2[Researcher] -->|Log in| Spoke
    end

    Acct -->|"CFN console / MCP server"| T[ResearchStack Templates]
    Spoke -->|"Browse & Launch"| T
    T --> R["Deployed & Tagged Resources
    EC2 · S3 · EFS · SageMaker · PCluster · VPC"]


```

- **Direct deployment**: Deploy templates via the CloudFormation console, CLI, or AI assistant — simplest for single accounts and small teams
- **[Service Catalog](https://aws.amazon.com/servicecatalog/)** (optional governance layer): Adds launch roles, OU sharing, and standardized permissions across multiple accounts. Recommended for institutions managing many researcher accounts: deployments go through admin-defined launch roles and tagged templates instead of relying on individual researcher discipline. Not required to use ResearchStack templates.

Both paths use the same templates and produce the same tagged resources.

## Repository Structure

```
researchstack/
├── templates/                # CloudFormation templates (the core product)
│   ├── compute/             # EC2, ParallelCluster
│   ├── storage/             # S3, EFS, S3 Files, FSx Lustre
│   ├── ml/                  # SageMaker
│   ├── networking/          # VPC
│   └── governance/          # Budget alerts
├── examples/                 # Researcher IAM policy
├── mcp-server/               # MCP server for AI-assisted deployment
├── service-catalog/          # CDK code for Service Catalog governance layer
├── docs/                    # Guides and documentation
└── ADRs/                    # Architecture Decision Records
```

## Documentation

- [Templates README](templates/README.md) — Template details, instance types, OS options
- [Research Lifecycle Guide](docs/research-lifecycle-guide.md) — Map research phases to templates
- [Cost Optimization Guide](docs/cost-optimization-guide.md) — Budgeting, Savings Plans, cost strategies
- [FAQ](docs/faq.md) — Connecting, costs, security, configuration
- [ParallelCluster Guide](docs/parallelcluster-guide.md) — HPC cluster deployment and customization
- [Service Catalog Guide](docs/service-catalog-guide.md) — Multi-account governance setup
- [Contributing Guide](CONTRIBUTING.md) — Template standards and submission process

## Support

- **Issues**: [GitHub Issues](https://github.com/awslabs/researchstack-on-aws/issues)
- **Discussions**: [GitHub Discussions](https://github.com/awslabs/researchstack-on-aws/discussions)
- **AWS Support**: Contact your AWS account team

## License

Apache License 2.0 — see [LICENSE](LICENSE).
