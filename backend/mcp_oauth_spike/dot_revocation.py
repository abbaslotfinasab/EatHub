"""Compatibility import for the isolated OAuth spike.

The reusable implementation lives in mcp_oauth_server and imports DOT lazily,
so the production Django process can import its composition modules while OAuth
is disabled without importing the optional provider package.
"""
from mcp_oauth_server.dot_activity import DotAccessTokenActivityChecker

__all__ = ["DotAccessTokenActivityChecker"]
