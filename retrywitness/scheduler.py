"""Deterministic discrete-event scheduler for RetryWitness."""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Any

from retrywitness.domain import OperationIdentity

MAX_SCHEDULED_EVENTS = 1000
MAX_PROCESSED_EVENTS = 2000
MAX_TICKS = 1000

EVENT_PRIORITIES: dict[str, int] = {
    "WORKER_RESTART": 0,
    "RECEIVER_RESTART": 0,
    "WORKER_CRASH": 1,
    "RECEIVER_CRASH": 1,
    "APPROVAL_REVOKE": 1,
    "DISPATCH_REQUEST": 2,
    "DELIVER_REQUEST": 3,
    "S3_PERSIST_DEDUP": 4,
    "DELIVER_ACK": 5,
    "S2_PERSIST_RECEIPT": 6,
    "ATTEMPT_TIMEOUT": 7,
}


class SchedulerError(ValueError):
    """Raised when an invalid or out-of-bounds event is scheduled."""


@dataclass(order=True)
class ScheduledEvent:
    tick: int
    priority: int
    seq: int
    event_type: str = field(compare=False)
    target: str = field(compare=False)
    identity: OperationIdentity = field(compare=False)
    attempt_id: str | None = field(default=None, compare=False)
    target_generation: int | None = field(default=None, compare=False)
    payload: dict[str, Any] = field(default_factory=dict, compare=False)


class EventScheduler:
    """Bounded deterministic priority queue ordered by (tick, priority, seq)."""

    def __init__(
        self,
        *,
        max_scheduled: int = MAX_SCHEDULED_EVENTS,
        max_processed: int = MAX_PROCESSED_EVENTS,
        max_ticks: int = MAX_TICKS,
    ) -> None:
        self._heap: list[ScheduledEvent] = []
        self._seq = 0
        self.current_tick = 0
        self.processed_count = 0
        self.max_scheduled = max_scheduled
        self.max_processed = max_processed
        self.max_ticks = max_ticks
        self.limit_reached: str | None = None

    def schedule(
        self,
        tick: int,
        event_type: str,
        target: str,
        identity: OperationIdentity,
        *,
        attempt_id: str | None = None,
        target_generation: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> ScheduledEvent:
        if isinstance(tick, bool) or not isinstance(tick, int):
            raise SchedulerError(f"tick must be an integer, got {type(tick).__name__}: {tick!r}")
        if tick < 0:
            raise SchedulerError(f"tick must be non-negative, got {tick}")
        if tick < self.current_tick:
            raise SchedulerError(
                f"Cannot schedule {event_type} into the past (tick={tick} < current={self.current_tick})"
            )
        if not isinstance(target, str) or not target:
            raise SchedulerError(f"target must be a non-empty string, got {target!r}")
        if target_generation is not None:
            if isinstance(target_generation, bool) or not isinstance(target_generation, int) or target_generation < 1:
                raise SchedulerError(f"target_generation must be a positive integer, got {target_generation!r}")
        if tick > self.max_ticks:
            self.limit_reached = f"max_ticks ({self.max_ticks}) exceeded"
            raise SchedulerError(self.limit_reached)
        if event_type not in EVENT_PRIORITIES:
            raise SchedulerError(f"Unknown event_type: {event_type!r}")
        if len(self._heap) >= self.max_scheduled:
            self.limit_reached = f"max_scheduled_events ({self.max_scheduled}) exceeded"
            raise SchedulerError(self.limit_reached)

        self._seq += 1
        ev = ScheduledEvent(
            tick=tick,
            priority=EVENT_PRIORITIES[event_type],
            seq=self._seq,
            event_type=event_type,
            target=target,
            identity=identity,
            attempt_id=attempt_id,
            target_generation=target_generation,
            payload=payload or {},
        )
        heapq.heappush(self._heap, ev)
        return ev

    def pop_next(self) -> ScheduledEvent | None:
        if not self._heap:
            return None
        if self.processed_count >= self.max_processed:
            self.limit_reached = f"max_processed_events ({self.max_processed}) exceeded"
            return None
        ev = heapq.heappop(self._heap)
        self.current_tick = ev.tick
        self.processed_count += 1
        return ev
