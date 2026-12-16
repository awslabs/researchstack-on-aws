"""Deployment backend — CloudFormation (direct mode) and Service Catalog (SC mode).

Phase 4 implements DirectDeployer (CloudFormation). SCDeployer (Phase 5) will
share the same method interface so the tools stay deployment-mode agnostic.
"""

from pathlib import Path

import boto3


class DeploymentError(Exception):
    """Raised when a deployment operation fails (stack not found, CFN rejection)."""


class StackNotManagedError(DeploymentError):
    """Raised when asked to read or change a stack ResearchStack didn't create.

    The calling agent can name any stack in the account. Without this check,
    update/delete would act on unrelated stacks (and update passes
    CAPABILITY_NAMED_IAM). Subclasses DeploymentError so any caller that only
    catches DeploymentError still refuses safely.
    """


# Stack-level ownership tag set by DirectDeployer.create(). Same key/value the
# templates already put on every resource, so tag propagation changes nothing.
MANAGED_TAG_KEY = "ManagedBy"
MANAGED_TAG_VALUE = "ResearchStack"


def _not_managed(stack_name: str, why: str) -> StackNotManagedError:
    return StackNotManagedError(
        f"Stack '{stack_name}' was not created by ResearchStack ({why}), so this "
        f"server won't read or change it. Manage it directly in CloudFormation or "
        f"Service Catalog."
    )


# Templates that create IAM resources need IAM capabilities; ParallelCluster's
# nested-stack macro needs AUTO_EXPAND.
_IAM_TEMPLATES = {
    "ec2-general-purpose", "ec2-compute-optimized", "ec2-memory-optimized",
    "ec2-accelerated-gpu", "ec2-spot-fleet", "parallelcluster-hpc",
    "efs-shared-storage", "s3-files", "fsx-lustre", "sagemaker-studio",
    "research-vpc", "budget-alert",
}
_AUTO_EXPAND_TEMPLATES = {"parallelcluster-hpc"}


def get_capabilities_for_template(template_id: str) -> list[str]:
    """Return the CloudFormation capabilities a template requires."""
    caps = []
    if template_id in _IAM_TEMPLATES:
        caps.extend(["CAPABILITY_IAM", "CAPABILITY_NAMED_IAM"])
    if template_id in _AUTO_EXPAND_TEMPLATES:
        caps.append("CAPABILITY_AUTO_EXPAND")
    return caps


