"""Opt-in stdio MCP server. No filesystem, network browsing or repository capability."""

import argparse
import base64
import json
from dataclasses import asdict

from .registry import ToolRegistry
from .transport import encode

try:
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    MCPServer = None


def create_server(allowed=()):
    if MCPServer is None:
        raise ImportError("Install prism-tools[mcp]")
    app = MCPServer("prism-tools")
    catalog = ToolRegistry()
    permitted = frozenset(allowed)
    for name in permitted:
        tool = catalog.describe(name)
        if (
            not tool.portable
            or name.startswith(("git.", "browser.", "site.", "shell.", "desktop."))
            or name in {"convert.office_pdf", "file.restore"}
        ):
            raise ValueError(f"Unavailable via attachment transport: {name}")
    executable = ToolRegistry(allowed=permitted)

    @app.tool()
    def search_tools(query: str, limit: int = 10) -> str:
        """Search the catalog. The enabled flag indicates tools permitted on this connection."""
        return json.dumps(
            [{**asdict(t), "enabled": t.name in permitted} for t in catalog.search(query, limit=min(limit, 50))],
            ensure_ascii=False,
        )

    @app.tool()
    def describe_tool(name: str) -> str:
        """Return metadata and execution availability for a named tool."""
        return json.dumps({**asdict(catalog.describe(name)), "enabled": name in permitted}, ensure_ascii=False)

    if permitted:

        @app.tool()
        def execute_tool(name: str, arguments: dict, files: dict[str, str]) -> str:
            """Run an enabled tool. Supply inputs as a mapping of logical filenames to base64 strings."""
            if name not in permitted:
                raise ToolError("Tool not enabled")
            if len(files) > 100 or sum(map(len, files.values())) > 8 * 1024**2:
                raise ToolError("Input too large")
            try:
                body = {key: base64.b64decode(value, validate=True) for key, value in files.items()}
                result = executable.execute(name, arguments, read_bytes=body.__getitem__)
            except (ValueError, KeyError, PermissionError, TypeError) as exc:
                raise ToolError("Invalid arguments or input files") from exc
            text = json.dumps(encode(result), ensure_ascii=False, allow_nan=False)
            if len(text.encode()) > 12 * 1024**2:
                raise ToolError("Output too large")
            return text

    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow", action="append", default=[], metavar="TOOL")
    args = parser.parse_args()
    create_server(args.allow).run(transport="stdio")


if __name__ == "__main__":
    main()
