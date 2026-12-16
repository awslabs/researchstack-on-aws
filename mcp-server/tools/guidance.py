"""Guidance tools — template discovery, recommendations, and documentation Q&A."""

from mcp.server.mcpserver import MCPServer

from core.config import get_config
from core.template_registry import get_registry
from core.docs_reader import get_docs_reader


# Advisory surfaced by the discovery tools when the server is in Service Catalog
# mode. Discovery reads the bundled source templates, which are NOT mode-aware:
# they don't reflect which products an org actually published, nor any
# parameters the org constrained on the Service Catalog product (allowed
# instance types, mandatory tags, region locks). Deployment IS governed (it goes
# through the SC product's launch role), so the honest signal is "these are
# reference templates; the entitled product may differ — verify before relying
# on defaults." No AWS call is made to produce this; it's a static heads-up.
_SC_MODE_ADVISORY = (
    "This server is in Service Catalog mode: deployment is governed and goes "
    "through the organization's Service Catalog product (under a launch role), "
    "not raw CloudFormation. The template details shown here come from the "
    "bundled reference templates and may not reflect the org's actual catalog — "
    "the org may publish only a subset of products, or constrain parameters "
    "(e.g. allowed instance types, required tags, region). Treat these as "
    "guidance; the entitled Service Catalog product is the source of truth, and "
    "any restriction surfaces at deploy time."
)


def _sc_advisory() -> str | None:
    """Return the SC-mode advisory string, or None when not in SC mode."""
    if get_config().deployment_mode == "service-catalog":
        return _SC_MODE_ADVISORY
    return None


