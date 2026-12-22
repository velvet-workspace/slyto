"""Smoke the installed Slyto wheel, not the source checkout."""
import asyncio
import importlib.metadata
import json
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import universal_slicer


async def smoke(workspace):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-m", "universal_slicer.server", "--workspace", workspace],
    )
    async with stdio_client(params) as streams:
        async with ClientSession(*streams) as session:
            info = await session.initialize()
            assert info.server_info.name == "slyto"
            assert info.server_info.version == universal_slicer.__version__
            assert sorted(t.name for t in (await session.list_tools()).tools) == [
                "print", "read", "slice", "write"
            ]
            result = await session.call_tool(
                "read", {"operation": "catalog", "arguments": {}}
            )
            assert not getattr(result, "is_error", getattr(result, "isError", False)), result
            value = getattr(result, "structured_content", getattr(result, "structuredContent", None)) or json.loads(result.content[0].text)
            assert value["status"] == "ok"
            assert sorted(value["public_tools"]) == ["print", "read", "slice", "write"]
            assert value["operation_count"] > 0


if __name__ == "__main__":
    package = Path(universal_slicer.__file__).resolve()
    dist = importlib.metadata.distribution("slyto")
    assert package == Path(dist.locate_file("universal_slicer/__init__.py")).resolve()
    assert Path(__file__).resolve().parents[1] not in package.parents, package
    assert dist.version == universal_slicer.__version__
    for name in ("orcamcp_tools.json", "source-settings-catalog.json",
                 "official-orca-command-map.json"):
        json.loads((package.parent / "upstream" / name).read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="slyto-wheel-smoke-") as workspace:
        asyncio.run(asyncio.wait_for(smoke(workspace), timeout=45))
    print("Installed wheel MCP smoke passed:", dist.version)
