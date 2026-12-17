"""Physical memory and swap collectors."""

from __future__ import annotations

import psutil

from argus.collectors.base import CollectContext
from argus.models import MemorySample, SwapSample


class MemoryCollector:
    def collect(self, context: CollectContext) -> MemorySample:
        memory = psutil.virtual_memory()
        used = memory.total - memory.available
        return MemorySample(
            total_bytes=memory.total,
            available_bytes=memory.available,
            used_bytes=used,
            percent=memory.percent,
        )


class SwapCollector:
    def collect(self, context: CollectContext) -> SwapSample:
        swap = psutil.swap_memory()
        return SwapSample(
            total_bytes=swap.total,
            used_bytes=swap.used,
            percent=swap.percent,
        )
