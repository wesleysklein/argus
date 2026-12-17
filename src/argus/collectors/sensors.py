"""Temperature and fan sensors.

Operating systems expose this very differently. psutil provides readings on
Linux and may return nothing on macOS; either way, unavailable sensors are a
normal condition and must not fail the collection cycle or require privileges.
"""

from __future__ import annotations

import psutil

from argus.collectors.base import CollectContext
from argus.models import SensorsSample


def _flatten(raw: object) -> dict[str, float]:
    readings: dict[str, float] = {}
    if not isinstance(raw, dict):
        return readings
    for sensor, values in raw.items():
        if isinstance(values, dict):
            for label, value in values.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    readings[f"{sensor}/{label}"] = float(value)
        elif isinstance(values, (int, float)) and not isinstance(values, bool):
            readings[str(sensor)] = float(values)
    return readings


class SensorsCollector:
    def collect(self, context: CollectContext) -> SensorsSample:
        try:
            raw = psutil.sensors_thermal_fans()
        except AttributeError:
            return SensorsSample(
                {}, False, "not supported on this platform (psutil sensor API unavailable)"
            )
        except (NotImplementedError, OSError) as exc:
            return SensorsSample({}, False, f"unavailable: {type(exc).__name__}")
        readings = _flatten(raw)
        if not readings:
            return SensorsSample({}, False, "no thermal or fan sensors reported")
        return SensorsSample(readings, True)