class DirectDeployer:
    """Deploys ResearchStack templates as CloudFormation stacks directly."""

    def __init__(self, cfn_client=None, region: str = "us-east-1"):
        self._cfn = cfn_client or boto3.client("cloudformation", region_name=region)

    # --- Create ---

    def create(self, stack_name: str, parameters: dict,
               template_path: str, capabilities: list[str],
               template_id: str | None = None) -> dict:
        """Create a CloudFormation stack. Returns {stack_id}.

        template_id is accepted (and ignored) so the tool layer can call create()
        with the same arguments for both DirectDeployer and SCDeployer."""
        template_body = Path(template_path).read_text(encoding="utf-8")
        try:
            resp = self._cfn.create_stack(
                StackName=stack_name,
                TemplateBody=template_body,
                Parameters=self._to_cfn_params(parameters),
                Capabilities=capabilities,
                # Marks the stack as ResearchStack-owned; every later operation
                # checks this tag before reading or changing the stack.
                Tags=[{"Key": MANAGED_TAG_KEY, "Value": MANAGED_TAG_VALUE}],
            )
        except self._cfn.exceptions.ClientError as e:
            raise DeploymentError(str(e)) from e
        return {"stack_id": resp["StackId"]}

    # --- Status ---

    def _describe_managed(self, stack_name: str) -> dict:
        """describe_stacks, refusing stacks without the ResearchStack ownership tag.

        Raises DeploymentError if the stack doesn't exist, StackNotManagedError
        if it exists but ResearchStack didn't create it.
        """
        try:
            resp = self._cfn.describe_stacks(StackName=stack_name)
        except self._cfn.exceptions.ClientError as e:
            raise DeploymentError(f"Stack '{stack_name}' not found: {e}") from e
        stack = resp["Stacks"][0]
        tags = {t["Key"]: t["Value"] for t in stack.get("Tags", [])}
        if tags.get(MANAGED_TAG_KEY) != MANAGED_TAG_VALUE:
            raise _not_managed(
                stack_name, f"no {MANAGED_TAG_KEY}={MANAGED_TAG_VALUE} stack tag")
        return stack

    def status(self, stack_name: str) -> dict:
        """Return current status, reason, timestamps, and recent events."""
        stack = self._describe_managed(stack_name)
        return {
            "status": stack["StackStatus"],
            "status_reason": stack.get("StackStatusReason"),
            "created_at": str(stack.get("CreationTime", "")),
            "last_updated": str(stack.get("LastUpdatedTime", "")),
            "recent_events": self._recent_events(stack_name),
        }

    def _recent_events(self, stack_name: str, limit: int = 5) -> list[dict]:
        try:
            resp = self._cfn.describe_stack_events(StackName=stack_name)
        except self._cfn.exceptions.ClientError:
            return []
        events = []
        for e in resp.get("StackEvents", [])[:limit]:
            events.append({
                "timestamp": str(e.get("Timestamp", "")),
                "resource": e.get("LogicalResourceId"),
                "status": e.get("ResourceStatus"),
                "reason": e.get("ResourceStatusReason"),
            })
        return events

    def first_failure_event(self, stack_name: str) -> dict | None:
        """Find the first FAILED event — the root cause of a rollback."""
        try:
            resp = self._cfn.describe_stack_events(StackName=stack_name)
        except self._cfn.exceptions.ClientError:
            return None
        # Events are newest-first; reverse to find the earliest failure.
        for e in reversed(resp.get("StackEvents", [])):
            if e.get("ResourceStatus", "").endswith("FAILED"):
                return {
                    "resource": e.get("LogicalResourceId"),
                    "status": e.get("ResourceStatus"),
                    "reason": e.get("ResourceStatusReason"),
                    "timestamp": str(e.get("Timestamp", "")),
                }
        return None

    # --- Outputs ---

    def outputs(self, stack_name: str) -> dict:
        """Return the stack's outputs as a {key: value} dict."""
        outputs = {}
        for o in self._describe_managed(stack_name).get("Outputs", []):
            outputs[o["OutputKey"]] = o["OutputValue"]
        return outputs

    # --- Parameters ---

    def get_parameters(self, stack_name: str) -> dict:
        """Return the stack's current parameter values as {key: value}.

        Also the ownership gate for update(), which calls this first."""
        params = {}
        for p in self._describe_managed(stack_name).get("Parameters", []):
            params[p["ParameterKey"]] = p["ParameterValue"]
        return params

    # --- Update ---

    def update(self, stack_name: str, parameters: dict) -> dict:
        """Update stack parameters. Unspecified params keep their current values.
        Reuses the existing template.

        We read the current parameter values and pass them all explicitly
        (merging in the caller's changes) rather than using UsePreviousValue.
        This behaves identically on real CloudFormation but avoids a moto quirk
        where UsePreviousValue on a defaulted parameter raises."""
        current = self.get_parameters(stack_name)
        merged = {**current, **{k: str(v) for k, v in parameters.items()}}
        cfn_params = [
            {"ParameterKey": key, "ParameterValue": value}
            for key, value in merged.items()
        ]

        capabilities = ["CAPABILITY_IAM", "CAPABILITY_NAMED_IAM", "CAPABILITY_AUTO_EXPAND"]
        try:
            resp = self._cfn.update_stack(
                StackName=stack_name,
                UsePreviousTemplate=True,
                Parameters=cfn_params,
                Capabilities=capabilities,
            )
        except self._cfn.exceptions.ClientError as e:
            raise DeploymentError(str(e)) from e
        return {"stack_id": resp["StackId"]}

    # --- Delete ---

    def delete(self, stack_name: str) -> dict:
        """Delete a stack ResearchStack created."""
        self._describe_managed(stack_name)
        try:
            self._cfn.delete_stack(StackName=stack_name)
        except self._cfn.exceptions.ClientError as e:
            raise DeploymentError(str(e)) from e
        return {"status": "DELETE_IN_PROGRESS"}

    def list_resources(self, stack_name: str) -> list[dict]:
        """List the resources a stack manages (used to preview a deletion)."""
        self._describe_managed(stack_name)
        try:
            resp = self._cfn.describe_stack_resources(StackName=stack_name)
        except self._cfn.exceptions.ClientError as e:
            raise DeploymentError(f"Stack '{stack_name}' not found: {e}") from e
        return [
            {
                "logical_id": r["LogicalResourceId"],
                "type": r["ResourceType"],
                "status": r.get("ResourceStatus"),
            }
            for r in resp.get("StackResources", [])
        ]

    # --- Helpers ---

    @staticmethod
    def _to_cfn_params(parameters: dict) -> list[dict]:
        return [
            {"ParameterKey": k, "ParameterValue": str(v)}
            for k, v in parameters.items()
        ]


