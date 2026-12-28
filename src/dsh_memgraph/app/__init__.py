"""L5A: Application wiring, EventBus, DI container, and plugin facade."""

from dsh_memgraph.app.config import MemGraphConfig
from dsh_memgraph.app.container import AppContainer, build_container
from dsh_memgraph.app.event_bus import EventBus
from dsh_memgraph.app.plugin import DshMemGraphPlugin

__all__ = ["AppContainer", "DshMemGraphPlugin", "EventBus", "MemGraphConfig", "build_container"]
