"""Template registry — parses CloudFormation template YAMLs into a structured catalog."""

from dataclasses import dataclass, field
from pathlib import Path

import yaml


# --- Custom YAML loader for CloudFormation templates ---
# CFN uses tags like !Ref, !Sub, !If that yaml.safe_load can't handle.
# This loader treats them as plain Python data (strings, lists, dicts).

class _CFNLoader(yaml.SafeLoader):
    pass


def _cfn_constructor(loader, tag_suffix, node):
    """Handle any !Tag by returning its content as plain Python."""
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    elif isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)


_CFNLoader.add_multi_constructor("!", _cfn_constructor)


# --- Data classes ---

@dataclass(frozen=True)
class ParameterInfo:
    name: str
    type: str
    description: str = ""
    default: str | None = None
    required: bool = True
    allowed_values: list[str] = field(default_factory=list)
    allowed_pattern: str | None = None
    constraint_description: str | None = None
    min_length: int | None = None
    max_length: int | None = None
    min_value: int | None = None
    max_value: int | None = None


@dataclass(frozen=True)
class OutputInfo:
    name: str
    description: str = ""


@dataclass(frozen=True)
class TemplateInfo:
    template_id: str
    category: str
    display_name: str
    description: str
    file_path: str
    parameters: list[ParameterInfo] = field(default_factory=list)
    outputs: list[OutputInfo] = field(default_factory=list)
    use_case_summary: str = ""
    prerequisites: list[str] = field(default_factory=list)
    related_templates: list[str] = field(default_factory=list)


# --- Metadata enrichment ---
# Static metadata that can't be derived from the YAML alone.
# Keyed by template_id.

_TEMPLATE_METADATA: dict[str, dict] = {
    "ec2-general-purpose": {
        "display_name": "General Purpose Compute (M-series)",
        "use_case_summary": "Balanced CPU, memory, and networking for everyday research workloads — data processing, web apps, dev environments",
        "prerequisites": ["VPC (deploy research-vpc first if you don't have one)"],
        "related_templates": ["research-vpc", "efs-shared-storage", "s3-files"],
    },
    "ec2-compute-optimized": {
        "display_name": "CPU-Optimized Compute (C-series)",
        "use_case_summary": "Compute-intensive tasks — simulations, batch processing, modeling, scientific computing",
        "prerequisites": ["VPC (deploy research-vpc first if you don't have one)"],
        "related_templates": ["research-vpc", "efs-shared-storage", "s3-files"],
    },
    "ec2-memory-optimized": {
        "display_name": "Memory-Optimized Compute (R-series)",
        "use_case_summary": "Memory-intensive workloads — genomics, large datasets, in-memory databases, bioinformatics",
        "prerequisites": ["VPC (deploy research-vpc first if you don't have one)"],
        "related_templates": ["research-vpc", "efs-shared-storage", "s3-files"],
    },
    "ec2-accelerated-gpu": {
        "display_name": "GPU Compute (G/P-series)",
        "use_case_summary": "GPU-accelerated workloads — ML training, inference, molecular dynamics, image processing",
        "prerequisites": ["VPC (deploy research-vpc first if you don't have one)"],
        "related_templates": ["research-vpc", "s3-research-bucket", "s3-files"],
    },
    "ec2-spot-fleet": {
        "display_name": "Spot Fleet (cost-optimized)",
        "use_case_summary": "Spot instances (discounts of up to 90% vs On-Demand) across multiple types and AZs — batch jobs, fault-tolerant workloads",
        "prerequisites": ["VPC (deploy research-vpc first if you don't have one)"],
        "related_templates": ["research-vpc", "s3-files"],
    },
    "parallelcluster-hpc": {
        "display_name": "HPC Cluster (Slurm)",
        "use_case_summary": "Full HPC cluster with Slurm scheduler, shared storage, auto-scaling compute nodes, optional DCV remote desktop",
        "prerequisites": ["VPC (deploy research-vpc first if you don't have one)"],
        "related_templates": ["research-vpc", "fsx-lustre"],
    },
    "s3-research-bucket": {
        "display_name": "Storage Bucket (S3)",
        "use_case_summary": "Secure object storage with versioning, encryption, and intelligent tiering — primary data store for research",
        "prerequisites": [],
        "related_templates": ["budget-alert"],
    },
    "efs-shared-storage": {
        "display_name": "Shared File Storage (EFS)",
        "use_case_summary": "Network filesystem shared across multiple instances with real-time consistency — multi-user concurrent access",
        "prerequisites": ["VPC (deploy research-vpc first if you don't have one)"],
        "related_templates": ["research-vpc", "ec2-general-purpose"],
    },
    "s3-files": {
        "display_name": "S3 Files (Filesystem on S3)",
        "use_case_summary": "Mount S3 as a POSIX filesystem via NFS — data billed at S3 storage rates, full read/write, best for single-instance workloads",
        "prerequisites": ["VPC (deploy research-vpc first if you don't have one)"],
        "related_templates": ["research-vpc", "s3-research-bucket"],
    },
    "fsx-lustre": {
        "display_name": "FSx for Lustre",
        "use_case_summary": "High-throughput parallel filesystem for compute-intensive I/O — HPC, ML training, genomics pipelines",
        "prerequisites": ["VPC (deploy research-vpc first if you don't have one)"],
        "related_templates": ["research-vpc", "parallelcluster-hpc", "s3-research-bucket"],
    },
    "sagemaker-studio": {
        "display_name": "SageMaker Studio",
        "use_case_summary": "Managed Jupyter environment with GPU support — ML development, data science, no infrastructure to manage",
        "prerequisites": ["IAM Identity Center (IDC) must be enabled in your account"],
        "related_templates": ["s3-research-bucket"],
    },
    "research-vpc": {
        "display_name": "Research Networking (VPC)",
        "use_case_summary": "Reusable VPC with public/private subnets, NAT gateway, and S3 endpoint — deploy first, then compute/storage into it",
        "prerequisites": [],
        "related_templates": ["ec2-general-purpose", "efs-shared-storage"],
    },
    "budget-alert": {
        "display_name": "Budget Alert",
        "use_case_summary": "Monthly budget tracking by cost center with email alerts at 50%, 80%, and 100% thresholds",
        "prerequisites": ["Cost allocation tags must be activated in the Billing console"],
        "related_templates": ["s3-research-bucket"],
    },
}


