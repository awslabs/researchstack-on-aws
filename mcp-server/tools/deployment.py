"""Deployment tools — stack lifecycle (deploy, status, connect, update, delete)."""

import json

import boto3

from mcp.server.mcpserver import MCPServer

from core.config import get_config
from core.deployer import (
    get_deployer, get_capabilities_for_template, DeploymentError, StackNotManagedError,
)
from core.template_registry import get_registry
from core.pricing_client import is_credentials_error, credentials_error_response
from core.capacity_client import get_capacity_checker, CapacityError


def _resolve_region(region: str | None) -> str:
    """Determine the deployment region.

    Precedence: explicit arg → SC-configured region (SC mode) → boto3 session
    default → us-east-1.
    """
    if region:
        return region
    config = get_config()
    if config.deployment_mode == "service-catalog":
        return config.service_catalog.region
    session_region = boto3.session.Session().region_name
    return session_region or "us-east-1"


def _not_managed_error(e: StackNotManagedError, stack_name: str) -> dict:
    """Agent-facing refusal for stacks ResearchStack didn't create."""
    return {
        "error": True,
        "error_type": "not_managed",
        "message": str(e),
        "details": {
            "stack_name": stack_name,
            "suggestion": "This server only manages stacks it deployed. Do not retry with "
                          "this stack; tell the user to manage it in the AWS console or CLI.",
        },
    }


def _validation_error(message: str, **details) -> dict:
    return {
        "error": True,
        "error_type": "validation",
        "message": message,
        "details": details,
    }


