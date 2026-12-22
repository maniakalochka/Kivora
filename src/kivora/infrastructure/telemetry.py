import json
import logging
from typing import Any

from fastapi import Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

backlog = Gauge("kivora_outbox_backlog", "Unconfirmed events, including deferred retries")
published = Counter("kivora_published", "Confirmed publishes")
processed = Counter("kivora_processed", "Handled deliveries", ["outcome"])
duration = Histogram(
    "kivora_processing_seconds", "Handler duration", buckets=(0.1, 1, 5, 30, 60, 180, 600)
)
retries = Counter("kivora_retries", "Scheduled retries")
errors = Counter("kivora_errors", "Failed operations", ["operation"])


def log(action: str, **fields: Any) -> None:
    logging.getLogger("kivora").warning(json.dumps({"action": action, **fields}, default=str))


def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
