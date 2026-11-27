"""Persistent private runtime data must survive source-only deployments."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_telegram_scripts_use_persistent_private_state() -> None:
    scripts = [
        "scripts/run_telegram_optimized_pool.sh",
        "scripts/run_telegram_optimized_apply.sh",
        "scripts/initialize_telegram_optimized_store.sh",
        "scripts/run_telegram_full_discovery.sh",
        "scripts/run_telegram_full_validation.sh",
        "scripts/run_telegram_full_pipeline.sh",
        "scripts/apply_telegram_contact_pipeline.py",
        "scripts/apply_telegram_verified_contacts.py",
        "scripts/discover_telegram_personal_contacts.py",
    ]
    for name in scripts:
        content = (ROOT / name).read_text(encoding="utf-8")
        assert "deliverables/" not in content, name
        assert "var/lib/" in content, name

    apply_script = (ROOT / "scripts/run_telegram_optimized_apply.sh").read_text(encoding="utf-8")
    assert "/app/var/backups/telegram-contact-pipeline" in apply_script


def test_private_data_is_excluded_from_git_docker_and_deploy() -> None:
    for name in (".gitignore", ".dockerignore"):
        content = (ROOT / name).read_text(encoding="utf-8")
        assert "deliverables/" in content
        assert "var/" in content

    deploy = (ROOT / "scripts/deploy_scraper.sh").read_text(encoding="utf-8")
    for directory in ("backups/", "deliverables/", "var/", "sessions/", "raw_sessions/"):
        assert f"--exclude='{directory}'" in deploy


def test_active_entrypoints_create_private_files() -> None:
    for name in ("scripts/run_telegram_optimized_pool.sh", "scripts/run_telegram_optimized_apply.sh"):
        assert "umask 077" in (ROOT / name).read_text(encoding="utf-8")
    for name in ("scripts/run_telegram_contact_worker.py", "scripts/apply_telegram_contact_pipeline.py"):
        assert "os.umask(0o077)" in (ROOT / name).read_text(encoding="utf-8")
