"""PaliMind Agent OS — the v2 agent domain.

This package is a greenfield replacement for the agent runtime in
``palimind.agents``.  It owns the domain model, the durable work graph, the
turn engine, triggers and the ``/api/v2`` surface.  The old package stays in
place as a compatibility shim and as the home of the typed tool registry,
skills, MCP and provider adapters that Agent OS reuses.

Nothing in this package imports heavy optional dependencies at module import
time; a missing provider or tool is reported, never raised at import.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "2.0.0-phase1"
