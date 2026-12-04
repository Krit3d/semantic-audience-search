from __future__ import annotations

import argparse
import asyncio
import logging
import re
import signal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import selectinload

try:
    import asyncpg.exceptions

    PostgresError = asyncpg.exceptions.PostgresError
except ImportError:
    PostgresError = Exception

from src.config.config import Settings, load_settings
from src.db.database import Database
from src.db.models import Account, Content
from src.embeddings.client import (
    CATEGORIES_COLLECTION,
    ENTITIES_COLLECTION,
    POSTS_COLLECTION,
)
from src.embeddings.qdrant_service import QdrantService
from src.embeddings.visual_service import VisualEmbeddingService
from src.parser.creators.core.schemas import ContentMetadata

logger = logging.getLogger(__name__)

_BASE_BACKOFF: float = 1.0
_MAX_BACKOFF: float = 60.0
_MIN_TEXT_LENGTH: int = 15
_MAX_SUB_BATCH: int = 32
_AVG_LEN_TIER_1: int = 2000
_TIER_1_BATCH: int = 16
_AVG_LEN_TIER_2: int = 4000
_TIER_2_BATCH: int = 8
_AVG_LEN_TIER_3: int = 8000
_TIER_3_BATCH: int = 4

_NOISE_WORDS: frozenset[str] = frozenset({
    "music", "музыка", "смех", "шум", "аплодисменты",
    "laughter", "applause", "inaudible", "нрзб",
    "background noise", "crowd", "cheering", "silence",
    "static", "cough", "кашель", "звуковые эффекты",
    "звук", "тишина", "шепот", "whisper", "breathing",
    "дыхание", "грохот", "шипение", "свист", "scribble",
})

_BRACKET_NOISE_RE = re.compile(
    r"\[([^\]]*)\]|\(([^)]*)\)",
    re.IGNORECASE,
)

_HALLUCINATION_RE = re.compile(
    r"(?:"
    r"[Tt]hank(?:s)?\s+(?:you\s+)?for\s+(?:watching|listening|viewing|subscribing)"
    r"|"
    r"Спасибо\s+за\s+(?:просмотр|прослушивание|подписку|поддержку)"
    r"|"
    r"[Ss]ubtitles?\s+(?:by|created|made|translated)"
    r"|"
    r"Субтитры\s+(?:созданы|сделаны|переведены|созданы)"
    r"|"
    r"[Cc]ommunity|Сообщество"
    r"|"
    r"Пожалуйста,\s+(?:подпишитесь|ставьте\s+лайк|нажмите\s+колокольчик)"
    r"|"
    r"[Pp]lease\s+(?:subscribe|like|hit\s+the\s+bell)"
    r")",
)

_WORD_TOKEN_RE = re.compile(r"\b(\w+(?:\s+\w+){0,4})\b", re.UNICODE)

_WHITESPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_MULTI_SPACE_RE = re.compile(r" {2,}")

_SENTENCE_REPEAT_RE = re.compile(r"\s+")

_MAX_CONSECUTIVE_REPEATS: int = 3


def _strip_consecutive_repeats(text: str) -> str:
    tokens = _WORD_TOKEN_RE.findall(text)
    if len(tokens) < _MAX_CONSECUTIVE_REPEATS:
        return text
    result: list[str] = []
    i = 0
    while i < len(tokens):
        run_token = tokens[i].strip().lower()
        run_len = 1
        while (
            i + run_len < len(tokens)
            and tokens[i + run_len].strip().lower() == run_token
        ):
            run_len += 1
        if run_len >= _MAX_CONSECUTIVE_REPEATS:
            result.append(tokens[i])
        else:
            result.extend(tokens[i : i + run_len])
        i += run_len
    if len(result) == len(tokens):
        return text
    return " ".join(result)


