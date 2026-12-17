"""Recovery retention configuration must apply equally to quick snapshots."""
import pytest

from hermes_cli import update_cmd_maint as maint
from hermes_cli.config_defaults import DEFAULT_CONFIG


def test_quick_snapshot_size_cap_is_a_recognized_config_key():
    assert DEFAULT_CONFIG["updates"]["pre_update_snapshot_max_mb"] == 1024


@pytest.mark.parametrize("value,expected", [(2, 2), ("2", 2), ("invalid", 1), (-1, 1)])
def test_quick_snapshot_retention(tmp_path, monkeypatch, value, expected):
    calls = []
    monkeypatch.setattr(maint, "_load_updates_cfg", lambda: {"backup_keep": value})
    monkeypatch.setattr("hermes_cli.backup.create_quick_snapshot", lambda **kw: calls.append(kw))
    monkeypatch.setattr("hermes_cli.backup.create_pre_update_snapshots_all_profiles", lambda **kw: calls.append(kw))
    maint._run_quick_snapshots()
    assert [row["keep"] for row in calls] == [expected, expected]
    assert [row["max_file_size"] for row in calls] == [1 << 30, 1 << 30]


def test_quick_snapshot_size_cap_from_config(monkeypatch):
    calls = []
    monkeypatch.setattr(
        maint,
        "_load_updates_cfg",
        lambda: {"backup_keep": 2, "pre_update_snapshot_max_mb": 2048},
    )
    monkeypatch.setattr("hermes_cli.backup.create_quick_snapshot", lambda **kw: calls.append(kw))
    monkeypatch.setattr("hermes_cli.backup.create_pre_update_snapshots_all_profiles", lambda **kw: calls.append(kw))

    maint._run_quick_snapshots()

    assert [row["max_file_size"] for row in calls] == [2048 << 20, 2048 << 20]


@pytest.mark.parametrize(
    "value,expected",
    [
        (0, None),
        (True, 1 << 30),
        (0.5, 1 << 30),
        (2.7, 1 << 30),
        (float("inf"), 1 << 30),
        ("invalid", 1 << 30),
        (-1, 1 << 30),
        ("2048", 2048 << 20),
    ],
)
def test_quick_snapshot_size_cap_validation(monkeypatch, value, expected):
    monkeypatch.setattr(maint, "_load_updates_cfg", lambda: {"pre_update_snapshot_max_mb": value})

    assert maint._resolve_pre_update_snapshot_max_file_size() == expected


def test_quick_snapshot_cap_does_not_expand_integrity_probe(tmp_path, monkeypatch):
    db_path = tmp_path / "state.db"
    db_path.touch()
    calls = []
    monkeypatch.setattr("hermes_cli.config.get_hermes_home", lambda: tmp_path)
    monkeypatch.setattr("persistence_assembly.profile_scope", lambda **_kw: object())
    monkeypatch.setattr("persistence_assembly.store_location", lambda _scope: db_path)
    monkeypatch.setattr(
        "hermes_cli.backup.verify_sqlite_integrity",
        lambda path, **kw: calls.append((path, kw)) or {"valid": True},
    )

    maint._verify_state_db_after_snapshot("snapshot-id")

    assert calls == [
        (
            db_path,
            {
                "check_header": True,
                "run_pragma": True,
                "max_bytes": maint._PRE_UPDATE_SNAPSHOT_MAX_FILE_SIZE,
            },
        )
    ]
