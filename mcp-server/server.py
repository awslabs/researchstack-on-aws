"""ResearchStack MCP Server — Entrypoint.

Exposes ResearchStack templates, documentation, pricing, and deployment
capabilities as MCP tools for AI assistants (Kiro, Claude Desktop, etc.).

Run directly:
    python server.py

Or via module (for mcp.json cwd-relative configs):
    python -m server
"""

from mcp.server.mcpserver import MCPServer

from tools.guidance import register_guidance_tools
from tools.pricing import register_pricing_tools
from tools.deployment import register_deployment_tools

# Create the MCP server instance
mcp = MCPServer(
    "ResearchStack",
    instructions="Template guidance, cost estimation, and deployment for research computing on AWS",
)

# Register tool groups
register_guidance_tools(mcp)
register_pricing_tools(mcp)
register_deployment_tools(mcp)


def main() -> None:
    """Console-script entry point (see pyproject.toml [project.scripts]).

    Lets the server be launched as `researchstack-mcp-server` — the form used
    by `uvx` and by mcp.json configs, matching how other AWS MCP servers ship.
    """
    mcp.run()


if __name__ == "__main__":
    main()