def _strip_sentence_repeats(text: str) -> str:
    tokens = _SENTENCE_REPEAT_RE.split(text.strip())
    if len(tokens) < 2:
        return text
    changed = True
    while changed:
        changed = False
        n = len(tokens)
        for w in range(n // 2, 0, -1):
            i = 0
            while i + 2 * w <= n:
                if tokens[i : i + w] == tokens[i + w : i + 2 * w]:
                    tokens = tokens[: i + w] + tokens[i + 2 * w :]
                    changed = True
                    break
                i += 1
            if changed:
                break
    return " ".join(tokens)


class EmbeddingWorker:

    def __init__(
        self,
        db: Database,
        qdrant: QdrantService,
        visual_service: VisualEmbeddingService,
        settings: Settings,
        batch_size: int = 64,
        poll_interval: int = 5,
        processing_batch: int | None = None,
    ) -> None:
        self.db = db
        self.qdrant = qdrant
        self.visual_service = visual_service
        self.settings = settings
        self.batch_size = batch_size
        self.poll_interval = poll_interval
        self.processing_batch = processing_batch
        self.priority_mode: bool = False
        self._shutdown_event = asyncio.Event()
        self.stats: dict[str, Any] = {"embedded": 0, "skipped": 0, "embedded_ids": []}

    async def _fetch_unembedded_content(self, limit: int) -> list[Content]:
        conditions = [
            Content.is_embedded.is_(False),
            Account.status == "verified",
        ]
        if self.processing_batch is not None:
            conditions.append(Account.processing_batch == self.processing_batch)
        async with self.db.async_session() as session:
            result = await session.execute(
                select(Content)
                .options(selectinload(Content.account))
                .join(Content.account)
                .where(*conditions)
                .order_by(Content.id.desc() if self.priority_mode else Content.id.asc())
                .limit(limit)
            )
            return list(result.scalars().all())

    async def _mark_content_embedded(self, content_ids: list[int]) -> None:
        last_error: Exception | None = None
        for attempt in range(6):
            try:
                async with self.db.async_session() as session:
                    await session.execute(
                        update(Content).where(Content.id.in_(content_ids)).values(is_embedded=True)
                    )
                    await session.commit()
                return
            except (TimeoutError, DBAPIError) as exc:
                last_error = exc
                wait = 2.0 * (attempt + 1)
                logger.warning(
                    "Timeout/lock marking %d content items as embedded (attempt %d/6), retrying in %.1fs",
                    len(content_ids), attempt + 1, wait,
                )
                await asyncio.sleep(wait)
        raise last_error  # type: ignore[misc]

    def handle_shutdown(self, *args: object) -> None:
        logger.info("Shutdown signal received, finishing current sub-batch before exit")
        self._shutdown_event.set()

    def _clean_text(self, text: str) -> str:
        text = re.sub(r'(?<=[\w])([#@])', r' \1', text)

        def _strip_bracket_noise(m: re.Match[str]) -> str:
            inner = (m.group(1) or m.group(2) or "").strip()
            inner_lower = inner.lower()
            if any(w in inner_lower for w in _NOISE_WORDS):
                return ""
            return m.group(0)

        cleaned = _BRACKET_NOISE_RE.sub(_strip_bracket_noise, text)
        cleaned = _HALLUCINATION_RE.sub("", cleaned)
        cleaned = _strip_consecutive_repeats(cleaned)
        cleaned = _strip_sentence_repeats(cleaned)
        cleaned = _WHITESPACE_RE.sub(" ", cleaned)
        cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned)
        return cleaned.strip()

    def _safe_parse_content_metadata(
        self, raw: dict[str, Any] | None
    ) -> ContentMetadata | None:
        if not raw:
            return None
        try:
            return ContentMetadata(**raw)
        except Exception:
            return None

    def _assemble_embedding_text(self, post: Content) -> str:
        parts: list[str] = []

        content_meta = self._safe_parse_content_metadata(post.raw_metadata)

        account = post.account
        if account and account.description:
            cleaned_bio = self._clean_text(account.description)
            if cleaned_bio:
                parts.append(cleaned_bio)

        cleaned_content = ""
        if post.content:
            cleaned_content = self._clean_text(post.content)

        cleaned_transcription = ""
        if post.transcription:
            cleaned_transcription = self._clean_text(post.transcription)

        if cleaned_content and cleaned_transcription:
            if (
                cleaned_content == cleaned_transcription
                or cleaned_content in cleaned_transcription
            ):
                parts.append(cleaned_transcription)
            elif cleaned_transcription in cleaned_content:
                parts.append(cleaned_content)
            else:
                parts.append(cleaned_content)
                parts.append(cleaned_transcription)
        elif cleaned_content:
            parts.append(cleaned_content)
        elif cleaned_transcription:
            parts.append(cleaned_transcription)

        hashtags: list[str] | None = None
        if content_meta and content_meta.hashtags:
            hashtags = content_meta.hashtags
        elif post.raw_metadata:
            h = post.raw_metadata.get("hashtags")
            if isinstance(h, list) and h:
                hashtags = [str(x) for x in h]
            elif isinstance(h, str) and h:
                hashtags = [h]
        if hashtags:
            parts.append(", ".join(hashtags))

        return "\n".join(parts)

    def _compute_sub_batch_size(self, texts: list[str]) -> int:
        if not texts:
            return _MAX_SUB_BATCH
        avg_len = sum(len(t) for t in texts) / len(texts)
        if avg_len > _AVG_LEN_TIER_3:
            return _TIER_3_BATCH
        if avg_len > _AVG_LEN_TIER_2:
            return _TIER_2_BATCH
        if avg_len > _AVG_LEN_TIER_1:
            return _TIER_1_BATCH
        return _MAX_SUB_BATCH

    async def _process_batch(self, posts: list[Content]) -> None:
        points: list[dict[str, Any]] = []
        valid_posts: list[Content] = []
        skip_ids: list[int] = []

        for post in posts:
            text_to_embed = self._assemble_embedding_text(post)
            stripped_text = text_to_embed.strip()

            if len(stripped_text) < _MIN_TEXT_LENGTH:
                logger.debug(
                    "Content id=%s produced text shorter than %d chars after cleaning, skipping embedding",
                    post.id,
                    _MIN_TEXT_LENGTH,
                )
                skip_ids.append(post.id)
                continue

            account = post.account
            subscribers_count: int = account.subscribers_count if account and account.subscribers_count else 0
            is_author_blog: bool | None = account.is_author_blog if (account and account.is_author_blog is not None) else None
            views: int = post.views or 0
            comments_count: int = post.comments_count or 0
            shares_count: int = post.shares_count or 0
            reactions_count: int = post.reactions_count or 0

            published_at_ts: int | None = int(post.published_at.timestamp()) if post.published_at else None

            payload: dict[str, Any] = {
                "post_id": post.id,
                "account_id": post.account_id,
                "platform": account.platform if account else "UNKNOWN",
                "subscribers_count": subscribers_count,
                "is_author_blog": is_author_blog,
                "views": views,
                "comments_count": comments_count,
                "shares_count": shares_count,
                "reactions_count": reactions_count,
                "published_at": published_at_ts,
                "text": stripped_text,
            }

            static_avg_er: float | None = account.static_avg_er if account else None
            if static_avg_er is not None:
                payload["static_avg_er"] = static_avg_er

            points.append(payload)
            valid_posts.append(post)

        if skip_ids:
            await self._mark_content_embedded(skip_ids)
            self.stats["skipped"] += len(skip_ids)
            logger.debug(
                "Marked %d posts as embedded (skipped due to insufficient text)",
                len(skip_ids),
            )

        if not points:
            return

        texts = [p["text"] for p in points]
        sub_batch_size = self._compute_sub_batch_size(texts)
        total_embedded = 0

        for i in range(0, len(points), sub_batch_size):
            if self._shutdown_event.is_set():
                logger.info(
                    "Shutdown requested, stopping batch processing after %d/%d items",
                    total_embedded,
                    len(points),
                )
                break

            sub_batch = points[i : i + sub_batch_size]
            sub_posts = valid_posts[i : i + sub_batch_size]
            try:
                visual_tasks: list[asyncio.Task[list[float] | None]] = []
                for post in sub_posts:
                    content_meta = self._safe_parse_content_metadata(post.raw_metadata)
                    video_url = content_meta.video_url if content_meta else None
                    visual_tasks.append(
                        asyncio.ensure_future(
                            self.visual_service.extract_visual_embedding(video_url)
                        )
                    )
                visual_embeddings = await asyncio.gather(*visual_tasks)
                await self.qdrant.upsert_batch(sub_batch, list(visual_embeddings))
                sub_ids = [p["post_id"] for p in sub_batch]
                await self._mark_content_embedded(sub_ids)
                total_embedded += len(sub_ids)
                self.stats["embedded"] += len(sub_ids)
                self.stats["embedded_ids"].extend(sub_ids)
                logger.debug(
                    "Embedded sub-batch of %d items (%d/%d total)",
                    len(sub_ids),
                    total_embedded,
                    len(points),
                )
            except Exception as e:
                logger.error(
                    "Failed to embed sub-batch of %d items: %s",
                    len(sub_batch),
                    e,
                    exc_info=True,
                )
                raise

        logger.info("Successfully embedded %d content items", total_embedded)

    async def _backoff_wait(self, attempt: int) -> None:
        backoff_time = min(
            _BASE_BACKOFF * (2 ** (attempt - 1)),
            _MAX_BACKOFF,
        )
        try:
            await asyncio.wait_for(
                self._shutdown_event.wait(),
                timeout=backoff_time,
            )
        except asyncio.TimeoutError:
            pass

    async def run(self) -> None:
        logger.info(
            "Embedding worker started (batch_size=%d, poll_interval=%ds, priority_mode=%s, processing_batch=%s)",
            self.batch_size,
            self.poll_interval,
            self.priority_mode,
            self.processing_batch if self.processing_batch is not None else "ALL(legacy)",
        )

        consecutive_errors = 0

        while not self._shutdown_event.is_set():
            try:
                try:
                    posts = await self._fetch_unembedded_content(
                        limit=self.batch_size
                    )
                except (OperationalError, PostgresError) as e:
                    consecutive_errors += 1
                    logger.warning(
                        "Database error while fetching content: %s. Backing off for %.1fs (attempt %d)",
                        e,
                        min(
                            _BASE_BACKOFF * (2 ** (consecutive_errors - 1)),
                            _MAX_BACKOFF,
                        ),
                        consecutive_errors,
                    )
                    await self._backoff_wait(consecutive_errors)
                    continue

                if not posts:
                    logger.debug(
                        "No unembedded content found, sleeping %ds", self.poll_interval
                    )
                    consecutive_errors = 0
                    try:
                        await asyncio.wait_for(
                            self._shutdown_event.wait(),
                            timeout=self.poll_interval,
                        )
                    except asyncio.TimeoutError:
                        pass
                    continue

                logger.info(
                    "Processing batch of %d unembedded content items", len(posts)
                )
                consecutive_errors = 0

                await self._process_batch(posts)

                await asyncio.sleep(1)

            except asyncio.CancelledError:
                logger.info("Embedding worker task cancelled")
                break
            except Exception as e:
                consecutive_errors += 1
                backoff_time = min(
                    _BASE_BACKOFF * (2 ** (consecutive_errors - 1)),
                    _MAX_BACKOFF,
                )
                logger.error(
                    "Unexpected error in embedding worker loop: %s. Backing off for %.1fs (attempt %d)",
                    e,
                    backoff_time,
                    consecutive_errors,
                    exc_info=True,
                )
                await self._backoff_wait(consecutive_errors)

        logger.info("Embedding worker stopped")

    async def run_until_empty(self) -> dict[str, Any]:
        logger.info(
            "Embedding worker one-shot run started (processing_batch=%s)",
            self.processing_batch if self.processing_batch is not None else "ALL(legacy)",
        )
        while not self._shutdown_event.is_set():
            posts = await self._fetch_unembedded_content(limit=self.batch_size)
            if not posts:
                break
            logger.info("Processing batch of %d unembedded content items", len(posts))
            await self._process_batch(posts)
        logger.info(
            "One-shot run finished: embedded=%d skipped=%d",
            self.stats["embedded"],
            self.stats["skipped"],
        )
        return self.stats


