from types import SimpleNamespace

from src.api.services.telegram_floodgate import TelegramFloodgate


def test_rpc_budget_counts_only_resolve_username(monkeypatch, tmp_path) -> None:
    captured = {}

    class Handle:
        def detach(self):
            captured["detached"] = True

    def attach(client, gate, phone, **kwargs):
        captured.update(kwargs)
        captured["phone"] = phone
        return Handle()

    monkeypatch.setattr("src.api.services.telegram_floodgate.attach_rpc_gate", attach)
    floodgate = TelegramFloodgate(object(), tmp_path / "one.session", resolve_jitter_s=0)
    budget = captured["budgets"][0]
    resolve = SimpleNamespace(rpc="ResolveUsernameRequest")
    history = SimpleNamespace(rpc="GetHistoryRequest")

    assert budget.applies(resolve) is True
    assert budget.applies(history) is False
    assert budget.peek_batch([resolve]) == 0
    budget.commit_batch([resolve])
    assert floodgate.resolve_limiter.used("one") == 1

    floodgate._on_flood(12, "ResolveUsernameRequest")
    state = floodgate.resolve_limiter.snapshot_state()
    assert state["one"]["tightened"]["cap"] == 30
    floodgate.close()
    assert captured["detached"] is True
