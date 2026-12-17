"""Tool behaviour against an in-memory fake of the MyTaskly backend."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastmcp.exceptions import ToolError

from src.tools import categories as category_tools
from src.tools import meta as meta_tools
from src.tools import notes as note_tools
from src.tools import tasks as task_tools
from src.tools.meta import TaskItem

USER_ID = 7
ROME = ZoneInfo("Europe/Rome")


@pytest.fixture
def backend(fake_backend, monkeypatch):
    """Fake backend + tools authenticated as USER_ID."""
    for module in (task_tools, category_tools, note_tools, meta_tools):
        monkeypatch.setattr(module, "authenticate_from_context", lambda ctx: USER_ID)
    fake_backend.general = fake_backend.add_category(USER_ID, "Generale")
    return fake_backend


def _utc_iso(local_dt: datetime) -> str:
    return local_dt.replace(tzinfo=ROME).astimezone(timezone.utc).isoformat()


def _local_now() -> datetime:
    return datetime.now(ROME).replace(tzinfo=None)


# --------------------------------------------------------------------------- tasks


async def test_get_tasks_applies_filters_backend_ignores(backend):
    work = backend.add_category(USER_ID, "Lavoro")
    t1 = backend.add_task(USER_ID, backend.general, "Spesa", status="In sospeso", priority="Bassa")
    t2 = backend.add_task(USER_ID, work, "Report", status="Completato", priority="Alta")
    backend.add_task(USER_ID, work, "Riunione", status="In sospeso", priority="Alta")

    by_id = await task_tools.get_tasks(None, task_id=t1)
    assert [t["task_id"] for t in by_id["tasks"]] == [t1]

    completed = await task_tools.get_tasks(None, status="completed")  # alias accepted
    assert [t["task_id"] for t in completed["tasks"]] == [t2]

    work_high = await task_tools.get_tasks(None, category_id=work, priority="high")
    assert {t["title"] for t in work_high["tasks"]} == {"Report", "Riunione"}
    assert backend.calls("GET", f"/tasks/by-category-id/{work}")

    by_title = await task_tools.get_tasks(None, title="RIUN")
    assert [t["title"] for t in by_title["tasks"]] == ["Riunione"]


async def test_get_tasks_projects_fields_and_uses_local_time(backend):
    backend.add_task(USER_ID, backend.general, "Dentista", end_time_utc="2026-07-01T07:30:00+00:00")
    result = await task_tools.get_tasks(None)
    task = result["tasks"][0]
    assert task["end_time"] == "2026-07-01T09:30:00+02:00"  # Europe/Rome, summer time
    for internal in ("user_id", "notification_sent", "google_calendar_event_id", "retry_count"):
        assert internal not in task
    assert result["total"] == 1


async def test_add_task_round_trips_local_time(backend):
    result = await task_tools.add_task(
        None, title="Palestra", category_name="generale", end_time="2026-03-20 18:00:00", priority="high"
    )
    assert result == {"success": True, "task_id": result["task_id"], "category_used": "Generale"}
    sent = backend.calls("POST", "/tasks")[0]["json"]
    assert sent["category_id"] == backend.general
    assert sent["priority"] == "Alta"
    assert sent["description"] == "" and sent["status"] == "In sospeso" and "user" in sent

    listed = await task_tools.get_tasks(None, task_id=result["task_id"])
    assert listed["tasks"][0]["end_time"] == "2026-03-20T18:00:00+01:00"


async def test_add_task_reports_backend_and_category_errors(backend):
    missing = await task_tools.add_task(None, title="X", category_name="Inesistente")
    assert missing["success"] is False
    assert missing["category_suggestions"] == ["Generale"]

    bad_date = await task_tools.add_task(None, title="X", end_time="domani alle 9")
    assert bad_date["success"] is False
    assert "422" in bad_date["message"] and "end_time" in bad_date["message"]
    assert "http" not in bad_date["message"]  # no internal URL leaked to the model

    too_long = await task_tools.add_task(None, title="x" * 101)
    assert too_long["success"] is False


async def test_update_and_delete_task(backend):
    task_id = backend.add_task(USER_ID, backend.general, "Bozza")

    nothing = await task_tools.update_task(None, task_id=task_id)
    assert nothing["success"] is False
    assert not backend.calls("PUT", "/tasks/")

    updated = await task_tools.update_task(None, task_id=task_id, title="Finale", status="done")
    assert updated == {"success": True, "task_id": task_id, "updated_fields": ["title", "status"]}
    assert backend.tasks[task_id]["status"] == "Completato"

    other = backend.add_category(USER_ID, "Spostati")
    moved = await task_tools.update_task(None, task_id=task_id, category_id=other)
    assert moved == {"success": True, "task_id": task_id, "updated_fields": ["category_id"]}
    assert backend.tasks[task_id]["category_id"] == other
    assert backend.calls("PUT", f"/tasks/{task_id}")[-1]["json"] == {"category_id": other}

    assert await task_tools.delete_task(None, task_id=task_id) == {"success": True, "task_id": task_id}
    assert task_id not in backend.tasks

    with pytest.raises(ToolError, match="404: Task not found"):
        await task_tools.delete_task(None, task_id=task_id)


async def test_get_task_stats_computes_documented_counts(backend):
    work = backend.add_category(USER_ID, "Lavoro")
    yesterday = _utc_iso(_local_now() - timedelta(days=1))
    backend.add_task(USER_ID, work, "A", status="In sospeso", priority="Alta", end_time_utc=yesterday)
    backend.add_task(USER_ID, work, "B", status="Completato", priority="Media")
    backend.add_task(USER_ID, backend.general, "C", status="Annullato", priority="Bassa")

    stats = await task_tools.get_task_stats(None)
    assert stats["success"] is True
    assert stats["total"] == 3
    assert stats["by_status"] == {"In sospeso": 1, "Completato": 1, "Annullato": 1}
    assert stats["by_priority"] == {"Alta": 1, "Media": 1, "Bassa": 1}
    assert stats["by_category"][0] == {"category_id": work, "category_name": "Lavoro", "total": 2, "pending": 1}
    assert stats["overdue"] == 1
    assert stats["completion_rate_percent"] == 33.3
    # the old client called GET /tasks/statistics (a category-name route) -> 404
    assert not backend.calls("GET", "/tasks/statistics")


async def test_overdue_and_upcoming_use_calendar_days_and_skip_closed(backend):
    now = _local_now()
    tomorrow_9 = (now + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    in_10_days = (now + timedelta(days=10)).replace(hour=9, minute=0, second=0, microsecond=0)
    three_days_ago = (now - timedelta(days=3)).replace(hour=9, minute=0, second=0, microsecond=0)

    backend.add_task(USER_ID, backend.general, "Domani", end_time_utc=_utc_iso(tomorrow_9))
    backend.add_task(USER_ID, backend.general, "Lontano", end_time_utc=_utc_iso(in_10_days))
    backend.add_task(USER_ID, backend.general, "Annullato", status="Annullato", end_time_utc=_utc_iso(tomorrow_9))
    backend.add_task(USER_ID, backend.general, "Scaduto", end_time_utc=_utc_iso(three_days_ago))
    backend.add_task(USER_ID, backend.general, "Scaduto annullato", status="Annullato",
                     end_time_utc=_utc_iso(three_days_ago))
    backend.add_task(USER_ID, backend.general, "Scaduto fatto", status="Completato",
                     end_time_utc=_utc_iso(three_days_ago))

    upcoming = await task_tools.get_upcoming_tasks(None, days=1)
    assert [(t["title"], t["days_until_due"]) for t in upcoming["tasks"]] == [("Domani", 1)]

    every = await task_tools.get_upcoming_tasks(None)
    assert [t["title"] for t in every["tasks"]] == ["Domani", "Lontano"]
    assert (await task_tools.get_upcoming_tasks(None, limit=1))["total"] == 1

    overdue = await task_tools.get_overdue_tasks(None)
    assert [(t["title"], t["days_overdue"]) for t in overdue["tasks"]] == [("Scaduto", 3)]


# --------------------------------------------------------------------------- categories


async def test_update_category_uses_id_route_and_keeps_other_field(backend):
    category_id = backend.add_category(USER_ID, "Lavoro", "Ufficio")

    assert (await category_tools.update_category(None, category_id, new_name="Ufficio"))["success"]
    put = backend.calls("PUT", "/categories/")[-1]
    assert put["path"] == f"/categories/id/{category_id}"
    assert put["json"] == {"name": "Ufficio", "description": "Ufficio"}

    assert (await category_tools.update_category(None, category_id, new_description="Lavoro d'ufficio"))["success"]
    assert backend.categories[category_id] == {**backend.categories[category_id],
                                               "name": "Ufficio", "description": "Lavoro d'ufficio"}

    assert (await category_tools.update_category(None, category_id))["success"] is False
    with pytest.raises(ToolError, match="404"):
        await category_tools.update_category(None, 999, new_name="X")


async def test_create_category_rejects_duplicates_and_delete(backend):
    duplicate = await category_tools.create_category(None, name="generale")
    assert duplicate["success"] is False and duplicate["category_id"] == backend.general
    assert not backend.calls("POST", "/categories")

    created = await category_tools.create_category(None, name="Sport", description="Palestra")
    assert created["success"] is True and created["type"] == "category_created"
    category_id = created["category_id"]
    backend.add_task(USER_ID, category_id, "Corsa")

    assert await category_tools.delete_category(None, category_id) == {"success": True, "category_id": category_id}
    assert category_id not in backend.categories
    assert not any(t["category_id"] == category_id for t in backend.tasks.values())


# --------------------------------------------------------------------------- notes


async def test_update_note_position_and_color(backend):
    created = await note_tools.create_note(None, title="Latte", color="verde")
    note_id = created["note_id"]
    assert backend.notes[note_id]["color"] == "#4CAF50"

    result = await note_tools.update_note(None, note_id, position_x="120", position_y="80")
    assert result["updated_fields"] == ["position_x", "position_y"]
    assert (backend.notes[note_id]["position_x"], backend.notes[note_id]["position_y"]) == (120.0, 80.0)

    # a single coordinate keeps the other one; color names are mapped to the palette
    result = await note_tools.update_note(None, note_id, position_y="33", color="blu")
    assert result["updated_fields"] == ["color", "position_y"]
    assert (backend.notes[note_id]["position_x"], backend.notes[note_id]["position_y"]) == (120.0, 33.0)
    assert backend.notes[note_id]["color"] == "#2196F3"

    invalid = await note_tools.update_note(None, note_id, color="color of the sky")
    assert invalid["success"] is False
    assert (await note_tools.update_note(None, note_id))["success"] is False

    notes = await note_tools.get_notes(None)
    assert "user_id" not in notes["notes"][0]


# --------------------------------------------------------------------------- batch


async def test_add_multiple_tasks(backend):
    result = await meta_tools.add_multiple_tasks(None, tasks=[
        TaskItem(title="Spesa"),
        TaskItem(title="Dentista", category_name="Salute"),
        TaskItem(title=""),
    ])
    assert result["success"] is True
    assert [t["title"] for t in result["created_tasks"]] == ["Spesa"]
    assert [(f["index"], f["error"]) for f in result["failed_tasks"]] == [
        (1, "Category 'Salute' not found"),
        (2, "Missing required field: title"),
    ]

    auto = await meta_tools.add_multiple_tasks(None, auto_create_categories=True, tasks=[
        TaskItem(title="Dentista", category_name="Salute", end_time="2026-05-04 10:00:00"),
        TaskItem(title="Analisi", category_name="salute", priority="Alta"),
    ])
    assert auto["summary"]["tasks_created"] == 2
    assert auto["categories_created"] == ["Salute"]
    assert len([c for c in backend.categories.values() if c["name"] == "Salute"]) == 1


async def test_every_backend_call_is_made_as_the_user(backend):
    """The fake backend answers 401/403 unless API key and user token are right."""
    backend.add_task(USER_ID, backend.general, "Spesa")
    await task_tools.get_tasks(None)
    await category_tools.get_my_categories(None)
    assert backend.requests and all(r["method"] for r in backend.requests)