async def _dry_run_chunk(worker: EmbeddingWorker) -> None:
    conditions = [
        Content.is_embedded.is_(False),
        Account.status == "verified",
    ]
    if worker.processing_batch is not None:
        conditions.append(Account.processing_batch == worker.processing_batch)

    total_posts = 0
    author_ids: set[int] = set()
    valid_posts = 0
    skipped_posts = 0
    last_id = 0
    page_size = 2000

    async with worker.db.async_session() as session:
        total = (
            await session.execute(
                select(func.count(Content.id)).join(Content.account).where(*conditions)
            )
        ).scalar_one()

    logger.info("DRY-RUN: scanning %d candidate posts...", total)

    while True:
        async with worker.db.async_session() as session:
            result = await session.execute(
                select(Content)
                .options(selectinload(Content.account))
                .join(Content.account)
                .where(*conditions, Content.id > last_id)
                .order_by(Content.id.asc())
                .limit(page_size)
            )
            posts = list(result.scalars().all())
        if not posts:
            break
        last_id = posts[-1].id
        total_posts += len(posts)
        for post in posts:
            author_ids.add(post.account_id)
            text_to_embed = worker._assemble_embedding_text(post).strip()
            if len(text_to_embed) < _MIN_TEXT_LENGTH:
                skipped_posts += 1
            else:
                valid_posts += 1
        if total_posts % 10000 < page_size:
            logger.info(
                "DRY-RUN progress: %d/%d posts scanned (valid=%d skipped=%d)",
                total_posts, total, valid_posts, skipped_posts,
            )

    logger.info("=" * 60)
    logger.info("DRY-RUN (processing_batch=%s)", worker.processing_batch if worker.processing_batch is not None else "ALL(legacy)")
    logger.info("  Authors in scope:            %d", len(author_ids))
    logger.info("  Posts candidates:            %d", total_posts)
    logger.info("  Posts to upsert (text ok):   %d", valid_posts)
    logger.info("  Posts skipped (short text):  %d", skipped_posts)
    logger.info("  Total matching DB filter:    %d", total)
    logger.info("=" * 60)


