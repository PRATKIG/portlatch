"""An MCP server over stdio. Speaks the stateless 2026-07-28 protocol and the older versions with a handshake."""

from __future__ import annotations

import contextlib
import inspect
import json
import sys
import threading
import types
import typing
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
META = "io.modelcontextprotocol/"
TYPES = {str: "string", int: "integer", float: "number", bool: "boolean", dict: "object", list: "array"}
FITS = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}


class ToolError(Exception):
    """Raise this in a tool to tell the model what it should do differently."""


class RpcError(Exception):
    def __init__(self, code: int, message: str, data=None):
        self.error = {"code": code, "message": message} | ({"data": data} if data is not None else {})


def schema_for(hint) -> dict:
    origin, args = typing.get_origin(hint), typing.get_args(hint)
    if origin is typing.Literal:
        return {"type": TYPES[type(args[0])], "enum": list(args)}
    if origin in (typing.Union, types.UnionType) and len(real := [a for a in args if a is not type(None)]) == 1:
        return schema_for(real[0])
    if origin is list:
        return {"type": "array", "items": schema_for(args[0])}
    kind = TYPES.get(origin or hint)
    if not kind:
        raise TypeError(f"cannot describe the type {hint!r}")
    return {"type": kind}


def problems(value, schema: dict, label: str) -> list[str]:
    kind = schema["type"]
    if not isinstance(value, FITS[kind]) or (isinstance(value, bool) and kind != "boolean"):
        return [f"{label} must be of type {kind}"]
    if value not in schema.get("enum", [value]):
        return [f"{label} must be one of {schema['enum']}"]
    if kind == "array" and "items" in schema:
        return [p for i, item in enumerate(value) for p in problems(item, schema["items"], f"{label}[{i}]")]
    return []


