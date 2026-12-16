"""Pola ketahanan: timeout, retry dengan exponential backoff + jitter, dan
circuit breaker (Nygard, 2018). Dipakai untuk setiap panggilan HTTP sinkron
antarlayanan."""
import logging
import random
import threading
import time

import requests

from .observability import INTERNAL_TOKEN_HEADER, TRACE_HEADER, current_trace_id, get_logger, log

# Header yang dipasang layanan sehat ketika membalas 503 karena layanan HULU-nya
# mati. Jawaban seperti itu bukan kegagalan layanan ini, jadi tidak dihitung
# circuit breaker (mencegah kegagalan merambat; temuan uji chaos Tahap 3).
DEPENDENCY_HEADER = "X-Dependency-Unavailable"


class CircuitOpenError(Exception):
    """Dilempar ketika circuit breaker sedang OPEN sehingga panggilan tidak dicoba."""


class UpstreamError(Exception):
    """Layanan tujuan tidak dapat dihubungi atau terus membalas 5xx."""

    def __init__(self, service, message, status=None):
        super().__init__(f"{service}: {message}")
        self.service, self.status = service, status


class CircuitBreaker:
    CLOSED, OPEN, HALF_OPEN = "CLOSED", "OPEN", "HALF_OPEN"

    def __init__(self, name, failure_threshold=3, reset_timeout=10.0, clock=time.monotonic):
        self.name = name
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self._clock = clock
        self._lock = threading.Lock()
        self._state = self.CLOSED
        self._failures = 0
        self._opened_at = 0.0

    @property
    def state(self):
        with self._lock:
            if self._state == self.OPEN and self._clock() - self._opened_at >= self.reset_timeout:
                self._state = self.HALF_OPEN
            return self._state

    def allow(self):
        return self.state != self.OPEN

    def record_success(self):
        with self._lock:
            self._failures = 0
            self._state = self.CLOSED

    def record_failure(self):
        with self._lock:
            self._failures += 1
            if self._state == self.HALF_OPEN or self._failures >= self.failure_threshold:
                self._state = self.OPEN
                self._opened_at = self._clock()


class ServiceClient:
    """Klien HTTP ke satu layanan hulu.

    - timeout per panggilan
    - retry hanya untuk galat jaringan, timeout, dan 5xx (bukan 4xx)
    - exponential backoff dengan jitter
    - circuit breaker per layanan tujuan
    - meneruskan trace ID dan token internal
    """

    def __init__(self, name, base_url, *, timeout=2.0, retries=2, backoff=0.2,
                 breaker=None, internal_token=None, metrics=None, session=None, sleep=time.sleep):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = retries
        self.backoff = backoff
        self.breaker = breaker or CircuitBreaker(name)
        self.internal_token = internal_token
        self.metrics = metrics
        self.session = session or requests.Session()
        self.session.trust_env = False  # panggilan internal tidak lewat proxy
        self._sleep = sleep
        self.logger = get_logger("http-client")

    def _headers(self, extra=None):
        h = {}
        trace = current_trace_id()
        if trace:
            h[TRACE_HEADER] = trace
        if self.internal_token:
            h[INTERNAL_TOKEN_HEADER] = self.internal_token
        if extra:
            h.update(extra)
        return h

    def request(self, method, path, *, json=None, params=None, headers=None, retry=True, data=None):
        if not self.breaker.allow():
            self._metric("circuit_breaker_rejected_total")
            raise CircuitOpenError(f"circuit {self.name} OPEN")
        attempts = 1 + (self.retries if retry else 0)
        last_exc = None
        for attempt in range(1, attempts + 1):
            try:
                resp = self.session.request(method, self.base_url + path, json=json, params=params, data=data,
                                            headers=self._headers(headers), timeout=self.timeout)
                if resp.status_code >= 500 and not resp.headers.get(DEPENDENCY_HEADER):
                    raise UpstreamError(self.name, f"HTTP {resp.status_code}", resp.status_code)
                self.breaker.record_success()
                self._gauge()
                return resp
            except (requests.ConnectionError, requests.Timeout, UpstreamError) as exc:
                last_exc = exc
                self._metric("upstream_call_failures_total")
                log(self.logger, logging.WARNING, "upstream call failed", upstream=self.name,
                    path=path, attempt=attempt, error=str(exc)[:200])
                if attempt < attempts:
                    delay = self.backoff * (2 ** (attempt - 1)) * (1 + random.random() * 0.5)
                    self._sleep(delay)
        self.breaker.record_failure()
        self._gauge()
        if isinstance(last_exc, UpstreamError):
            raise last_exc
        raise UpstreamError(self.name, str(last_exc))

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, **kw):
        return self.request("POST", path, **kw)

    def patch(self, path, **kw):
        return self.request("PATCH", path, **kw)

    def _metric(self, name):
        if self.metrics:
            self.metrics.inc(name, upstream=self.name)

    def _gauge(self):
        if self.metrics:
            state = {"CLOSED": 0, "HALF_OPEN": 1, "OPEN": 2}[self.breaker.state]
            self.metrics.set_gauge("circuit_breaker_state", state, upstream=self.name)