# --- Registry ---

class TemplateRegistry:
    """Parses all ResearchStack templates and provides structured access."""

    def __init__(self, templates_dir: Path | None = None):
        if templates_dir is None:
            from core.data_paths import resolve_data_dir
            templates_dir = resolve_data_dir("templates")
        self._templates_dir = templates_dir
        self._catalog: dict[str, TemplateInfo] = {}
        self._load_all()

    def _load_all(self) -> None:
        """Scan templates directory and parse all YAML files."""
        for yaml_file in sorted(self._templates_dir.rglob("*.yaml")):
            template_id = yaml_file.stem  # filename without .yaml
            category = yaml_file.parent.name  # parent directory name
            self._catalog[template_id] = self._parse_template(yaml_file, template_id, category)

    def _parse_template(self, path: Path, template_id: str, category: str) -> TemplateInfo:
        """Parse a single CloudFormation template YAML into TemplateInfo."""
        with open(path, encoding="utf-8") as f:
            # _CFNLoader subclasses yaml.SafeLoader (see above), so this is a safe
            # load — it cannot instantiate arbitrary Python objects; the custom
            # multi-constructor only turns CFN !Ref/!Sub tags into plain data.
            # Bandit's B506 name-matches yaml.load() and can't see the SafeLoader
            # base, so it is suppressed here with justification.
            tpl = yaml.load(f, Loader=_CFNLoader)  # nosec B506

        # Extract parameters
        parameters = []
        for name, props in (tpl.get("Parameters") or {}).items():
            default = props.get("Default")
            parameters.append(ParameterInfo(
                name=name,
                type=props.get("Type", "String"),
                description=props.get("Description", ""),
                default=str(default) if default is not None else None,
                required=default is None,
                allowed_values=props.get("AllowedValues", []),
                allowed_pattern=props.get("AllowedPattern"),
                constraint_description=props.get("ConstraintDescription"),
                min_length=props.get("MinLength"),
                max_length=props.get("MaxLength"),
                min_value=props.get("MinValue"),
                max_value=props.get("MaxValue"),
            ))

        # Extract outputs
        outputs = []
        for name, props in (tpl.get("Outputs") or {}).items():
            outputs.append(OutputInfo(
                name=name,
                description=props.get("Description", ""),
            ))

        # Enrichment from static metadata
        meta = _TEMPLATE_METADATA.get(template_id, {})

        return TemplateInfo(
            template_id=template_id,
            category=category,
            display_name=meta.get("display_name", _derive_display_name(template_id)),
            description=tpl.get("Description", ""),
            file_path=str(path),
            parameters=parameters,
            outputs=outputs,
            use_case_summary=meta.get("use_case_summary", ""),
            prerequisites=meta.get("prerequisites", []),
            related_templates=meta.get("related_templates", []),
        )

    # --- Public API ---

    def list_templates(self, category: str | None = None) -> list[TemplateInfo]:
        """List all templates, optionally filtered by category."""
        templates = list(self._catalog.values())
        if category:
            templates = [t for t in templates if t.category == category]
        return templates

    def get_template(self, template_id: str) -> TemplateInfo | None:
        """Get a specific template by ID. Returns None if not found."""
        return self._catalog.get(template_id)

    def get_all_ids(self) -> list[str]:
        """Return all template IDs."""
        return list(self._catalog.keys())

    @property
    def count(self) -> int:
        return len(self._catalog)


def _derive_display_name(template_id: str) -> str:
    """Fallback: derive a display name from template_id if not in metadata."""
    return template_id.replace("-", " ").title()


# --- Singleton ---

_registry: TemplateRegistry | None = None


def get_registry() -> TemplateRegistry:
    """Get the template registry singleton."""
    global _registry
    if _registry is None:
        _registry = TemplateRegistry()
    return _registry
