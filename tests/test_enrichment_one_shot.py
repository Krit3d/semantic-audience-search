import asyncio
from types import SimpleNamespace

from src.workers.enrichment_worker import EnrichmentWorker


class _Db:
    async def init_db(self):
        return None

    async def close(self):
        return None


def test_run_until_empty_stops_only_after_an_idle_wave():
    worker = EnrichmentWorker.__new__(EnrichmentWorker)
    worker.settings = SimpleNamespace(processing_batch_id=17)
    worker._concurrency = 2
    worker._shutdown_event = asyncio.Event()
    worker._processing_ids = set()
    worker._failed_ids = set()
    worker._enriched_ids = set()
    worker._llm_client = None
    worker._db = _Db()
    calls = []

    async def process():
        calls.append(1)
        return len(calls) <= 2

    worker._process_single_unit = process
    result = asyncio.run(worker.run_until_empty())

    assert result == {"enriched": 0, "failed": 0}
    assert len(calls) == 4


def test_insufficient_balance_is_detected_separately():
    from src.workers.enrichment_worker import _is_insufficient_balance

    assert _is_insufficient_balance(Exception("Insufficient balance"))
    assert _is_insufficient_balance(Exception("insufficient_funds"))
    assert not _is_insufficient_balance(Exception("429 Too Many Requests"))
