"""RabbitMQ helpers: one topic exchange (blog.events), routing key = event type.

Every event uses the envelope
  {"event_id", "type", "version", "occurred_at", "data"}.
Set EVENTS_ENABLED=false to run a service without a broker (publishing is
skipped and no consumer starts), which is handy for local testing.
"""
import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Callable, Iterable

import pika

log = logging.getLogger("events")

EXCHANGE = "blog.events"
RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://blog:change-me@rabbitmq:5672/%2F")
ENABLED = os.getenv("EVENTS_ENABLED", "true").lower() != "false"

_lock = threading.Lock()
_conn = None
_channel = None


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _reset() -> None:
    global _conn, _channel
    try:
        if _conn is not None and _conn.is_open:
            _conn.close()
    except Exception:  # noqa: BLE001
        pass
    _conn = None
    _channel = None


def _get_channel():
    global _conn, _channel
    if _conn is None or _conn.is_closed or _channel is None or _channel.is_closed:
        _conn = pika.BlockingConnection(pika.URLParameters(RABBITMQ_URL))
        _channel = _conn.channel()
        _channel.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
    return _channel


def publish(event_type: str, data: dict) -> str:
    """Publish an event. Raises if the broker cannot be reached."""
    event_id = str(uuid.uuid4())
    if not ENABLED:
        log.info("events disabled, skipping %s", event_type)
        return event_id
    envelope = {
        "event_id": event_id,
        "type": event_type,
        "version": 1,
        "occurred_at": iso(datetime.now(timezone.utc)),
        "data": data,
    }
    body = json.dumps(envelope)
    for attempt in (1, 2):
        with _lock:
            try:
                _get_channel().basic_publish(
                    exchange=EXCHANGE,
                    routing_key=event_type,
                    body=body,
                    properties=pika.BasicProperties(delivery_mode=2, content_type="application/json"),
                )
                log.info("published %s %s", event_type, event_id)
                return event_id
            except Exception:  # noqa: BLE001
                _reset()
                if attempt == 2:
                    raise
    return event_id


def publish_safe(event_type: str, data: dict) -> bool:
    """Publish, but log instead of raising (the caller's DB change already committed)."""
    try:
        publish(event_type, data)
        return True
    except Exception:  # noqa: BLE001
        log.exception("failed to publish %s", event_type)
        return False


def start_consumer(queue: str, routing_keys: Iterable[str], handler: Callable[[dict], None]) -> None:
    """Consume events on a durable queue in a background thread, reconnecting forever."""
    if not ENABLED:
        log.info("events disabled, not starting consumer %s", queue)
        return
    thread = threading.Thread(
        target=_consume_forever, args=(queue, list(routing_keys), handler), daemon=True, name=queue
    )
    thread.start()


def _consume_forever(queue: str, keys: list, handler: Callable[[dict], None]) -> None:
    while True:
        try:
            conn = pika.BlockingConnection(pika.URLParameters(RABBITMQ_URL))
            ch = conn.channel()
            ch.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
            ch.queue_declare(queue, durable=True)
            for key in keys:
                ch.queue_bind(queue, EXCHANGE, routing_key=key)
            ch.basic_qos(prefetch_count=10)

            def on_message(channel, method, properties, body):
                try:
                    handler(json.loads(body))
                    channel.basic_ack(method.delivery_tag)
                except Exception:  # noqa: BLE001
                    log.exception("handler failed for %s", method.routing_key)
                    # retry once, then drop so a bad message cannot loop forever
                    channel.basic_nack(method.delivery_tag, requeue=not method.redelivered)

            ch.basic_consume(queue, on_message)
            log.info("consuming %s (%s)", queue, ", ".join(keys))
            ch.start_consuming()
        except Exception:  # noqa: BLE001
            log.exception("consumer %s disconnected, retrying in 5s", queue)
            time.sleep(5)
