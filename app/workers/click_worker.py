"""Asynchronous Redis Streams consumer worker for batch click ingestion into PostgreSQL."""

import asyncio
import logging
import signal
import socket
import uuid
from contextlib import suppress
from datetime import UTC, datetime

from redis.asyncio import Redis
from redis.exceptions import ResponseError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.user_agent import parse_user_agent
from app.db.redis import close_redis_client, create_redis_client
from app.db.session import create_engine_from_settings, create_session_factory
from app.repositories.click import ClickRecord, ClickRepository

logger = logging.getLogger(__name__)


class ClickIngestionWorker:
    """Consumes click events from Redis Streams and batch-writes them to PostgreSQL."""

    def __init__(
        self,
        *,
        redis: Redis,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        consumer_name: str | None = None,
    ) -> None:
        self._redis = redis
        self._session_factory = session_factory
        self._settings = settings
        self._consumer_name = consumer_name or f"{socket.gethostname()}-{uuid.uuid4().hex[:6]}"
        self._stop_event = asyncio.Event()

    async def ensure_consumer_group(self) -> None:
        """Create the Redis Stream consumer group idempotently."""
        try:
            await self._redis.xgroup_create(
                name=self._settings.click_stream_key,
                groupname=self._settings.click_stream_group,
                id="0",
                mkstream=True,
            )
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    @staticmethod
    def parse_stream_fields(fields: dict[str, str]) -> ClickRecord:
        """Deserialize and enrich one Redis Stream message into a ClickRecord."""
        raw_ua = fields.get("user_agent") or None
        parsed_ua = parse_user_agent(raw_ua)

        raw_ts = fields.get("clicked_at")
        clicked_at = datetime.fromisoformat(raw_ts) if raw_ts else datetime.now(UTC)
        if clicked_at.tzinfo is None:
            clicked_at = clicked_at.replace(tzinfo=UTC)

        return ClickRecord(
            url_id=uuid.UUID(fields["url_id"]),
            clicked_at=clicked_at,
            ip_hash=fields["ip_hash"],
            referrer=(fields.get("referrer") or None),
            user_agent=raw_ua,
            device_type=parsed_ua.device_type,
            browser=parsed_ua.browser,
            os=parsed_ua.os,
            country=(fields.get("country") or None),
        )

    async def process_once(self, *, block_ms: int | None = None) -> int:
        """Read up to one batch from the stream, persist to Postgres, and XACK."""
        effective_block = self._settings.click_worker_block_ms if block_ms is None else block_ms
        response = await self._redis.xreadgroup(
            groupname=self._settings.click_stream_group,
            consumername=self._consumer_name,
            streams={self._settings.click_stream_key: ">"},
            count=self._settings.click_worker_batch_size,
            block=effective_block,
        )
        if not response:
            return 0

        records: list[ClickRecord] = []
        ack_ids: list[str] = []

        for _stream_name, entries in response:
            for msg_id, fields in entries:
                try:
                    records.append(self.parse_stream_fields(fields))
                except Exception as exc:
                    logger.warning(
                        "Skipping malformed click stream entry",
                        extra={"msg_id": msg_id},
                        exc_info=exc,
                    )
                ack_ids.append(msg_id)

        written = 0
        if records:
            async with self._session_factory() as session:
                repo = ClickRepository(session=session)
                written = await repo.bulk_insert_and_increment(records)

        if ack_ids:
            await self._redis.xack(
                self._settings.click_stream_key,
                self._settings.click_stream_group,
                *ack_ids,
            )

        return written

    def request_stop(self) -> None:
        """Signal the worker loop to exit gracefully after current batch."""
        self._stop_event.set()

    async def run_forever(self) -> None:
        """Run the ingestion loop until stopped."""
        await self.ensure_consumer_group()
        logger.info(
            "Click ingestion worker started",
            extra={
                "stream": self._settings.click_stream_key,
                "group": self._settings.click_stream_group,
                "consumer": self._consumer_name,
            },
        )
        while not self._stop_event.is_set():
            try:
                processed = await self.process_once()
                if processed > 0:
                    logger.info("Ingested click batch", extra={"count": processed})
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("Error in click ingestion worker loop", exc_info=exc)
                await asyncio.sleep(1.0)

        logger.info("Click ingestion worker stopped")


async def _run_worker_entrypoint() -> None:
    settings = get_settings()
    configure_logging(level=settings.log_level, log_format=settings.log_format)

    engine = create_engine_from_settings(settings)
    session_factory = create_session_factory(engine)
    redis = create_redis_client(settings)

    worker = ClickIngestionWorker(
        redis=redis,
        session_factory=session_factory,
        settings=settings,
    )

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):
            # Windows event loops do not support add_signal_handler for all signals.
            loop.add_signal_handler(sig, worker.request_stop)

    try:
        await worker.run_forever()
    finally:
        await close_redis_client(redis)
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_run_worker_entrypoint())
