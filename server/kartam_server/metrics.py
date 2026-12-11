"""Prometheus metrics, served at /metrics: how fast and how well Kartam works, never what
anyone said or saw. Labels are routes, model names and outcomes only (no transcripts, no
screen text, no device ids), so the set of series stays small.

Keep /metrics off the public load balancer: Prometheus scrapes it from inside the network.
"""

from __future__ import annotations

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

REGISTRY = CollectorRegistry()
# Seconds. Commands on the device matcher finish in milliseconds; planner tasks take many.
_BUCKETS = (0.05, 0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 5.0, 8.0, 13.0, 20.0, 30.0, 60.0)

SESSIONS = Gauge("kartam_sessions", "Devices connected now", registry=REGISTRY)
COMMANDS = Counter("kartam_commands_total", "Commands finished, by route and outcome",
                   ["route", "outcome"], registry=REGISTRY)
COMMAND_SECONDS = Histogram("kartam_command_seconds", "Transcript to done, by route",
                            ["route"], buckets=_BUCKETS, registry=REGISTRY)
SPEECH_SECONDS = Histogram("kartam_speech_to_text_seconds",
                           "End of speech to transcript (all recogniser calls)",
                           buckets=_BUCKETS, registry=REGISTRY)
MODEL_SECONDS = Histogram("kartam_model_seconds", "One answered Mancha call, by model",
                          ["model"], buckets=_BUCKETS, registry=REGISTRY)
MODEL_FAILURES = Counter("kartam_model_failures_total",
                         "Mancha calls that failed, by model and reason (timeout, connection, "
                         "or the HTTP status)", ["model", "reason"], registry=REGISTRY)


def render() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST


def failure_reason(error: BaseException) -> str:
    import httpx

    if isinstance(error, httpx.TimeoutException):
        return "timeout"
    if isinstance(error, httpx.HTTPStatusError):
        return str(error.response.status_code)
    if isinstance(error, httpx.TransportError):
        return "connection"
    return type(error).__name__