def register_guidance_tools(mcp: MCPServer) -> None:
    """Register all guidance tools with the MCP server."""

    @mcp.tool()
    async def list_templates(category: str | None = None) -> dict:
        """List all available ResearchStack templates with metadata. Optionally filter by category (compute, storage, ml, networking, governance)."""
        registry = get_registry()
        templates = registry.list_templates(category)
        result = {
            "templates": [
                {
                    "id": t.template_id,
                    "display_name": t.display_name,
                    "category": t.category,
                    "description": t.description,
                    "use_case_summary": t.use_case_summary,
                }
                for t in templates
            ],
            "count": len(templates),
        }
        advisory = _sc_advisory()
        if advisory:
            result["service_catalog_notice"] = advisory
        return result

    @mcp.tool()
    async def get_template_details(template_id: str) -> dict:
        """Get full details for a specific template including all parameters, defaults, constraints, and deployment guidance."""
        registry = get_registry()
        tpl = registry.get_template(template_id)

        if tpl is None:
            available = registry.get_all_ids()
            return {
                "error": True,
                "error_type": "validation",
                "message": f"Template '{template_id}' not found.",
                "details": {
                    "available_templates": available,
                    "suggestion": f"Use one of: {', '.join(available)}",
                },
            }

        result = {
            "id": tpl.template_id,
            "display_name": tpl.display_name,
            "category": tpl.category,
            "description": tpl.description,
            "use_case_summary": tpl.use_case_summary,
            "prerequisites": tpl.prerequisites,
            "related_templates": tpl.related_templates,
            "parameters": [
                {
                    "name": p.name,
                    "type": p.type,
                    "description": p.description,
                    "required": p.required,
                    "default": p.default,
                    "allowed_values": p.allowed_values if p.allowed_values else None,
                    "allowed_pattern": p.allowed_pattern,
                    "constraint_description": p.constraint_description,
                }
                for p in tpl.parameters
            ],
            "outputs": [
                {"name": o.name, "description": o.description}
                for o in tpl.outputs
            ],
        }
        advisory = _sc_advisory()
        if advisory:
            result["service_catalog_notice"] = advisory
        return result

    @mcp.tool()
    async def recommend_templates(workload_description: str) -> dict:
        """Recommend templates for a research workload. Describe what you need to compute, store, or analyze and get ranked recommendations with reasoning. Returns structured template data for the AI to reason over."""
        registry = get_registry()
        all_templates = registry.list_templates()

        # Return all template metadata structured for the LLM to reason over.
        # The LLM does the matching — we provide the data.
        recommendations = []
        for t in all_templates:
            required_params = [p.name for p in t.parameters if p.required]
            recommendations.append({
                "template_id": t.template_id,
                "display_name": t.display_name,
                "category": t.category,
                "description": t.description,
                "use_case_summary": t.use_case_summary,
                "prerequisites": t.prerequisites,
                "related_templates": t.related_templates,
                "required_params": required_params,
                "total_params": len(t.parameters),
            })

        result = {
            "workload_description": workload_description,
            "available_templates": recommendations,
            "guidance": (
                "Based on the workload description, recommend the most appropriate template(s). "
                "Consider: compute needs (CPU vs memory vs GPU), storage type (object vs filesystem vs parallel), "
                "deployment order (VPC first if needed), and cost sensitivity (Spot for batch, on-demand for interactive). "
                "Suggest a deployment order if multiple templates are needed. "
                "STORAGE OPTIONS — match to the workload, and evaluate all of them rather than ranking by "
                "name familiarity (S3 Files is newer and easy to overlook). "
                "To attach storage to an EC2 instance, storage is DECOUPLED: deploy the storage template "
                "first, then pass its ID to the EC2 template. The EC2 templates do NOT create storage "
                "themselves — they only mount/reference what already exists, via three parameters: "
                "S3FilesFileSystemId (mount an S3 Files filesystem at /mnt/s3files), EfsFileSystemId (mount "
                "EFS at /mnt/efs), or S3BucketName (CLI read/write to a plain bucket, NO mount). "
                "The storage templates — the discriminator is the ACCESS PATTERN, not AZ count "
                "(s3-files and efs both create mount targets in 1-2 AZs; pass 1 or 2 subnets): "
                "'s3-files' = POSIX mount backed by S3; data billed at S3 storage rates plus S3 Files charges for the active working set, usually far less than EFS for storage-heavy data. Best default for a mounted "
                "filesystem: a single instance, OR multiple instances that mostly READ or write to "
                "SEPARATE files. It wraps a NEW or EXISTING bucket (set ExistingS3BucketName) and outputs a "
                "FileSystemId for the EC2 S3FilesFileSystemId parameter. IMPORTANT: S3 Files REQUIRES the "
                "backing bucket to have versioning ENABLED — deploying with a NEW bucket handles this "
                "automatically, but if you pass an EXISTING bucket via ExistingS3BucketName you must enable "
                "versioning on it first ('aws s3api put-bucket-versioning --bucket <name> "
                "--versioning-configuration Status=Enabled'), or the filesystem create fails and the stack "
                "rolls back. "
                "'efs-shared-storage' = choose over s3-files ONLY when multiple instances write to the SAME "
                "files CONCURRENTLY and need real-time POSIX consistency (the one thing s3-files does not "
                "guarantee). Costlier; outputs an id for EfsFileSystemId. "
                "'fsx-lustre' = high-throughput parallel I/O for multi-node HPC / tightly-coupled jobs. "
                "'s3-research-bucket' = object storage with NO mount, for SDK/CLI access, archival, or "
                "sharing (use its name with the EC2 S3BucketName parameter for CLI access). "
                "For high random-IOPS scratch during a run, prefer the instance's local EBS/NVMe and sync "
                "results to durable storage afterward. "
                "GOVERNANCE — whenever the workload deploys billable compute (EC2, GPU, ParallelCluster), "
                "proactively recommend the 'budget-alert' template alongside it. Research users are "
                "typically grant-funded, and a forgotten instance or runaway job can quietly consume a "
                "grant. budget-alert is frictionless: it defaults to ACCOUNT-WIDE spend tracking with no "
                "prerequisites (just a monthly amount + notification email) and emails at 50/80/100% of the "
                "budget. Suggest it by default for any compute deployment unless the user declines; don't "
                "wait to be asked."
            ),
        }
        advisory = _sc_advisory()
        if advisory:
            result["service_catalog_notice"] = advisory
        return result

    @mcp.tool()
    async def get_guidance(topic: str) -> dict:
        """Get guidance from ResearchStack documentation on a specific topic. Covers: research lifecycle phases, cost optimization, connecting to resources, data transfer, security, and template configuration."""
        reader = get_docs_reader()
        results = reader.search(topic)

        if not results:
            return {
                "content": "No specific documentation found for this topic.",
                "available_topics": reader.list_topics(),
                "suggestion": "Try a more specific question, or ask about: connecting, costs, data transfer, security, lifecycle, Spot instances, or a specific template name.",
            }

        return {
            "results": [
                {
                    "content": section["content"],
                    "source_file": section["source_file"],
                    "heading": section["heading"],
                }
                for section in results
            ],
            "result_count": len(results),
        }
