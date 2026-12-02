"""Observabilitas bersama: log JSON terstruktur, trace ID, /health, /metrics,
format galat seragam, dan pemeriksaan token internal antarlayanan.

Modul ini hanya berisi kode teknis (cross-cutting). Tidak ada logika domain
di sini, supaya pustaka bersama tidak menjadi sumber keterikatan antarlayanan.
"""
import json
import logging
import os
import sys
import threading
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone

from flask import Flask, Response, g, has_request_context, jsonify, request
from werkzeug.exceptions import HTTPException

TRACE_HEADER = "X-Trace-Id"
INTERNAL_TOKEN_HEADER = "X-Internal-Token"
OPEN_PATHS = {"/health", "/metrics"}


def current_trace_id():
    if has_request_context():
        return getattr(g, "trace_id", None)
    return getattr(_thread_ctx, "trace_id", None)


_thread_ctx = threading.local()


def set_thread_trace_id(trace_id):
    """Untuk thread latar (konsumen event) agar log tetap membawa trace ID."""
    _thread_ctx.trace_id = trace_id


class JsonFormatter(logging.Formatter):
    def __init__(self, service):
        super().__init__()
        self.service = service

    def format(self, record):
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self.service,
            "trace_id": current_trace_id(),
            "msg": record.getMessage(),
        }
        extra = getattr(record, "extra_fields", None)
        if extra:
            payload.update(extra)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class _StdoutHandler(logging.StreamHandler):
    """Selalu menulis ke sys.stdout terkini (aman untuk gunicorn dan pytest)."""

    @property
    def stream(self):
        return sys.stdout

    @stream.setter
    def stream(self, _value):
        pass


def get_logger(service):
    logger = logging.getLogger(f"kalola.{service}")
    if not logger.handlers:
        handler = _StdoutHandler()
        handler.setFormatter(JsonFormatter(service))
        logger.addHandler(handler)
        logger.setLevel(os.getenv("LOG_LEVEL", "INFO"))
        logger.propagate = False
    return logger


def log(logger, level, msg, **fields):
    logger.log(level, msg, extra={"extra_fields": fields})


class Metrics:
    """Penghitung sederhana berformat teks Prometheus."""

    def __init__(self, service):
        self.service = service
        self._lock = threading.Lock()
        self.requests = defaultdict(int)
        self.latency_sum = defaultdict(float)
        self.latency_count = defaultdict(int)
        self.counters = defaultdict(int)
        self.gauges = {}

    def observe(self, method, endpoint, status, seconds):
        with self._lock:
            self.requests[(method, endpoint, status)] += 1
            self.latency_sum[(method, endpoint)] += seconds
            self.latency_count[(method, endpoint)] += 1

    def inc(self, name, **labels):
        with self._lock:
            self.counters[(name, tuple(sorted(labels.items())))] += 1

    def set_gauge(self, name, value, **labels):
        with self._lock:
            self.gauges[(name, tuple(sorted(labels.items())))] = value

    def render(self):
        svc = self.service
        lines = ["# TYPE http_requests_total counter"]
        with self._lock:
            for (m, e, s), v in sorted(self.requests.items()):
                lines.append(
                    f'http_requests_total{{service="{svc}",method="{m}",endpoint="{e}",status="{s}"}} {v}')
            lines.append("# TYPE http_request_duration_seconds summary")
            for (m, e), v in sorted(self.latency_sum.items()):
                c = self.latency_count[(m, e)]
                lab = f'service="{svc}",method="{m}",endpoint="{e}"'
                lines.append(f"http_request_duration_seconds_sum{{{lab}}} {v:.6f}")
                lines.append(f"http_request_duration_seconds_count{{{lab}}} {c}")
            for (name, labels), v in sorted(self.counters.items()):
                lab = ",".join([f'service="{svc}"'] + [f'{k}="{val}"' for k, val in labels])
                lines.append(f"{name}{{{lab}}} {v}")
            for (name, labels), v in sorted(self.gauges.items()):
                lab = ",".join([f'service="{svc}"'] + [f'{k}="{val}"' for k, val in labels])
                lines.append(f"{name}{{{lab}}} {v}")
        return "\n".join(lines) + "\n"


def error_response(status, code, message, **details):
    body = {"error": {"code": code, "message": message, "trace_id": current_trace_id()}}
    if details:
        body["error"]["details"] = details
    return jsonify(body), status


class ApiError(Exception):
    def __init__(self, status, code, message, **details):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


def init_service(app: Flask, service: str, version: str = "1.0.0", health_check=None):
    """Pasang trace ID, log akses JSON, metrik, galat seragam, /health, /metrics."""
    logger = get_logger(service)
    metrics = Metrics(service)
    app.extensions["logger"] = logger
    app.extensions["metrics"] = metrics
    app.config.setdefault("SERVICE_NAME", service)
    started = time.time()

    @app.before_request
    def _before():
        g.trace_id = request.headers.get(TRACE_HEADER) or uuid.uuid4().hex
        g.t0 = time.perf_counter()
        expected = app.config.get("INTERNAL_TOKEN")
        if expected and request.path not in OPEN_PATHS:
            if request.headers.get(INTERNAL_TOKEN_HEADER) != expected:
                return error_response(401, "UNAUTHORIZED_INTERNAL",
                                      "Permintaan harus datang dari jaringan internal tepercaya")
        return None

    @app.after_request
    def _after(resp):
        elapsed = time.perf_counter() - getattr(g, "t0", time.perf_counter())
        endpoint = request.url_rule.rule if request.url_rule else "unmatched"
        metrics.observe(request.method, endpoint, resp.status_code, elapsed)
        resp.headers[TRACE_HEADER] = getattr(g, "trace_id", "")
        if request.path not in OPEN_PATHS:
            log(logger, logging.INFO, "request", method=request.method, path=request.path,
                status=resp.status_code, duration_ms=round(elapsed * 1000, 2))
        return resp

    @app.errorhandler(ApiError)
    def _api_error(err):
        return error_response(err.status, err.code, err.message, **err.details)

    @app.errorhandler(HTTPException)
    def _http_error(err):
        return error_response(err.code, err.name.upper().replace(" ", "_"), err.description)

    @app.errorhandler(Exception)
    def _unhandled(err):
        logger.exception("unhandled error")
        return error_response(500, "INTERNAL_ERROR", "Terjadi galat internal")

    @app.get("/health")
    def _health():
        checks = {}
        status = "UP"
        if health_check:
            try:
                checks = health_check() or {}
            except Exception as exc:  # pragma: no cover - defensif
                checks = {"self": f"error: {exc}"}
            if any(v not in ("UP", "ok", True) for v in checks.values()):
                status = "DEGRADED"
        return jsonify({"service": service, "version": version, "status": status,
                        "uptime_s": round(time.time() - started, 1), "checks": checks})

    @app.get("/metrics")
    def _metrics():
        return Response(metrics.render(), mimetype="text/plain; version=0.0.4")

    return logger, metrics