async def _create_qdrant_snapshot(qdrant: QdrantService) -> str:
    snapshot = await qdrant.client.create_snapshot(collection_name=qdrant.collection_name)
    snapshot_path = f"/qdrant/snapshots/{qdrant.collection_name}/{snapshot.name}"
    logger.info("Qdrant snapshot created: %s (server-side path: %s)", snapshot.name, snapshot_path)
    return snapshot_path


async def _create_all_snapshots(qdrant: QdrantService) -> list[str]:
    collections = [POSTS_COLLECTION, ENTITIES_COLLECTION, CATEGORIES_COLLECTION]
    if qdrant.collection_name and qdrant.collection_name not in collections:
        collections.append(qdrant.collection_name)
    paths: list[str] = []
    for name in collections:
        try:
            snapshot = await qdrant.client.create_snapshot(collection_name=name)
            path = f"/qdrant/snapshots/{name}/{snapshot.name}"
            paths.append(path)
            logger.info("Snapshot for collection %s: %s", name, path)
        except Exception as e:
            logger.error("Failed to snapshot collection %s: %s", name, e)
            raise
    return paths


async def _verify_after_run(
    qdrant: QdrantService,
    embedded_ids: list[int],
    points_before: int,
    sample_size: int = 5,
) -> bool:
    collection = await qdrant.client.get_collection(qdrant.collection_name)
    points_after = collection.points_count or 0
    logger.info(
        "Verification: collection points before=%d after=%d delta=%d",
        points_before,
        points_after,
        points_after - points_before,
    )

    ok = points_after >= points_before
    if not ok:
        logger.error("Verification FAILED: points count decreased (%d -> %d)", points_before, points_after)

    sample_ids = embedded_ids[:sample_size]
    if not sample_ids:
        logger.warning("Verification: no embedded post ids to sample")
        return ok

    records = await qdrant.client.retrieve(
        collection_name=qdrant.collection_name,
        ids=sample_ids,
        with_payload=True,
        with_vectors=True,
    )

    expected_payload_keys = {
        "post_id", "account_id", "platform", "subscribers_count",
        "is_author_blog", "views", "comments_count", "shares_count",
        "reactions_count", "published_at", "text",
    }

    for record in records:
        payload = record.payload or {}
        missing = expected_payload_keys - set(payload.keys())
        vectors = record.vector if isinstance(record.vector, dict) else {}
        dense = vectors.get("text")
        dense_dim = len(dense) if isinstance(dense, list) else 0
        sparse = vectors.get("text_sparse")
        sparse_ok = sparse is not None and bool(getattr(sparse, "indices", None))
        checks = {
            "payload_complete": not missing,
            "is_author_blog_set": payload.get("is_author_blog") is not None,
            "dense_dim_1024": dense_dim == 1024,
            "sparse_present": sparse_ok,
        }
        record_ok = all(checks.values())
        ok = ok and record_ok
        if record_ok:
            logger.info("Verification: point %s OK (dense=%d, is_author_blog=%s)", record.id, dense_dim, payload.get("is_author_blog"))
        else:
            logger.error(
                "Verification FAILED for point %s: %s (missing payload keys: %s)",
                record.id,
                checks,
                sorted(missing) or "none",
            )

    found_ids = {int(r.id) for r in records}
    for missing_id in set(sample_ids) - found_ids:
        logger.error("Verification FAILED: point %s not found in collection", missing_id)
        ok = False

    logger.info("Verification %s", "PASSED" if ok else "FAILED")
    return ok


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Embedding worker (PostgreSQL -> Qdrant social_posts)")
    parser.add_argument("--dry-run", action="store_true", help="Only count authors/posts/points in scope; no writes")
    parser.add_argument("--snapshot", action="store_true", help="Create a Qdrant collection snapshot before processing")
    parser.add_argument("--once", action="store_true", help="Process until the queue is empty, then exit")
    parser.add_argument("--verify", action="store_true", help="After a --once run, verify collection counts and sample N=5 new points")
    parser.add_argument("--batch-id", type=int, default=None, help="Override PROCESSING_BATCH_ID for this run")
    return parser.parse_args(argv)


