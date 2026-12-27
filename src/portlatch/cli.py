from __future__ import annotations

import argparse
import json
import sys

from . import MODERN, Client, ClientError, __version__
from .client import review


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    argv, command = (argv[:argv.index("--")], argv[argv.index("--") + 1:]) if "--" in argv else (argv, [])
    parser = argparse.ArgumentParser(prog="portlatch", description="Inspect and call any MCP server that runs on stdio.",
                                     epilog="Put the command that starts the server after --")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--timeout", type=float, default=20.0)
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")
    inspect = commands.add_parser("inspect", help="list the tools of a server and what could be better")
    inspect.add_argument("--strict", action="store_true", help="exit with 1 if there is anything to improve")
    call = commands.add_parser("call", help="call one tool")
    call.add_argument("tool")
    call.add_argument("arguments", nargs="?", default="{}", help="arguments as JSON")
    args = parser.parse_args(argv)
    if not command:
        parser.error("add -- and the command that starts the server")
    try:
        arguments = json.loads(args.arguments) if args.command == "call" else {}
        with Client(command, args.timeout) as client:
            if args.command == "call":
                result = client.call(args.tool, arguments)
                for part in result.get("content", []):
                    print(part.get("text") or json.dumps(part))
                return int(bool(result.get("isError")))
            tools = client.tools()
            style = "stateless" if client.version == MODERN else "with handshake"
            print(f"{client.server.get('name', 'unknown')} {client.server.get('version', '')}, "
                  f"protocol {client.version} ({style})\n")
            for tool in tools:
                schema = tool.get("inputSchema") or {}
                needed = schema.get("required", [])
                names = ", ".join(k if k in needed else f"[{k}]" for k in schema.get("properties", {}))
                print(f"  {tool['name']}({names})\n      {tool.get('description', '')}")
            print(f"\n{len(tools)} tools, about {len(json.dumps(tools)) // 4:,} tokens in every prompt")
            found = review(tools, client.noise)
            if found:
                print("\nCould be better\n" + "\n".join(f"  - {text}" for text in found))
            return int(args.strict and bool(found))
    except (ClientError, OSError, ValueError) as error:
        print(f"portlatch: {error}", file=sys.stderr)
        return 2
