"""Network throughput collector."""

from __future__ import annotations

import psutil

from argus.collectors.base import CollectContext
from argus.models import NetworkSample


class NetworkCollector:
    def collect(self, context: CollectContext) -> NetworkSample:
        counters = psutil.net_io_counters()
        if context.previous is None or context.previous.network is None:
            return NetworkSample(
                bytes_sent=counters.bytes_sent,
                bytes_recv=counters.bytes_recv,
            )
        elapsed = context.clock() - context.previous.timestamp.timestamp()
        if elapsed <= 0:
            return NetworkSample(
                bytes_sent=counters.bytes_sent,
                bytes_recv=counters.bytes_recv,
            )
        sent_mbps = (
            (counters.bytes_sent - context.previous.network.bytes_sent) * 8 / elapsed / 1_000_000
        )
        recv_mbps = (
            (counters.bytes_recv - context.previous.network.bytes_recv) * 8 / elapsed / 1_000_000
        )
        return NetworkSample(
            bytes_sent=counters.bytes_sent,
            bytes_recv=counters.bytes_recv,
            sent_mbps=max(0.0, sent_mbps),
            recv_mbps=max(0.0, recv_mbps),
        )
