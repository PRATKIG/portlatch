"""Build and inspect MCP servers with nothing but Python."""

from .client import Client, ClientError
from .server import LEGACY, MODERN, Server, ToolError

__version__ = "0.1.0"
__all__ = ["LEGACY", "MODERN", "Client", "ClientError", "Server", "ToolError"]