class Server:
    def __init__(self, name: str, version: str = "0.1.0", instructions: str = ""):
        self.info, self.instructions = {"name": name, "version": version}, instructions
        self.tools: dict[str, tuple[dict, Callable]] = {}
        self._legacy = ""  # the version agreed on in an old-style handshake
        self._cancelled: set = set()
        self._lock = threading.Lock()

    def tool(self, function: Callable | None = None, *, read_only: bool = False, destructive: bool = True):
        """Offer a function as a tool. The type hints and the docstring become its description."""
        def add(fn: Callable) -> Callable:
            hints, doc = typing.get_type_hints(fn), (inspect.getdoc(fn) or "").strip()
            notes = dict(line.strip().split(": ", 1) for line in doc.splitlines()[1:] if ": " in line)
            properties, required = {}, []
            for name, parameter in inspect.signature(fn).parameters.items():
                if name not in hints:
                    raise TypeError(f"{fn.__name__}: give '{name}' a type hint")
                properties[name] = schema_for(hints[name]) | ({"description": notes[name]} if name in notes else {})
                if parameter.default is inspect.Parameter.empty:
                    required.append(name)
            spec = {"name": fn.__name__, "description": doc.splitlines()[0] if doc else "",
                    "inputSchema": {"type": "object", "properties": properties, "required": required,
                                    "additionalProperties": False},
                    "annotations": {"readOnlyHint": read_only, "destructiveHint": destructive and not read_only}}
            self.tools[fn.__name__] = (spec, fn)
            return fn
        return add(function) if function else add

    def handle(self, message) -> dict | None:
        """Answer one JSON-RPC message. Notifications get no answer."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
        params = message.get("params") or {}
        if "id" not in message:
            if message["method"] == "notifications/cancelled" and isinstance(params, dict):
                self._cancelled.add(params.get("requestId"))
            return None
        answer = {"jsonrpc": "2.0", "id": message["id"]}
        try:
            if not isinstance(params, dict):
                raise RpcError(-32602, "params must be an object")
            return answer | {"result": self._answer(message["method"], params)}
        except RpcError as error:
            return answer | {"error": error.error}

    def _answer(self, method: str, params: dict) -> dict:
        meta = params.get("_meta")
        meta = meta if isinstance(meta, dict) else {}
        version = meta.get(META + "protocolVersion")
        if version is None:
            return self._answer_legacy(method, params)
        if version != MODERN:
            raise RpcError(-32022, "Unsupported protocol version", {"supported": [MODERN], "requested": version})
        if not isinstance(meta.get(META + "clientCapabilities"), dict):
            raise RpcError(-32602, f"_meta needs {META}clientCapabilities")
        cache = {"ttlMs": 300_000, "cacheScope": "public"}
        if method == "server/discover":
            result = {"supportedVersions": [MODERN], "capabilities": {"tools": {}}, **cache}
            result |= {"instructions": self.instructions} if self.instructions else {}
        elif method == "tools/list":
            result = {"tools": self._list(), **cache}
        elif method == "tools/call":
            result = self._call(params)
        else:
            raise RpcError(-32601, f"Method not found: {method}")
        return {"resultType": "complete", **result, "_meta": {META + "serverInfo": self.info}}

    def _answer_legacy(self, method: str, params: dict) -> dict:
        if method == "initialize":
            wanted = params.get("protocolVersion")
            self._legacy = wanted if wanted in LEGACY else LEGACY[0]
            result = {"protocolVersion": self._legacy, "capabilities": {"tools": {}}, "serverInfo": self.info}
            return result | ({"instructions": self.instructions} if self.instructions else {})
        if method == "ping":
            return {}
        if not self._legacy:
            raise RpcError(-32602, f"_meta needs {META}protocolVersion, or send initialize first")
        if method == "tools/list":
            return {"tools": self._list()}
        if method == "tools/call":
            return self._call(params)
        raise RpcError(-32601, f"Method not found: {method}")

    def _list(self) -> list[dict]:
        return [spec for _, (spec, _) in sorted(self.tools.items())]

    def _call(self, params: dict) -> dict:
        name, arguments = params.get("name"), params.get("arguments") or {}
        if name not in self.tools:
            raise RpcError(-32602, f"Unknown tool: {name}")
        if not isinstance(arguments, dict):
            raise RpcError(-32602, "arguments must be an object")
        spec, function = self.tools[name]
        schema = spec["inputSchema"]
        found = [f"{key} is required" for key in schema["required"] if key not in arguments]
        for key, value in arguments.items():
            known = schema["properties"].get(key)
            found += problems(value, known, key) if known else [f"{key} is not a known argument"]
        if found:  # sent as a tool result, so the model reads it and can correct itself
            return {"content": [{"type": "text", "text": "Invalid arguments: " + "; ".join(found)}], "isError": True}
        try:
            value = function(**arguments)
        except ToolError as error:
            return {"content": [{"type": "text", "text": str(error)}], "isError": True}
        except Exception as error:  # details go to the server's own log, not to the model
            print(f"{name} failed: {type(error).__name__}: {error}", file=sys.stderr)
            return {"content": [{"type": "text", "text": f"{name} failed with an internal error"}], "isError": True}
        text = value if isinstance(value, str) else json.dumps(value, default=str)
        result = {"content": [{"type": "text", "text": text}], "isError": False}
        return result | ({"structuredContent": json.loads(text)} if isinstance(value, dict) else {})

    def run(self, source=None, sink=None) -> None:
        """Serve until the input closes. Anything a tool prints goes to stderr, so it cannot break the protocol."""
        source, sink = source or sys.stdin, sink or sys.stdout

        def reply(message) -> None:
            answer = self.handle(message)
            if answer and answer["id"] not in self._cancelled:
                with self._lock:
                    sink.write(json.dumps(answer) + "\n")
                    sink.flush()

        with contextlib.redirect_stdout(sys.stderr), ThreadPoolExecutor(8) as pool:
            for line in filter(str.strip, source):
                try:
                    message = json.loads(line)
                except ValueError:
                    with self._lock:
                        sink.write('{"jsonrpc": "2.0", "id": null, "error": {"code": -32700, "message": "Parse error"}}\n')
                        sink.flush()
                    continue
                slow = isinstance(message, dict) and message.get("method") == "tools/call"
                pool.submit(reply, message) if slow else reply(message)
