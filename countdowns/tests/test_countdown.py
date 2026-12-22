from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import storage
import web


@pytest.fixture()
def temp_db(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "test_countdowns.db"
    storage.init_db(db_file)
    monkeypatch.setattr(storage, "DB_PATH", db_file)
    return db_file


def test_timezone_and_remaining_parts(temp_db):
    tz = ZoneInfo("Asia/Phnom_Penh")
    now = datetime(2026, 12, 18, 19, 0, 0, tzinfo=tz)
    dt, title, emoji = storage.parse_target_datetime(
        ["2026-12-20", "20:30", "✈️", "Cambodia", "Trip"], tz
    )
    assert title == "Cambodia Trip"
    assert emoji == "✈️"

    cid = storage.add_countdown(-1001, title, dt, emoji=emoji, created_dt=now, db_path=temp_db)
    cd = storage.get_countdown_by_id(cid, -1001, db_path=temp_db)
    assert cd is not None

    parts = storage.get_remaining_parts(cd.target_iso, now)
    assert parts == (2, 1, 30, 0)


def test_expired_event_returns_none(temp_db):
    tz = ZoneInfo("Asia/Phnom_Penh")
    now = datetime(2026, 12, 18, 19, 0, 0, tzinfo=tz)
    past = now - timedelta(seconds=10)
    cid = storage.add_countdown(-1001, "Past Event", past, created_dt=now - timedelta(days=1), db_path=temp_db)
    cd = storage.get_countdown_by_id(cid, -1001, db_path=temp_db)
    assert storage.get_remaining_parts(cd.target_iso, now) is None
    assert storage.compute_progress(cd.created_iso, cd.target_iso, now) == 100.0


def test_duplicate_prevention(temp_db):
    tz = ZoneInfo("Asia/Phnom_Penh")
    target = datetime(2027, 1, 1, 0, 0, tzinfo=tz)
    storage.add_countdown(-1001, "New Year", target, db_path=temp_db)
    with pytest.raises(ValueError):
        storage.add_countdown(-1001, "new year", target, db_path=temp_db)


def test_edit_and_delete(temp_db):
    tz = ZoneInfo("Asia/Phnom_Penh")
    target = datetime(2027, 1, 1, 0, 0, tzinfo=tz)
    cid = storage.add_countdown(-1001, "Old Title", target, db_path=temp_db)
    storage.mark_notified(cid, "notified_7d", db_path=temp_db)

    new_target = datetime(2027, 2, 1, 12, 0, tzinfo=tz)
    assert storage.update_countdown(-1001, cid, title="New Title", target_dt=new_target, emoji="🎉", db_path=temp_db)
    cd = storage.get_countdown_by_id(cid, -1001, db_path=temp_db)
    assert cd.title == "New Title"
    assert cd.emoji == "🎉"
    assert cd.notified_7d == 0

    assert storage.remove_countdown(-1001, cid, db_path=temp_db)
    assert storage.get_countdown_by_id(cid, -1001, db_path=temp_db) is None


def test_web_api(temp_db, monkeypatch):
    tz = ZoneInfo("Asia/Phnom_Penh")
    now = datetime.now(tz)
    target = now + timedelta(days=3)
    storage.add_countdown(-1009, "Web Test", target, emoji="🚀", created_dt=now, db_path=temp_db)

    monkeypatch.setattr(web, "get_countdowns", lambda chat_id: storage.get_countdowns(chat_id, temp_db))
    monkeypatch.setattr(web, "get_all_countdowns", lambda: storage.get_all_countdowns(temp_db))

    client = TestClient(web.app)
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"

    res = client.get("/api/countdowns?chat_id=-1009")
    assert res.status_code == 200
    data = res.json()
    assert len(data["countdowns"]) == 1
    assert data["countdowns"][0]["title"] == "Web Test"
    assert data["countdowns"][0]["emoji"] == "🚀"