class SCDeployer:
    """Deploys ResearchStack templates as Service Catalog provisioned products.

    In SC mode, deployments go through the governed launch-role path an admin
    set up (via the service-catalog/ CDK). Researchers get least-privilege
    provisioning without knowing it.

    Product discovery: maps template_id -> product display name (from the
    portfolio TOML, the source of truth) -> SC product ID. Fails loudly if a
    product isn't published — never guesses.

    access_mode selects the discovery API surface:
      "end-user" (default) — researcher in a spoke account with an access
        principal on a shared portfolio; discovery uses search_products (the
        API those principals are granted). No portfolio-admin access needed.
      "admin" — caller has portfolio-admin visibility (e.g. the hub account);
        discovery uses search_products_as_admin scoped to portfolio_id.

    The lifecycle APIs (list_launch_paths, list_provisioning_artifacts,
    provision/update/terminate/describe) are end-user-callable and identical in
    both modes.
    """

    def __init__(self, sc_client, portfolio_id: str | None,
                 template_display_names: dict[str, str],
                 access_mode: str = "end-user"):
        self._sc = sc_client
        self._portfolio_id = portfolio_id
        # template_id -> display name (from portfolio TOML)
        self._display_names = template_display_names
        # "end-user" (researcher on a shared portfolio) or "admin" (portfolio
        # owner, typically the hub account). Decides the discovery API surface.
        self._access_mode = access_mode
        self._product_cache: dict[str, str] | None = None  # display name -> product id

    # --- Product discovery ---

    def _portfolio_products(self) -> dict[str, str]:
        """Return {product display name: product id} for accessible products, cached.

        End-user mode uses search_products — the API a researcher's access
        principal (e.g. AWSServiceCatalogEndUserAccess) is granted on a shared
        portfolio. It returns every product the caller can see (across all
        shared portfolios) as a flat ProductViewSummaries list, without a
        PortfolioId filter. Since ResearchStack product display names are
        distinct, matching by name is sufficient and avoids needing admin
        visibility of the portfolio.

        Admin mode uses search_products_as_admin scoped to the portfolio — the
        original behavior, for a caller with portfolio-admin access.
        """
        if self._product_cache is None:
            if self._access_mode == "admin":
                resp = self._sc.search_products_as_admin(PortfolioId=self._portfolio_id)
                self._product_cache = {
                    d["ProductViewSummary"]["Name"]: d["ProductViewSummary"]["ProductId"]
                    for d in resp.get("ProductViewDetails", [])
                }
            else:
                self._product_cache = self._search_products_as_end_user()
        return self._product_cache

    def _search_products_as_end_user(self) -> dict[str, str]:
        """Page through search_products and return {product name: product id}."""
        products: dict[str, str] = {}
        page_token = None
        while True:
            kwargs = {"PageToken": page_token} if page_token else {}
            resp = self._sc.search_products(**kwargs)
            for summary in resp.get("ProductViewSummaries", []):
                products[summary["Name"]] = summary["ProductId"]
            page_token = resp.get("NextPageToken")
            if not page_token:
                break
        return products

    def resolve_product_id(self, template_id: str) -> str:
        """Map a template_id to its SC product ID via the display-name chain."""
        display_name = self._display_names.get(template_id)
        if display_name is None:
            raise DeploymentError(
                f"Template '{template_id}' has no known Service Catalog product mapping. "
                f"Is it defined in the portfolio configuration?"
            )
        products = self._portfolio_products()
        product_id = products.get(display_name)
        if product_id is None:
            where = (
                f"portfolio '{self._portfolio_id}'" if self._access_mode == "admin"
                else "the products shared with this account"
            )
            raise DeploymentError(
                f"Product '{display_name}' (for template '{template_id}') was not found in "
                f"{where}. Available products: {sorted(products)}. The product may not be "
                f"published, or the portfolio may not be shared with (or accepted by) this "
                f"account. Check the Service Catalog setup."
            )
        return product_id

    def _active_artifact_id(self, product_id: str) -> str:
        resp = self._sc.list_provisioning_artifacts(ProductId=product_id)
        for a in resp.get("ProvisioningArtifactDetails", []):
            if a.get("Active"):
                return a["Id"]
        raise DeploymentError(f"No active provisioning artifact for product {product_id}.")

    def _launch_path_id(self, product_id: str) -> str:
        resp = self._sc.list_launch_paths(ProductId=product_id)
        paths = resp.get("LaunchPathSummaries", [])
        if not paths:
            raise DeploymentError(
                f"No launch path for product {product_id}. The portfolio may not be "
                f"shared with this account, or access not granted."
            )
        return paths[0]["Id"]

    # --- Lifecycle (same interface as DirectDeployer) ---

    def create(self, stack_name: str, parameters: dict,
               template_id: str, template_path: str | None = None,
               capabilities: list[str] | None = None) -> dict:
        """Provision a product. Returns {stack_id} (the provisioned product id).

        template_path and capabilities are accepted (and ignored) so the tool
        layer can call create() with the same arguments for both deployers —
        SC handles the template and permissions via the launch role."""
        product_id = self.resolve_product_id(template_id)
        artifact_id = self._active_artifact_id(product_id)
        path_id = self._launch_path_id(product_id)
        try:
            resp = self._sc.provision_product(
                ProductId=product_id,
                ProvisioningArtifactId=artifact_id,
                PathId=path_id,
                ProvisionedProductName=stack_name,
                ProvisioningParameters=[
                    {"Key": k, "Value": str(v)} for k, v in parameters.items()
                ],
            )
        except self._sc.exceptions.ClientError as e:
            raise DeploymentError(str(e)) from e
        return {"stack_id": resp["RecordDetail"]["ProvisionedProductId"]}

    def _require_managed(self, stack_name: str) -> dict:
        """Return the provisioned product's detail, refusing non-ResearchStack products.

        A provisioned product is ResearchStack-owned if its ProductId is one of
        the ResearchStack products named in the portfolio TOML. End-user
        search_products returns every product the user can see across all
        shared portfolios, so visibility alone doesn't establish ownership.
        """
        try:
            resp = self._sc.describe_provisioned_product(Name=stack_name)
        except Exception as e:
            if self._is_not_found(e):
                raise DeploymentError(f"Provisioned product '{stack_name}' not found: {e}") from e
            raise
        detail = resp["ProvisionedProductDetail"]
        ours = set(self._display_names.values())
        managed_ids = {pid for name, pid in self._portfolio_products().items() if name in ours}
        if detail.get("ProductId") not in managed_ids:
            raise _not_managed(stack_name, "it is not a ResearchStack Service Catalog product")
        return detail

    def status(self, stack_name: str) -> dict:
        detail = self._require_managed(stack_name)
        return {
            "status": detail["Status"],
            "status_reason": detail.get("StatusMessage"),
            "recent_events": [],  # SC exposes record history; kept minimal here
        }

    def outputs(self, stack_name: str) -> dict:
        self._require_managed(stack_name)
        try:
            resp = self._sc.get_provisioned_product_outputs(ProvisionedProductName=stack_name)
        except Exception as e:
            if self._is_not_found(e):
                raise DeploymentError(f"No outputs for '{stack_name}': {e}") from e
            raise
        return {o["OutputKey"]: o["OutputValue"] for o in resp.get("Outputs", [])}

    def update(self, stack_name: str, parameters: dict) -> dict:
        """Update a provisioned product's parameters. Only changed params are
        sent; SC uses UsePreviousValue for the rest."""
        self._require_managed(stack_name)
        try:
            resp = self._sc.update_provisioned_product(
                ProvisionedProductName=stack_name,
                ProvisioningParameters=[
                    {"Key": k, "Value": str(v)} for k, v in parameters.items()
                ],
            )
        except self._sc.exceptions.ClientError as e:
            raise DeploymentError(str(e)) from e
        return {"stack_id": resp["RecordDetail"]["ProvisionedProductId"]}

    def delete(self, stack_name: str) -> dict:
        self._require_managed(stack_name)
        try:
            self._sc.terminate_provisioned_product(ProvisionedProductName=stack_name)
        except self._sc.exceptions.ClientError as e:
            raise DeploymentError(str(e)) from e
        return {"status": "DELETE_IN_PROGRESS"}

    def list_resources(self, stack_name: str) -> list[dict]:
        """SC provisioned products map to a CFN stack; detailed resource
        enumeration would require the underlying stack. For the delete preview
        we return the provisioned product itself as the unit being destroyed."""
        self._require_managed(stack_name)
        return [{"logical_id": stack_name, "type": "ServiceCatalog::ProvisionedProduct",
                 "status": "PROVISIONED"}]

    @staticmethod
    def _is_not_found(exc: Exception) -> bool:
        return "ResourceNotFound" in type(exc).__name__ or "not found" in str(exc).lower()


