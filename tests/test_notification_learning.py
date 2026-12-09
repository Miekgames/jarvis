"""2.0: notifications learn what matters -- only from what the owner did one by one, never
for critical or time-sensitive ones, never above normal, and always undoable."""
from __future__ import annotations

from datetime import timedelta

from backend.core.notifications import NotificationService, kind_of
from backend.core.util import new_id, utcnow


async def _history(db, source, title, answers, priority="normal"):
    """Past notifications of one kind, a day or more old, dealt with as `answers` says:
    read, dismissed (unread), snoozed, swept (mark all read), or ignored."""
    for n, answer in enumerate(answers):
        ts = (utcnow() - timedelta(days=1, hours=n)).isoformat()
        read = answer in ("read", "dismissed", "swept")
        await db.execute(
            "INSERT INTO notifications (id, ts, priority, title, body, source, read, dismissed, kind, answered)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (new_id("ntf"), ts, priority, f"{title}: item {n}", "", source, int(read),
             int(answer == "dismissed"), kind_of(source, f"{title}: item {n}"),
             answer if answer in ("read", "dismissed", "snoozed") else ""))


def test_a_kind_ignores_the_particulars():
    assert kind_of("tasks", "Task finished: build the site") == kind_of("tasks", "Task finished: tidy Downloads")
    assert kind_of("system", "Disk 94% full") == kind_of("system", "Disk 97% full") == "system:disk full"
    assert kind_of("tasks", "Task failed: x") != kind_of("tasks", "Task finished: x")


async def test_always_dismissed_unread_comes_in_quieter_and_says_why(db, settings_store):
    service = NotificationService(db, settings_store)
    await _history(db, "tasks", "Task finished", ["dismissed"] * 5 + ["ignored"] * 2)
    made = await service.create("Task finished: tidy Downloads", source="tasks")
    assert made["priority"] == "low" and made["asked_priority"] == "normal"
    learned = await service.learned_all()
    assert [k["what"] for k in learned] == ["task finished"]
    assert "without reading them" in learned[0]["why"]


async def test_always_read_low_ones_come_in_at_normal_but_never_higher(db, settings_store):
    service = NotificationService(db, settings_store)
    await _history(db, "feeds", "New post", ["read"] * 6 + ["snoozed"], priority="low")
    assert (await service.create("New post: something", priority="low", source="feeds"))["priority"] == "normal"
    assert (await service.create("New post: other", priority="normal", source="feeds"))["priority"] == "normal"


async def test_sweeps_and_too_few_teach_nothing(db, settings_store):
    service = NotificationService(db, settings_store)
    await _history(db, "system", "Update ready", ["swept"] * 9)              # "mark all read": no signal
    await _history(db, "agents", "Agent done", ["dismissed"] * 5)            # only five
    assert (await service.create("Update ready: v2", source="system"))["priority"] == "normal"
    assert (await service.create("Agent done: x", source="agents"))["priority"] == "normal"
    assert await service.learned_all() == []


async def test_critical_and_time_sensitive_are_never_changed(db, settings_store):
    service = NotificationService(db, settings_store)
    await _history(db, "reminders", "Reminder", ["dismissed"] * 8)
    await _history(db, "tasks", "Build broke", ["dismissed"] * 8, priority="critical")
    assert (await service.create("Reminder: stretch", source="reminders"))["priority"] == "normal"
    assert (await service.create("Build broke: main", priority="critical", source="tasks"))["priority"] == "critical"


async def test_forgetting_and_switching_off(db, settings_store):
    service = NotificationService(db, settings_store)
    await _history(db, "tasks", "Task finished", ["dismissed"] * 8)
    kind = kind_of("tasks", "Task finished: x")
    await service.forget_learned(kind)
    assert (await service.create("Task finished: y", source="tasks"))["priority"] == "normal"

    await _history(db, "agents", "Agent done", ["dismissed"] * 8)
    await settings_store.patch("notifications", {"learn": False})
    assert (await service.create("Agent done: z", source="agents"))["priority"] == "normal"


async def test_how_each_was_answered_is_recorded(db, settings_store):
    service = NotificationService(db, settings_store)
    a = await service.create("A thing", source="x")
    b = await service.create("B thing", source="x")
    c = await service.create("C thing", source="x")
    await service.dismiss(a["id"])
    await service.mark_read(b["id"])
    await service.dismiss(b["id"])                                           # read first: stays "read"
    await service.mark_all_read()
    assert (await service.get(a["id"]))["answered"] == "dismissed"
    assert (await service.get(b["id"]))["answered"] == "read"
    assert (await service.get(c["id"]))["answered"] == ""
