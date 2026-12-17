"""Collection context shared by all collectors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from argus.models import MetricSnapshot, ProcessSpec


@dataclass(frozen=True, slots=True)
class CollectContext:
    """Inputs a collector needs for one cycle, including the previous snapshot."""

    previous: MetricSnapshot | None
    process_specs: tuple[ProcessSpec, ...]
    top_process_count: int
    include_command_line: bool
    clock: Callable[[], float]
