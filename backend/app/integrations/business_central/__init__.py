import threading
from functools import lru_cache

from ...core.config import get_settings
from .base import BusinessCentral
from .sandbox import SandboxBusinessCentral
from .simulated import SimulatedBusinessCentral


class _Limited:
    """Caps calls in progress. Business Central online allows 5 at once per user."""

    def __init__(self, inner: BusinessCentral, slots: int):
        self._inner, self._slots = inner, threading.BoundedSemaphore(slots)

    def __getattr__(self, name: str):
        method = getattr(self._inner, name)

        def call(*args, **kwargs):
            with self._slots:
                return method(*args, **kwargs)

        return call


@lru_cache
def business_central() -> BusinessCentral:
    settings = get_settings()
    # There is no setting for production. The Sandbox adapter also checks the environment's type.
    inner: BusinessCentral = (
        SandboxBusinessCentral() if settings.business_central_mode == "sandbox" else SimulatedBusinessCentral()
    )
    return _Limited(inner, settings.business_central_concurrency)  # type: ignore[return-value]