# --- Factory ---

def get_deployer(region: str | None = None):
    """Return the deployer for the configured deployment mode.

    'direct' -> DirectDeployer (CloudFormation).
    'service-catalog' -> SCDeployer, with the template->display-name map read
    from the portfolio TOML and the portfolio ID discovered or configured.
    """
    import boto3

    from core.config import get_config

    config = get_config()
    if config.deployment_mode == "service-catalog":
        sc = config.service_catalog
        sc_client = boto3.client("servicecatalog", region_name=sc.region)
        # In admin mode the portfolio ID scopes search_products_as_admin, so we
        # need one — use the configured ID or discover it by name. In end-user
        # mode search_products isn't portfolio-scoped, so the ID is optional
        # (kept only for clearer error messages if pinned); never call the
        # admin-only list_portfolios there.
        if sc.access_mode == "admin":
            portfolio_id = sc.portfolio_id or _discover_portfolio_id(sc_client)
        else:
            portfolio_id = sc.portfolio_id
        display_names = _load_template_display_names()
        return SCDeployer(
            sc_client=sc_client,
            portfolio_id=portfolio_id,
            template_display_names=display_names,
            access_mode=sc.access_mode,
        )
    return DirectDeployer(region=region or "us-east-1")


def _discover_portfolio_id(sc_client) -> str:
    """Find the ResearchStack portfolio when the admin didn't pin one in config."""
    resp = sc_client.list_portfolios()
    for p in resp.get("PortfolioDetails", []):
        name = p.get("DisplayName", "").lower()
        if "research computing" in name or "researchstack" in name:
            return p["Id"]
    raise DeploymentError(
        "Could not find a ResearchStack portfolio. Set service_catalog.portfolio_id "
        "in the MCP server config, or verify the portfolio is shared with this account."
    )


