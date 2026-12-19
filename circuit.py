"""A connection breaker shared by routes using the same scheme, host and port."""
from collections import deque
from dataclasses import dataclass, field
from math import ceil
from threading import Lock
from time import monotonic

from fastapi import HTTPException

from network_trace import origin


LIMIT = 3
WINDOW = 60
PAUSE = 30


class CircuitOpen(HTTPException):
    def __init__(self, seconds):
        super().__init__(503, "외부 기관 연결 잠시 중단. 자료 유무는 미확인 상태입니다. 잠시 후 다시 조회하세요.",
                         headers={"Retry-After": str(max(1, ceil(seconds)))})


@dataclass
class _Destination:
    label: str
    providers: set = field(default_factory=set)
    failures: deque = field(default_factory=lambda: deque(maxlen=LIMIT))
    epoch: int = 0
    state: str = "closed"
    until: float = 0
    blocked: int = 0
    opened: int = 0


@dataclass(frozen=True)
class Permit:
    target: _Destination
    epoch: int
    probe: bool


class Circuits:
    def __init__(self, events, clock=None):
        self.events = events
        self.clock = clock or monotonic
        self._lock = Lock()
        self._targets = {}

    @staticmethod
    def _prune(item, now):
        while item.failures and now - item.failures[0] > WINDOW:
            item.failures.popleft()

    def admit(self, provider, url):
        # URLs are selected by the server. Never use the path, key, query,
        # credentials or user-supplied search terms as circuit labels.
        key = origin(url) or ("invalid", provider)
        with self._lock:
            now = self.clock()
            if key not in self._targets:
                self._targets[key] = _Destination(f"origin-{len(self._targets)+1}")
            item = self._targets[key]
            item.providers.add(provider)
            if item.state == "open" and now >= item.until:
                item.state = "half_open"
                return Permit(item, item.epoch, True)
            if item.state != "closed":
                item.blocked += 1
                raise CircuitOpen(item.until - now if item.state == "open" else 1)
            return Permit(item, item.epoch, False)

    def finish(self, permit, provider, result, request_id):
        # The epoch prevents late requests from closing a newer incident.
        with self._lock:
            item = permit.target
            if item.epoch != permit.epoch:
                return
            now = self.clock()
            self._prune(item, now)
            if permit.probe:
                if result == "ok":
                    item.epoch += 1
                    item.state = "closed"
                    item.failures.clear()
                    self.events.incident("circuit", item.label, False, provider=provider,
                                         request_id=request_id)
                    return
            elif result == "connect":
                item.failures.append(now)
                if len(item.failures) < LIMIT:
                    return
            else:
                # A completed HTTP response breaks a run of connect failures.
                if result in {"ok", "response"}:
                    item.failures.clear()
                return
            item.epoch += 1
            item.state = "open"
            item.until = now + PAUSE
            item.opened += 1
            self.events.incident("circuit", item.label, True, provider=provider,
                                 request_id=request_id, retry_in=PAUSE)
            if permit.probe:
                self.events.record("trial_failed", label=item.label, provider=provider,
                                   request_id=request_id, failure=result)

    def snapshot(self):
        with self._lock:
            rows = []
            now = self.clock()
            for item in self._targets.values():
                self._prune(item, now)
                rows.append(dict(label=item.label, providers=sorted(item.providers),
                                 state=item.state, failures_in_window=len(item.failures),
                                 blocked=item.blocked, opened=item.opened,
                                 retry_in=max(0, ceil(item.until - now)) if item.state == "open" else 0))
            return dict(limit=LIMIT, window_seconds=WINDOW, pause_seconds=PAUSE, destinations=rows)
