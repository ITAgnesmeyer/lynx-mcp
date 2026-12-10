"""lynx-mcp - MCP server (stdio) for the LYNX-SHARE `lynx-control/1` API.

See PLAN.md for architecture, tool surface and milestones.
"""

from importlib.metadata import PackageNotFoundError, version

__all__ = ["__version__"]

try:
    __version__ = version("lynx-mcp")
except PackageNotFoundError:  # running straight from the repo, without install
    __version__ = "0.2.0"
