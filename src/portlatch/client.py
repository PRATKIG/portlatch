"""A small MCP client for trying out any stdio server."""

from __future__ import annotations

import contextlib
import json
import queue
import subprocess
import threading

from .server import LEGACY, META, MODERN

ME = {"name": "portlatch", "version": "0.1.0"}


class ClientError(Exception):
    """The server did not answer, or answered with an error."""


class Client:
    def __init__(self, command: list[str], timeout: float = 20.0):
        self.timeout, self.version, self.server, self.noise, self._id = timeout, "", {}, [], 0
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self._lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def __enter__(self) -> Client:
        try:
            self.connect()
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_) -> None:
        with contextlib.suppress(OSError):
            self.process.stdin.close()
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdout.close()

    def _read(self) -> None:
        for line in self.process.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def _send(self, message: dict) -> None:
        try:
            self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            self.process.stdin.flush()
        except OSError:
            raise ClientError("the server has stopped") from None

    def request(self, method: str, params: dict | None = None, timeout: float | None = None) -> dict:
        """Send one request and wait for its result."""
        self._id += 1
        params = dict(params or {})
        if self.version == MODERN:
            params["_meta"] = {META + "protocolVersion": MODERN, META + "clientInfo": ME, META + "clientCapabilities": {}}
        self._send({"id": self._id, "method": method, "params": params})
        while True:
            try:
                line = self._lines.get(timeout=timeout or self.timeout)
            except queue.Empty:
                raise ClientError(f"no answer to {method}") from None
            if line is None:
                raise ClientError("the server has stopped")
            try:
                message = json.loads(line)
            except ValueError:
                self.noise.append(line.strip())
                continue
            if not isinstance(message, dict):
                self.noise.append(line.strip())
            elif "method" in message and "id" in message:  # older servers may ask us something
                self._send({"id": message["id"], "result": {}} if message["method"] == "ping" else
                           {"id": message["id"], "error": {"code": -32601, "message": "Not supported"}})
            elif message.get("id") == self._id:
                if "error" in message:
                    raise ClientError(f"{message['error'].get('message')} ({message['error'].get('code')})")
                return message["result"]

    def connect(self) -> None:
        """Try the current protocol first. Fall back to the old handshake if the server does not know it."""
        self.version = MODERN
        try:
            found = self.request("server/discover", timeout=min(self.timeout, 10))
            self.server = (found.get("_meta") or {}).get(META + "serverInfo", {})
            if MODERN not in found.get("supportedVersions", []):
                raise ClientError(f"the server only supports {found.get('supportedVersions')}")
            return
        except ClientError:
            if self.process.poll() is not None:
                raise
        self.version = ""
        hello = self.request("initialize", {"protocolVersion": LEGACY[0], "capabilities": {}, "clientInfo": ME})
        self.version, self.server = hello["protocolVersion"], hello.get("serverInfo", {})
        self._send({"method": "notifications/initialized"})

    def tools(self) -> list[dict]:
        found, cursor = [], None
        while True:
            page = self.request("tools/list", {"cursor": cursor} if cursor else {})
            found += page["tools"]
            if not (cursor := page.get("nextCursor")):
                return found

    def call(self, name: str, arguments: dict) -> dict:
        return self.request("tools/call", {"name": name, "arguments": arguments})


def review(tools: list[dict], noise: list[str]) -> list[str]:
    """Point out what makes tools hard for a model to use."""
    found = [f"prints to stdout, which breaks the protocol: {noise[0][:60]!r}"] if noise else []
    for tool in tools:
        name, schema = tool.get("name", "?"), tool.get("inputSchema") or {}
        if len(tool.get("description") or "") < 20:
            found.append(f"{name}: the description is missing or very short")
        if schema.get("type") != "object":
            found.append(f"{name}: inputSchema must have type object")
        for key, value in (schema.get("properties") or {}).items():
            if not isinstance(value, dict) or not value.get("description"):
                found.append(f"{name}: say what '{key}' means")
        if "readOnlyHint" not in (tool.get("annotations") or {}):
            found.append(f"{name}: does not say if it changes anything (readOnlyHint)")
    return found
