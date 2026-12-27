"""Official MCP SDK transport for the existing Fabrication-owned capability."""
from __future__ import annotations

import argparse
import asyncio
import inspect
import threading
import weakref
import json
import sys
from pathlib import Path
from contextlib import asynccontextmanager

import jsonschema
from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from . import __version__
from .service import Service
from .facade import Facade


def build_server(service, legacy=False, *, isolate_sessions=False, shared_http=False):
    root = service
    service = root if legacy else Facade(root)
    sessions = {}
    session_lock = threading.RLock()

    def discard(key):
        with session_lock:
            sessions.pop(key, None)

    def for_session(session):
        # Both SDK generations retain the initialize params on the connection.
        # SDK 2's session proxy itself is recreated on each request. Use object
        # identity, never the client's self-reported name or a raw HTTP header.
        owner = session.client_params
        if owner is None:
            raise ValueError("Initialize an MCP session before calling tools")
        key = id(owner)
        with session_lock:
            if key not in sessions:
                client = root.new_session()
                sessions[key] = client if legacy else Facade(client)
                weakref.finalize(owner, discard, key)
            return sessions[key]
    definitions = service.tools()
    by_name = {t["name"]: t for t in definitions}

    async def tools_list():
        return [types.Tool(**{k: v for k, v in t.items() if k in {"name", "description", "inputSchema", "outputSchema", "annotations"}}) for t in definitions]

    async def tool_call(name, arguments, session=None):
        try:
            if name not in by_name:
                raise ValueError("Tool is not available; inspect slicer_capabilities for all source tools")
            jsonschema.validate(arguments, by_name[name]["inputSchema"])
            if shared_http:
                # A relay may multiplex several callers onto one initialized
                # connection. There is no trustworthy downstream identity.
                client = root.new_session()
                handler = client if legacy else Facade(client)
            else:
                handler = for_session(session) if isolate_sessions else service
            result = await asyncio.to_thread(handler.call, name, arguments)
            failed = result.get("status") not in {"ok", "verified", "planned", "pending", "dispatched"}
        except Exception as exc:
            result = {"status": "error", "error_type": type(exc).__name__, "error": str(exc)}
            failed = True
        return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
                                    structuredContent=result, isError=failed)

    # MCP SDK 2 uses constructor handlers; SDK 1 uses decorators. The data model
    # and service stay identical; use the installed SDK rather than custom framing.
    if "on_list_tools" in inspect.signature(Server).parameters:
        async def on_list_tools(context, params):
            return types.ListToolsResult(tools=await tools_list())

        async def on_call_tool(context, params):
            return await tool_call(params.name, params.arguments or {}, context.session if isolate_sessions else None)

        server = Server("slyto", version=__version__, on_list_tools=on_list_tools,
                        on_call_tool=on_call_tool, get_tool_input_schema=lambda name: by_name.get(name, {}).get("inputSchema"))
    else:
        server = Server("slyto", version=__version__)
        server.list_tools()(tools_list)
        async def on_legacy_call(name, arguments):
            session = server.request_context.session if isolate_sessions else None
            return await tool_call(name, arguments, session)

        server.call_tool()(on_legacy_call)
    return server


async def serve(service, legacy=False):
    server = build_server(service, legacy)
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())



def serve_http(service, port, legacy=False, *, shared_http=False):
    """Native local MCP Streamable HTTP transport, never binds outside loopback."""
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.applications import Starlette
    from starlette.routing import Route
    import uvicorn
    manager = StreamableHTTPSessionManager(
        app=build_server(service, legacy, isolate_sessions=True, shared_http=shared_http),
        json_response=True,
        security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*", "localhost:*"], allowed_origins=[]))
    class Endpoint:
        async def __call__(self, scope, receive, send):
            await manager.handle_request(scope, receive, send)
    @asynccontextmanager
    async def lifespan(app):
        async with manager.run():
            yield
    app = Starlette(routes=[Route("/mcp", endpoint=Endpoint(), methods=["GET","POST","DELETE"])], lifespan=lifespan)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=str(Path.home() / "Slyto" / "jobs"))
    parser.add_argument("--http", type=int, metavar="PORT", help="Serve native local MCP on 127.0.0.1:PORT/mcp")
    parser.add_argument("--shared-http", action="store_true",
                        help="Isolate each tool call when clients share one HTTP session")
    parser.add_argument("--legacy-tools", action="store_true", help="Expose individual legacy tool names instead of four public tools")
    parser.add_argument("--slicecraft-cli")
    parser.add_argument("--discovery-root", action="append", default=[])
    parser.add_argument("--evidence-root", action="append", default=[], help="Read historical receipts from this local workspace (repeatable)")
    parser.add_argument("--call", help="Use the same registry/service without stdio MCP")
    parser.add_argument("--input-file", help="JSON arguments for --call; '-' reads stdin")
    parser.add_argument("--orca-experimental-datadir")
    parser.add_argument("--orca-experimental-binary")
    parser.add_argument("--orca-experimental-sha256")
    args = parser.parse_args(argv)
    if args.shared_http and args.http is None:
        parser.error("--shared-http requires --http")
    if args.http is not None and not 1024 <= args.http <= 65535:
        parser.error("HTTP port must be 1024–65535")
    if args.http is not None and args.call:
        parser.error("--http and --call are mutually exclusive")
    service = Service(args.workspace, args.slicecraft_cli, args.discovery_root, args.evidence_root)
    experimental = (args.orca_experimental_datadir, args.orca_experimental_binary, args.orca_experimental_sha256)
    if any(experimental):
        if not all(experimental):
            parser.error("Experimental Orca requires data directory, binary and SHA256 pin")
        from .experimental import Experimental
        service.experimental = Experimental(*experimental, service.workspace)
    if args.call:
        service = service if args.legacy_tools else Facade(service)
        payload = json.loads(sys.stdin.read() if args.input_file == "-" else open(args.input_file, encoding="utf-8").read()) if args.input_file else {}
        definition = next((t for t in service.tools() if t["name"] == args.call), None)
        if not definition:
            raise ValueError("Tool is not exposed")
        jsonschema.validate(payload, definition["inputSchema"])
        result = service.call(args.call, payload)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result.get("status") not in {"ok", "verified", "planned", "pending", "dispatched"}:
            raise SystemExit(2)
    elif args.http is not None:
        serve_http(service, args.http, args.legacy_tools, shared_http=args.shared_http)
    else:
        asyncio.run(serve(service, args.legacy_tools))


if __name__ == "__main__":
    main()
