import importlib.util
from pathlib import Path


def _load_script_module():
    path = Path(__file__).resolve().parents[1] / "scripts" / "discover_telegram_personal_contacts.py"
    spec = importlib.util.spec_from_file_location("telegram_personal_discovery_script", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_seeds_include_metadata_biography_and_bio_links() -> None:
    module = _load_script_module()
    metadata = {
        "contacts": {"telegram_channels": ["stored_channel"]},
        "biography": "Мой ТГ канал t.me/biography_channel\nПо рекламе @biography_contact",
        "raw_profile_payload": {
            "bio_links": [{"title": "Личный Telegram", "url": "https://t.me/personal_contact"}],
        },
    }

    seeds = module.extract_account_seeds(metadata)
    by_handle = {}
    for seed in seeds:
        by_handle.setdefault(seed.handle, set()).add(seed.source)

    assert by_handle["stored_channel"] == {"metadata:telegram_channels"}
    assert "biography_channel" in by_handle
    assert "biography_contact" in by_handle
    assert by_handle["personal_contact"] == {"instagram_bio_link"}


def test_invalid_metadata_shapes_fail_closed() -> None:
    module = _load_script_module()
    assert module.extract_account_seeds(None) == []
    assert module.extract_account_seeds({"contacts": [], "biography": 123, "raw_profile_payload": []}) == []
