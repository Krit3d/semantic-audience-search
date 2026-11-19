from types import SimpleNamespace

import pytest

from src.api.routers.crm.deals import delete_deal


class FakeResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class FakeSession:
    def __init__(self, deal):
        self.deal = deal
        self.statements = []
        self.deleted = None
        self.committed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def execute(self, statement):
        self.statements.append(statement)
        if len(self.statements) == 1:
            return FakeResult(self.deal)
        return FakeResult(None)

    async def scalar(self, statement):
        self.statements.append(statement)
        return 1

    async def flush(self):
        pass

    async def delete(self, value):
        self.deleted = value

    async def commit(self):
        self.committed = True


@pytest.mark.asyncio
async def test_delete_deal_detaches_thread_and_removes_restricted_children():
    deal = SimpleNamespace(id=168, account_id=31, primary_thread_id=51)
    session = FakeSession(deal)
    db = SimpleNamespace(async_session=lambda: session)

    result = await delete_deal(168, SimpleNamespace(id=11), db)

    sql = [str(statement) for statement in session.statements]
    assert any(statement.startswith("UPDATE threads SET deal_id=") for statement in sql)
    assert any(statement.startswith("DELETE FROM deal_activities") for statement in sql)
    assert any(statement.startswith("DELETE FROM deal_tasks") for statement in sql)
    assert deal.primary_thread_id is None
    assert session.deleted is deal
    assert session.committed is True
    assert result == {"status": "deleted", "deal_id": 168}
