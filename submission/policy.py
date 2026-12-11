"""Gateway reliability policy — THIS is the file you edit (Parts B and C).

The frozen gateway (vlab/gateway.py) imports this module and calls the hooks
below on every request. The starter version runs, but it is naive on purpose:
no retry, no circuit breaker, no per-tenant limit, no load shedding. Measure
it first (`make baseline`, `make chaos`), then improve one hook at a time and
measure again. Keep every change you can justify with a number.

Rules: standard library only; do not import from vlab/; keep hook signatures.
"""
from __future__ import annotations

import random
import threading
import time

# --------------------------------------------------------------------------
# Tunables. The lab reads these; justify each value in REPORT.md.
# --------------------------------------------------------------------------
CONFIG = {
    "primary_model": "main-large",
    "fallback_model": "fallback-small",
    "max_attempts": 3,
    "request_timeout_s": 10.0,
    "max_inflight": 10,              # 6 slot decode của main-large + 4 slot đệm ngắn/fallback
    "tenant_rate_per_s": 10.0,       # đủ cao cho shop bình thường, chặn spam 30 req/s của noisy
    "tenant_burst": 15,              # cho phép burst ngắn nhưng không gánh nổi spam kéo dài
    "breaker_failure_threshold": 3,
    "breaker_reset_s": 2.0,
}


# --------------------------------------------------------------------------
# B1 · Retry with backoff
# --------------------------------------------------------------------------
def backoff_delay(attempt: int, retry_after_s: float | None, rng: random.Random) -> float:
    """Seconds to wait before retry number `attempt` (1 = first retry).

    Exponential backoff with full jitter, honours `retry_after_s`, and caps the
    delay below the 0.8s TTFT SLO.
    """
    base = 0.05  # 50 ms cho lần thử lại đầu tiên
    cap = 0.4    # tối đa 400 ms để chừa ngân sách cho request thực tế trong ngưỡng 0.8s

    if retry_after_s is not None:
        return min(cap, max(0.0, float(retry_after_s)))

    upper = min(cap, base * (2 ** (attempt - 1)))
    return rng.uniform(0.0, upper)


def is_retryable(status: int) -> bool:
    """Retry on rate-limit (429) and transient 5xx server errors."""
    return status in {429, 500, 502, 503, 504}

# --------------------------------------------------------------------------
# B2 · Circuit breaker (one instance per model)
# --------------------------------------------------------------------------
class CircuitBreaker:
    """TODO: closed -> open after N consecutive failures -> half-open after
    `reset_s` (let one probe through) -> closed on success / open on failure.
    The starter never opens, so every request keeps hammering a dead model."""

    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = failure_threshold
        self.reset_s = reset_s
        self.state = "closed"
        self.failures = 0
        self.opened_at = 0.0
        self.probe_in_flight = False
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            if self.state == "closed":
                return True

            if self.state == "open":
                if now() - self.opened_at >= self.reset_s:
                    self.state = "half-open"
                    self.probe_in_flight = True
                    return True
                return False

            if self.state == "half-open":
                if not self.probe_in_flight:
                    self.probe_in_flight = True
                    return True
                return False

            return False

    def record(self, success: bool) -> None:
        with self.lock:
            if success:
                self.state = "closed"
                self.failures = 0
                self.probe_in_flight = False
            else:
                if self.state == "half-open":
                    self.state = "open"
                    self.opened_at = now()
                    self.probe_in_flight = False
                else:
                    self.failures += 1
                    if self.failures >= self.failure_threshold:
                        self.state = "open"
                        self.opened_at = now()


# --------------------------------------------------------------------------
# C1 · Per-tenant token bucket
# --------------------------------------------------------------------------
class TokenBucket:
    """Requests-per-second limit for one tenant. The starter allows everything.
    TODO: refill `rate_per_s` tokens per second up to `burst`; take one per
    request; must be thread-safe (the gateway is multi-threaded)."""

    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = float(rate_per_s)
        self.burst = float(burst)
        self.tokens = float(burst)
        self.last_refill = now()
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            current = now()
            elapsed = max(0.0, current - self.last_refill)
            self.last_refill = current

            self.tokens = min(self.burst, self.tokens + elapsed * self.rate_per_s)
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return True
            return False

# --------------------------------------------------------------------------
# C2 · Admission control / load shedding
# --------------------------------------------------------------------------
def should_shed(inflight: int, recent_p95_ttft_ms: float | None) -> bool:
    """Called before a request is admitted. Return True to answer 503 now
    (fast failure) instead of queueing a request that will miss the SLO anyway.
    `inflight` = requests currently inside the gateway; `recent_p95_ttft_ms` =
    p95 TTFT of the last ~50 completed requests (None until enough data)."""
    if inflight >= CONFIG["max_inflight"]:
        return True

    # Khi p95 tiệm cận ngưỡng SLO 800 ms, hạ trần nhận tải xuống một nửa
    # nhưng luôn chừa tối thiểu 3 slot để request mới chạy xong và làm mới số đo.
    if (
        recent_p95_ttft_ms is not None
        and recent_p95_ttft_ms >= 700.0
        and inflight >= max(3, CONFIG["max_inflight"] // 2)
    ):
        return True

    return False


def now() -> float:
    return time.monotonic()
