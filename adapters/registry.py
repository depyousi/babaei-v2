"""Named panel registry; each store/product can select its own adapter."""
from __future__ import annotations
from typing import Mapping
from .base import PanelAdapter, PanelConfig, PanelError, Transport
from .nexora import NexoraAdapter
from .sanaei import SanaeiAdapter


class PanelRegistry:
    def __init__(self, adapters: Mapping[str, PanelAdapter], default: str | None = None):
        self._adapters = dict(adapters)
        self.default = default
        if default is not None and default not in self._adapters:
            raise ValueError("Default panel is not registered")

    def get(self, name: str | None = None) -> PanelAdapter:
        key = name or self.default
        if not key or key not in self._adapters:
            raise PanelError("No panel is configured for this operation")
        return self._adapters[key]

    async def close(self) -> None:
        for adapter in self._adapters.values():
            await adapter.close()


def create_adapter(config: PanelConfig, transport: Transport) -> PanelAdapter:
    kind = config.name.lower()
    if kind == "sanaei":
        return SanaeiAdapter(config, transport)
    if kind == "nexora":
        return NexoraAdapter(config, transport)
    raise ValueError(f"Unsupported panel type: {config.name}")