def _load_template_display_names() -> dict[str, str]:
    """Read portfolio TOML(s) to map template_id (product 'name') -> display_name.

    The portfolio TOML is the source of truth for how templates map to SC
    product names. Path is derived relative to the repo; override via config if
    the institution restructured.
    """
    import tomllib

    from core.config import get_config

    config = get_config()
    portfolios_dir = config.service_catalog.portfolios_dir
    mapping: dict[str, str] = {}
    if not portfolios_dir.exists():
        return mapping
    for toml_file in sorted(portfolios_dir.glob("*.toml")):
        with open(toml_file, "rb") as f:
            data = tomllib.load(f)
        portfolio = data.get("portfolio", {})
        for product in portfolio.get("products", []):
            name = product.get("name")
            display = product.get("display_name")
            template = product.get("template", "")
            if not display:
                continue
            # The product's TOML `name` usually equals the template_id (the
            # template filename stem), but not always — e.g. the PCluster product
            # is named 'parallelcluster-slurm' while the template is
            # 'parallelcluster-hpc.yaml'. Key the mapping by the actual template
            # filename stem so it matches the registry's template_id, and also
            # keep the TOML name as an alias.
            if template:
                template_id = Path(template).stem
                mapping[template_id] = display
            if name:
                mapping[name] = display
    return mapping
