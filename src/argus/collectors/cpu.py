"""CPU utilisation and load averages."""

from __future__ import annotations

import os

import psutil

from argus.collectors.base import CollectContext
from argus.models import CpuSample


class CpuCollector:
    """Collect system-wide CPU percent and load averages.

    psutil's percent is calculated since the previous call. The first real sample
    uses a short blocking interval so startup does not report a misleading zero;
    later cycles stay non-blocking.
    """

    def __init__(self) -> None:
        self._primed = False
        psutil.cpu_percent(interval=None)

    def collect(self, context: CollectContext) -> CpuSample:
        if self._primed:
            percent = psutil.cpu_percent(interval=None)
        else:
            percent = psutil.cpu_percent(interval=0.1)
            self._primed = True
        try:
            load1: float | None
            load5: float | None
            load15: float | None
            load1, load5, load15 = os.getloadavg()
        except OSError:
            load1 = load5 = load15 = None
        return CpuSample(
            percent=percent,
            load1=load1,
            load5=load5,
            load15=load15,
            cores=psutil.cpu_count(logical=True),
        )
