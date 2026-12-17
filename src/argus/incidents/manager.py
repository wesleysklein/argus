"""Incident notifications and persistence coordination."""

from __future__ import annotations

import logging
from datetime import timedelta

from argus.config import Rule
from argus.models import EvaluationResult, Incident, MetricSnapshot, Severity
from argus.storage import Repository


class IncidentManager:
    """Persists incidents/events and applies notification cooldown rules.

    Notifications are local (structured logs) by design. ARGUS does not send
    telemetry or alerts to third-party endpoints unless a future version adds an
    explicitly enabled channel; this keeps the default read-only and private.
    """

    def __init__(
        self,
        repository: Repository,
        rules: tuple[Rule, ...] | list[Rule],
        logger: logging.Logger | None = None,
    ) -> None:
        self.repository = repository
        self.rules = {rule.name: rule for rule in rules}
        self.logger = logger or logging.getLogger("argus.incidents")

    def record_cycle(
        self,
        snapshot: MetricSnapshot,
        evaluation: EvaluationResult,
    ) -> None:
        self.repository.record_cycle(snapshot, evaluation.incidents, evaluation.events)

        notified: set[str] = set()
        for incident in evaluation.incidents:
            event = next(
                (item for item in reversed(evaluation.events) if item.incident_id == incident.id),
                None,
            )
            if event is not None:
                self._notify(incident, snapshot, event.reason)
                notified.add(incident.id)

        self._send_reminders(snapshot, exclude=notified)

    def _notify(self, incident: Incident, snapshot: MetricSnapshot, reason: str) -> None:
        level = logging.CRITICAL if incident.severity is Severity.CRITICAL else logging.WARNING
        self.logger.log(
            level,
            "ARGUS %s [%s] %s: %s - %s",
            incident.state.value,
            incident.severity.value,
            incident.id,
            incident.rule_name,
            reason,
        )
        self.repository.mark_notified(incident.id, snapshot.timestamp)

    def _send_reminders(
        self,
        snapshot: MetricSnapshot,
        exclude: set[str],
    ) -> None:
        for incident in self.repository.active_incidents():
            if incident.id in exclude:
                continue
            rule = self.rules.get(incident.rule_id)
            if rule is None:
                continue
            if incident.last_notified_at is None:
                elapsed = None
            else:
                elapsed = snapshot.timestamp - incident.last_notified_at
            if elapsed is not None and elapsed < timedelta(seconds=rule.cooldown_seconds):
                continue
            self.logger.warning(
                "ARGUS still active [%s] %s: %s (%s since last notification)",
                incident.severity.value,
                incident.id,
                incident.rule_name,
                f"{int(elapsed.total_seconds())}s" if elapsed is not None else "never",
            )
            self.repository.mark_notified(incident.id, snapshot.timestamp)