def register_deployment_tools(mcp: MCPServer) -> None:
    """Register all deployment tools with the MCP server."""

    @mcp.tool()
    async def generate_deployment_config(
        template_id: str,
        parameters: dict,
        stack_name: str | None = None,
    ) -> dict:
        """Generate a deployment configuration for a template. Returns the config content, explains what will be created, and flags any missing required parameters. Does NOT deploy — use deploy_stack for that."""
        registry = get_registry()
        tpl = registry.get_template(template_id)
        if tpl is None:
            return _validation_error(
                f"Template '{template_id}' not found.",
                available_templates=registry.get_all_ids(),
            )

        required = [p.name for p in tpl.parameters if p.required]
        missing = [name for name in required if name not in parameters]

        config = {
            "template": template_id,
            "stack_name": stack_name or f"researchstack-{template_id}",
            "parameters": parameters,
        }

        return {
            "config_json": json.dumps(config, indent=2),
            "template_display_name": tpl.display_name,
            "what_will_be_created": tpl.description,
            "prerequisites": tpl.prerequisites,
            "missing_required_params": missing,
            "ready_to_deploy": len(missing) == 0,
        }

    @mcp.tool()
    async def check_instance_capacity(instance_type: str, region: str | None = None) -> dict:
        """Check whether an EC2 instance type can actually launch in a region BEFORE deploying — avoids slow deploy-and-rollback cycles on capacity failures. Especially useful for GPU types (g/p-series), which often fail to launch due to per-AZ availability or region-wide shortages. Returns which AZs offer the type, Spot placement scores (a 1-10 likelihood proxy), and a recommendation. Call this first when deploying scarce/GPU instances; if it reports 'scarce', prefer a Capacity Reservation, a different instance family, or another region rather than repeatedly retrying."""
        resolved_region = _resolve_region(region)
        try:
            checker = get_capacity_checker(region=resolved_region)
            return checker.assess(instance_type)
        except CapacityError as e:
            return {
                "error": True,
                "error_type": "aws_rejected",
                "message": f"Could not check capacity for {instance_type}: {e}",
                "details": {
                    "region": resolved_region,
                    "suggestion": "Verify the instance type name and that your credentials allow "
                                  "ec2:DescribeInstanceTypeOfferings and ec2:GetSpotPlacementScores "
                                  "(both are standard read-only EC2 permissions).",
                },
            }
        except Exception as e:
            if is_credentials_error(e):
                return credentials_error_response()
            raise

    @mcp.tool()
    async def deploy_stack(
        template_id: str,
        stack_name: str,
        parameters: dict,
        region: str | None = None,
    ) -> dict:
        """Deploy a ResearchStack template as a CloudFormation stack (or Service Catalog product in SC mode). Validates required parameters before deploying. In SC mode, deployment is governed by launch roles."""
        registry = get_registry()
        tpl = registry.get_template(template_id)
        if tpl is None:
            return _validation_error(
                f"Template '{template_id}' not found.",
                available_templates=registry.get_all_ids(),
            )

        # Pre-flight: all required params present
        required = [p.name for p in tpl.parameters if p.required]
        missing = [name for name in required if name not in parameters]
        if missing:
            return _validation_error(
                f"Missing required parameters: {', '.join(missing)}",
                missing_required_params=missing,
                suggestion="Provide all required parameters. Use get_template_details to see them.",
            )

        resolved_region = _resolve_region(region)
        capabilities = get_capabilities_for_template(template_id)

        try:
            deployer = get_deployer(region=resolved_region)
            result = deployer.create(
                stack_name=stack_name,
                parameters=parameters,
                template_id=template_id,
                template_path=tpl.file_path,
                capabilities=capabilities,
            )
        except DeploymentError as e:
            return {
                "error": True,
                "error_type": "aws_rejected",
                "message": f"CloudFormation rejected the deployment: {e}",
                "details": {"stack_name": stack_name, "region": resolved_region},
            }
        except Exception as e:
            if is_credentials_error(e):
                return credentials_error_response()
            raise

        return {
            "stack_id": result["stack_id"],
            "stack_name": stack_name,
            "deployment_mode": get_config().deployment_mode,
            "region": resolved_region,
            "status": "CREATE_IN_PROGRESS",
            "next_steps": (
                f"Deployment started. Use check_stack_status('{stack_name}') to monitor progress "
                f"(typically 2-5 minutes). Once complete, use get_connection_info('{stack_name}') "
                f"for access details."
            ),
        }

    @mcp.tool()
    async def check_stack_status(stack_name: str, region: str | None = None) -> dict:
        """Check the current status of a deployed stack. Returns status, recent events, and — if the deployment failed — the root-cause failure event."""
        resolved_region = _resolve_region(region)
        try:
            deployer = get_deployer(region=resolved_region)
            status = deployer.status(stack_name)
        except StackNotManagedError as e:
            return _not_managed_error(e, stack_name)
        except DeploymentError as e:
            return _validation_error(
                f"Stack '{stack_name}' not found.",
                region=resolved_region,
                suggestion="Check the stack name. It may still be initializing, or in a different region.",
                _underlying=str(e),
            )
        except Exception as e:
            if is_credentials_error(e):
                return credentials_error_response()
            raise

        # On failure/rollback, surface the first failure event as the root cause
        if "FAILED" in status["status"] or "ROLLBACK" in status["status"]:
            failure = deployer.first_failure_event(stack_name)
            if failure:
                status["failure_root_cause"] = failure
                status["error_type"] = "deployment_failed"

        return status

    @mcp.tool()
    async def get_connection_info(stack_name: str, region: str | None = None) -> dict:
        """Get connection and access details for a deployed stack — SSM commands, URLs, mount points, and next steps based on the resource type."""
        resolved_region = _resolve_region(region)
        try:
            deployer = get_deployer(region=resolved_region)
            outputs = deployer.outputs(stack_name)
        except StackNotManagedError as e:
            return _not_managed_error(e, stack_name)
        except DeploymentError as e:
            return _validation_error(
                f"Could not get outputs for '{stack_name}'.",
                region=resolved_region,
                suggestion="Verify the stack exists and has finished deploying (CREATE_COMPLETE).",
                _underlying=str(e),
            )
        except Exception as e:
            if is_credentials_error(e):
                return credentials_error_response()
            raise

        if not outputs:
            return {
                "stack_name": stack_name,
                "outputs": {},
                "note": "No outputs available yet. The stack may still be deploying — check_stack_status first.",
            }

        return {
            "stack_name": stack_name,
            "outputs": outputs,
            "next_steps": _connection_guidance(outputs),
        }

    @mcp.tool()
    async def update_stack(stack_name: str, parameters: dict, region: str | None = None) -> dict:
        """Update parameters on an existing stack (e.g., resize instance, add storage, change idle timeout). Only specify parameters to change — all others are preserved."""
        resolved_region = _resolve_region(region)
        try:
            deployer = get_deployer(region=resolved_region)
            result = deployer.update(stack_name, parameters)
        except StackNotManagedError as e:
            return _not_managed_error(e, stack_name)
        except DeploymentError as e:
            return {
                "error": True,
                "error_type": "aws_rejected",
                "message": f"Update failed: {e}",
                "details": {
                    "stack_name": stack_name,
                    "suggestion": "The stack may not exist, be mid-update, or the change may be invalid. "
                                  "Common: 'No updates are to be performed' means the values match current.",
                },
            }
        except Exception as e:
            if is_credentials_error(e):
                return credentials_error_response()
            raise

        return {
            "stack_id": result["stack_id"],
            "stack_name": stack_name,
            "what_changed": parameters,
            "status": "UPDATE_IN_PROGRESS",
            "next_steps": f"Use check_stack_status('{stack_name}') to monitor the update.",
        }

    @mcp.tool()
    async def delete_stack(stack_name: str, confirm: bool = False, region: str | None = None) -> dict:
        """Delete a deployed stack and all its resources. First call WITHOUT confirm to see what will be destroyed; call again with confirm=true to execute. Blocked if the administrator enabled deletion_protection."""
        config = get_config()
        if config.deletion_protection:
            return {
                "error": True,
                "error_type": "permission_denied",
                "message": "Stack deletion is disabled by your administrator (deletion_protection is enabled).",
                "details": {
                    "suggestion": "Delete via the AWS console/CLI, or ask an administrator to disable "
                                  "deletion_protection in the MCP server config.",
                },
            }

        resolved_region = _resolve_region(region)

        try:
            deployer = get_deployer(region=resolved_region)

            if not confirm:
                # Preview: enumerate what will be destroyed
                resources = deployer.list_resources(stack_name)
                preview = {
                    "confirmation_required": True,
                    "stack_name": stack_name,
                    "resources_to_destroy": resources,
                    "warning": (
                        f"This will permanently delete {len(resources)} resource(s) in stack "
                        f"'{stack_name}'. This cannot be undone. Call delete_stack again with "
                        f"confirm=true to proceed."
                    ),
                    "note": "S3 buckets with data won't delete until emptied — CloudFormation protects them.",
                }
                # If the stack contains S3 storage, surface a data-loss warning so
                # the user backs up or migrates BEFORE deleting. This includes the
                # S3 Files backing bucket auto-created for EC2 storage, whose
                # contents ARE the researcher's data. Also flag the versioned-bucket
                # gotcha up front, since it otherwise surfaces as an opaque
                # DELETE_FAILED mid-operation.
                bucket_types = ("S3::Bucket", "S3Files::FileSystem")
                has_data_store = any(
                    any(bt in r.get("type", "") for bt in bucket_types) for r in resources
                )
                if has_data_store:
                    preview["data_warning"] = (
                        "This stack includes S3 storage (an S3 bucket and/or an S3 Files "
                        "filesystem). Deleting the stack destroys that storage and everything in it. "
                        "Before confirming, tell the user to back up or migrate any data they want to "
                        "keep (e.g. 'aws s3 sync s3://<bucket>/ ./local-copy/' or copy it to another "
                        "bucket). Note: a versioned bucket that still contains objects will BLOCK the "
                        "delete (CloudFormation returns DELETE_FAILED) until every object version and "
                        "delete marker is removed — so empty it deliberately, don't rely on the delete "
                        "to clear it."
                    )
                return preview

            result = deployer.delete(stack_name)
        except StackNotManagedError as e:
            return _not_managed_error(e, stack_name)
        except DeploymentError as e:
            return _validation_error(
                f"Could not delete '{stack_name}'.",
                _underlying=str(e),
                suggestion="Verify the stack name and region.",
            )
        except Exception as e:
            if is_credentials_error(e):
                return credentials_error_response()
            raise

        return {
            "stack_name": stack_name,
            "status": result["status"],
            "next_steps": f"Deletion started. Use check_stack_status('{stack_name}') to confirm completion.",
        }


