"""Workbench adapters. Third-party binaries stay outside this repo."""

from .registry import doctor, get_tool, list_tools

__all__ = ["doctor", "get_tool", "list_tools"]
