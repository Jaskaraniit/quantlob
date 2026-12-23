"""Alerts that a person should see: few, and each with its cause, its value, its threshold and what was done about it.

One alert is one episode. It opens when a condition has held for some time and closes when the condition is over. While it is open it
keeps its worst value. An episode that returns soon after it ended is the same one again, counted, not a new line.
"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass

from .quality import MS, SEC

INFO, WARNING, CRITICAL = "INFO", "WARNING", "CRITICAL"


@dataclass(frozen=True)
class Rule:
    severity: str
    title: str
    action: str           # what the system does by itself
    hold_ms: int = 0      # how long the condition has to last
    quiet_s: float = 60   # an episode that comes back sooner is the same episode


STOPS = "Strategies stopped, simulated orders cancelled"
RULES = {
    "disconnect": Rule(CRITICAL, "Connection lost", STOPS + ", reconnecting", 0, 5),
    "stale": Rule(CRITICAL, "Stale market data", STOPS + ", the book is taken again when data return"),
    "resync": Rule(CRITICAL, "Book uncertain", STOPS + ", new snapshot requested", 0, 5),
    "audit": Rule(CRITICAL, "Book differs from the exchange", "Recorded. Nothing is stopped: look at the audit"),
    "latency": Rule(WARNING, "Feed delay spike", "None. Paper orders keep the delay they were started with", 2000),
    "processing": Rule(WARNING, "Processing spike", "None", 0),
    "spread": Rule(WARNING, "Abnormal spread", "None. Strategies quote by their own rules", 2000, 120),
    "volatility": Rule(WARNING, "Abnormal volatility", "None. Strategies widen by their own rules", 3000, 120),
    "inventory": Rule(WARNING, "Inventory near its limit", "New orders on that side get smaller, at the limit none is sent", 0, 300),
    "loss": Rule(WARNING, "Paper loss", "At the limit the strategy is halted and closes its position", 0, 300),
    "halt": Rule(CRITICAL, "Paper strategy halted", "Orders cancelled, position closed. Needs a new start"),
    "queue": Rule(CRITICAL, "Queue anomaly", "None. This should be impossible: please look at the order", 0, 300),
    "model": Rule(WARNING, "Fill model off", "None. The model stays as the study fitted it", 0, 600),
}


@dataclass
class Alert:
    key: str
    rule: str
    severity: str
    title: str
    cause: str
    value: float | None
    threshold: float | None
    unit: str
    action: str
    at: int
    until: int = 0        # 0: still open
    times: int = 1
    number: int = 0


class Alerts:
    def __init__(self) -> None:
        self.log: deque[Alert] = deque(maxlen=300)
        self.open: dict[str, Alert] = {}
        self.since: dict[str, int] = {}  # condition holds since, not yet an alert
        self.n = 0

    def set(self, t: int, rule: str, on: bool, cause: str = "", value: float | None = None, threshold: float | None = None, unit: str = "", about: str = "", severity: str = "") -> Alert | None:
        """Tell the state of one condition. Returns the alert when a new episode opens."""
        key, r = f"{rule}:{about}", RULES[rule]
        a = self.open.get(key)
        if not on:
            self.since.pop(key, None)
            if a:
                a.until = t
                del self.open[key]
            return None
        if a:
            if value is not None and (a.value is None or value > a.value):
                a.value, a.cause = value, cause or a.cause
            if severity == CRITICAL:
                a.severity = severity
            return None
        if t - self.since.setdefault(key, t) < r.hold_ms * MS:
            return None
        last = next((x for x in reversed(self.log) if x.key == key), None)
        if last and t - last.until < r.quiet_s * SEC:
            last.until, last.times = 0, last.times + 1
            last.value = max((v for v in (last.value, value) if v is not None), default=None)
            self.open[key] = last
            return None
        self.n += 1
        a = Alert(key, rule, severity or r.severity, r.title, cause, value, threshold, unit, r.action, t, number=self.n)
        self.open[key] = a
        self.log.append(a)
        return a

    def event(self, t: int, rule: str, cause: str, value: float | None = None, threshold: float | None = None, unit: str = "", about: str = "") -> Alert | None:
        """Something that happened at one moment."""
        a = self.set(t, rule, True, cause, value, threshold, unit, about)
        self.set(t, rule, False, about=about)
        return a

    def as_list(self, n: int = 100) -> list[dict]:
        return [asdict(a) for a in list(self.log)[-n:]][::-1]


__all__ = ["Alerts", "Alert", "RULES", "INFO", "WARNING", "CRITICAL"]