def _connection_guidance(outputs: dict) -> list[str]:
    """Turn stack outputs into human-actionable connection steps."""
    steps = []
    keys = set(outputs.keys())

    if any("SSM" in k for k in keys):
        steps.append(
            "Connect via SSM Session Manager using the command in the outputs "
            "(requires the Session Manager plugin for the AWS CLI). No SSH key needed."
        )
        steps.append(
            "Once connected, switch to the default login user before working: "
            "'sudo su - ec2-user' on Amazon Linux, or 'sudo su - ubuntu' on Ubuntu. "
            "SSM drops you in as 'ssm-user' (effectively root), but the mounted storage "
            "(/mnt/s3files, /mnt/efs) is owned by the default login user — write as that "
            "user so your files aren't created as root and to keep permissions consistent."
        )
    if any("SSH" in k for k in keys):
        steps.append("SSH is available if you deployed with a key pair — see the SSH output.")
    if any("Bucket" in k for k in keys):
        steps.append("Upload data to the S3 bucket via the console or 'aws s3 cp/sync'.")
    if any("FileSystem" in k or "Efs" in k for k in keys):
        steps.append("Mount the filesystem on an instance using the filesystem ID in the outputs.")
    if any("Domain" in k for k in keys):
        steps.append("Assign users to the SageMaker Studio domain in the SageMaker console, then launch Studio from the IDC portal.")

    if not steps:
        steps.append("See the outputs above for resource IDs and access details.")
    return steps
