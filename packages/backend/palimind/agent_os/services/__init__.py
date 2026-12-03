"""Agent OS use-cases and read models.

Submodules are imported lazily.  The turn engine depends on the review service
and the chat service depends on the engine; eager imports here would create a
package-level import cycle.
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType

_SUBMODULES = {
    "agents",
    "chat",
    "control_room",
    "desk",
    "groups",
    "memory",
    "policy",
    "read_models",
    "reviews",
    "run_manager",
    "teach",
    "triggers",
    "usage",
    "work",
}


def __getattr__(name: str) -> ModuleType:
    if name in _SUBMODULES:
        module = import_module(f"{__name__}.{name}")
        globals()[name] = module
        return module
    raise AttributeError(name)


__all__ = sorted(_SUBMODULES)
