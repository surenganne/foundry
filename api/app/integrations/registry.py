"""Provider registry. Only registered adapters are offered. Built-in adapters are modules under
app/integrations/providers/ that expose `PROVIDER`; `load_builtin()` imports them all (a broken adapter is logged and
skipped so one vendor cannot take the feature down)."""

from __future__ import annotations

import importlib
import logging
import pkgutil

from app.integrations import providers as _providers_pkg
from app.integrations.base import PROVIDER_KEYS, Provider

log = logging.getLogger("foundry.integrations")
_REGISTRY: dict[str, Provider] = {}


def register(provider: Provider) -> None:
    if provider.key not in PROVIDER_KEYS:
        raise ValueError(f"unknown provider key {provider.key!r}")
    _REGISTRY[provider.key] = provider


def unregister(key: str) -> None:
    _REGISTRY.pop(key, None)


def get(key: str) -> Provider | None:
    return _REGISTRY.get(key)


def list_providers() -> list[Provider]:
    return [_REGISTRY[k] for k in PROVIDER_KEYS if k in _REGISTRY]


def load_builtin() -> None:
    for info in pkgutil.iter_modules(_providers_pkg.__path__):
        try:
            module = importlib.import_module(f"{_providers_pkg.__name__}.{info.name}")
            provider = getattr(module, "PROVIDER", None)
            if provider is not None:
                register(provider)
        except Exception:
            log.error("Provider adapter failed to load", extra={"provider": info.name}, exc_info=False)