async def run_embedding_worker() -> None:
    args = _parse_args()
    settings = load_settings()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logger.info("Starting embedding worker")

    db = Database(settings.db_url)
    await db.init_db()

    qdrant = QdrantService(settings)
    try:
        await qdrant.initialize()
        logger.info("Qdrant service initialized")
    except Exception as e:
        logger.error("Failed to initialize Qdrant: %s", e)
        logger.warning("Embedding worker cannot function without Qdrant - exiting")
        await db.close()
        return

    visual_service = VisualEmbeddingService(settings)

    processing_batch = args.batch_id if args.batch_id is not None else settings.processing_batch_id

    worker = EmbeddingWorker(
        db=db,
        qdrant=qdrant,
        visual_service=visual_service,
        settings=settings,
        batch_size=settings.embedding_batch_size,
        poll_interval=5,
        processing_batch=processing_batch,
    )
    worker.priority_mode = getattr(settings, "embedding_priority_mode", False)

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, worker.handle_shutdown)
        except NotImplementedError:
            signal.signal(sig, worker.handle_shutdown)

    try:
        if args.dry_run:
            await _dry_run_chunk(worker)
            return

        points_before = 0
        if args.verify:
            collection = await qdrant.client.get_collection(qdrant.collection_name)
            points_before = collection.points_count or 0
            logger.info("Collection points before run: %d", points_before)

        if args.snapshot:
            snapshot_paths = await _create_all_snapshots(qdrant)
            for path in snapshot_paths:
                logger.info("Pre-run snapshot ready at %s", path)

        if args.once:
            stats = await worker.run_until_empty()
            if args.verify:
                ok = await _verify_after_run(qdrant, list(stats["embedded_ids"]), points_before)
                if not ok:
                    raise RuntimeError("Post-run verification failed")
            return

        await worker.run()
    finally:
        await qdrant.close()
        await db.close()
        logger.info("Resources cleaned up")


if __name__ == "__main__":
    asyncio.run(run_embedding_worker())
