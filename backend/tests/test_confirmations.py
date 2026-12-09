"""Joint confirmation lists: fulfillment, idempotency, invalidation, read-back."""

from core.db import transaction
from core.queue_worker import perform_one
from conftest import (
    DAY, add_cohort, add_lesson, add_slot, auth, confirm, entries_by_cohort,
    overbooked_slots, three_school_scenario,
)


def test_three_schools_one_fulfillable_list(client, db):
    three_school_scenario(db)
    operator = auth(client, "op1", "operator")

    view = confirm(client, DAY, operator)
    assert view["reused"] is False
    assert view["summary"] == {"waiting": 3, "accepted": 1, "rejected": 2}
    entries = entries_by_cohort(view)

    accepted = entries["SCH-A"]
    assert accepted["outcome"] == "accepted"
    assert [slot["code"] for slot in accepted["slots"]] == ["S1", "S2"]
    assert len({slot["lesson"] for slot in accepted["slots"]}) == 2

    for code in ("SCH-B", "SCH-C"):
        blocked = entries[code]["blocked"]
        assert entries[code]["outcome"] == "rejected"
        assert blocked["type"] == "capacity"
        assert {slot["code"] for slot in blocked["slots"]} == {"S1", "S2"}
        assert all(
            slot["remaining"] == 10 and slot["needed"] == 16 for slot in blocked["slots"]
        )
    with transaction() as conn:
        assert overbooked_slots(conn) == []


def test_retry_reuses_list_without_double_booking(client, db):
    three_school_scenario(db)
    operator = auth(client, "op1", "operator")
    first = confirm(client, DAY, operator)

    again = confirm(client, DAY, operator)
    assert again["reused"] is True
    assert again["batch_id"] == first["batch_id"]
    assert again["entries"] == first["entries"]
    with transaction() as conn:
        reservations = conn.execute("SELECT count(*) AS n FROM wild_reservations").fetchone()
        plans = conn.execute("SELECT count(*) AS n FROM wild_plans").fetchone()
    assert reservations["n"] == 2
    assert plans["n"] == 1


def test_release_supersedes_old_list_and_keeps_booked_plans(client, db):
    three_school_scenario(db)
    operator = auth(client, "op1", "operator")
    admin = auth(client, "ad1", "admin")
    viewer = auth(client, "vw1", "viewer")
    first = confirm(client, DAY, operator)
    plan_id = entries_by_cohort(first)["SCH-A"]["plan_id"]

    release = client.post(
        f"/plans/{plan_id}/release", json={"reason": "禾苗小学接驳延期"}, headers=admin,
    )
    assert release.status_code == 200, release.text

    second = confirm(client, DAY, operator)
    assert second["reused"] is False
    assert second["batch_id"] != first["batch_id"]
    entries = entries_by_cohort(second)
    assert entries["SCH-A"]["outcome"] == "accepted"
    assert entries["SCH-A"]["plan_id"] != plan_id
    assert entries["SCH-B"]["outcome"] == "rejected"

    with transaction() as conn:
        old_plan = conn.execute(
            "SELECT state FROM wild_plans WHERE id=%s", (plan_id,),
        ).fetchone()
        active = conn.execute(
            "SELECT count(*) AS n FROM wild_reservations WHERE plan_id=%s AND released_at IS NULL",
            (plan_id,),
        ).fetchone()
        assert overbooked_slots(conn) == []
    assert old_plan["state"] == "released"
    assert active["n"] == 0

    old_batch = client.get(f"/confirmations/{first['batch_id']}", headers=viewer)
    assert old_batch.status_code == 200
    assert old_batch.json()["state"] == "superseded"
    assert {e["cohort"] for e in old_batch.json()["entries"]} == {"SCH-A", "SCH-B", "SCH-C"}
    batches = client.get(f"/confirmations?day={DAY}", headers=viewer).json()["batches"]
    assert [batch["state"] for batch in batches] == ["confirmed", "superseded"]


def test_new_registration_supersedes_old_list(client, db):
    three_school_scenario(db)
    operator = auth(client, "op1", "operator")
    first = confirm(client, DAY, operator)
    assert confirm(client, DAY, operator)["reused"] is True

    register = client.post("/cohorts", json={
        "code": "SCH-Z", "school": "晚到小学", "session_day": DAY, "party_size": 10,
        "youngest": 8, "oldest": 10, "arrival_minute": 480, "departure_minute": 720,
        "step_free": True, "interest_tags": ["water", "plants"], "lesson_count": 2,
    }, headers=operator)
    assert register.status_code == 201, register.text

    second = confirm(client, DAY, operator)
    assert second["reused"] is False
    assert second["batch_id"] != first["batch_id"]
    entries = entries_by_cohort(second)
    assert entries["SCH-Z"]["outcome"] == "accepted"
    assert [slot["code"] for slot in entries["SCH-Z"]["slots"]] == ["S1", "S2"]


def test_individual_booking_supersedes_old_list(client, db):
    three_school_scenario(db)
    operator = auth(client, "op1", "operator")
    admin = auth(client, "ad1", "admin")
    first = confirm(client, DAY, operator)

    add_cohort(db, "SCH-D", size=10)
    queued = client.post("/cohorts/SCH-D/plans", headers=operator)
    assert queued.status_code == 202, queued.text
    assert perform_one() is True
    with transaction() as conn:
        plan_id = conn.execute(
            "SELECT id FROM wild_plans WHERE cohort_code='SCH-D' AND state='review'"
        ).fetchone()["id"]
    booked = client.post(f"/plans/{plan_id}/book", headers=admin)
    assert booked.status_code == 200, booked.text

    second = confirm(client, DAY, operator)
    assert second["reused"] is False
    assert second["batch_id"] != first["batch_id"]
    entries = entries_by_cohort(second)
    assert set(entries) == {"SCH-B", "SCH-C"}
    assert all(entry["outcome"] == "rejected" for entry in entries.values())
    with transaction() as conn:
        booked_plans = conn.execute(
            "SELECT cohort_code FROM wild_plans WHERE state='booked' ORDER BY cohort_code"
        ).fetchall()
        assert [row["cohort_code"] for row in booked_plans] == ["SCH-A", "SCH-D"]
        assert overbooked_slots(conn) == []


def test_second_school_replanned_to_other_slots(client, db):
    add_lesson(db, "L1", "pond", "water", ["water", "plants"])
    add_lesson(db, "L2", "lab", "plants", ["plants"], age_min=7, age_max=11)
    add_lesson(db, "L3", "grove", "habitat", ["plants", "animals"], age_min=8, age_max=11)
    add_lesson(db, "L4", "lab", "plants", ["plants"], age_min=7, age_max=11)
    add_slot(db, "S1", "L1", 540, 575, 26)
    add_slot(db, "S2", "L2", 590, 630, 26)
    add_slot(db, "S3", "L3", 540, 575, 16)
    add_slot(db, "S4", "L4", 590, 630, 16)
    add_cohort(db, "SCH-A")
    add_cohort(db, "SCH-B")
    operator = auth(client, "op1", "operator")

    view = confirm(client, DAY, operator)
    assert view["summary"]["accepted"] == 2
    entries = entries_by_cohort(view)
    assert [slot["code"] for slot in entries["SCH-A"]["slots"]] == ["S1", "S2"]
    assert [slot["code"] for slot in entries["SCH-B"]["slots"]] == ["S3", "S4"]
    with transaction() as conn:
        assert overbooked_slots(conn) == []


def test_unschedulable_cohort_reports_filter_reasons(client, db):
    add_lesson(db, "L1", "pond", "water", ["water", "plants"])
    add_lesson(db, "L2", "lab", "plants", ["plants"], age_min=7, age_max=11)
    add_slot(db, "S1", "L1", 540, 575, 26)
    add_slot(db, "S2", "L2", 590, 630, 26)
    add_cohort(db, "SCH-N", arrival=480, departure=560)
    operator = auth(client, "op1", "operator")

    entries = entries_by_cohort(confirm(client, DAY, operator))
    blocked = entries["SCH-N"]["blocked"]
    assert blocked["type"] == "unschedulable"
    assert blocked["filter_counts"].get("outside_visit", 0) >= 1


def test_three_lesson_cohort_falls_back_to_exact_search(client, db):
    add_lesson(db, "L1", "pond", "water", ["water", "plants"])
    add_lesson(db, "L2", "lab", "plants", ["plants"], age_min=7, age_max=11)
    add_lesson(db, "L3", "grove", "habitat", ["plants", "animals"], age_min=8, age_max=11)
    add_slot(db, "S1", "L1", 540, 575, 26)
    add_slot(db, "S2", "L2", 615, 655, 26)
    add_slot(db, "S3", "L3", 690, 730, 26)
    add_cohort(db, "G3-A", lesson_count=3, departure=780)
    add_cohort(db, "G3-B", lesson_count=3, departure=780)
    operator = auth(client, "op1", "operator")

    entries = entries_by_cohort(confirm(client, DAY, operator))
    accepted = entries["G3-A"]
    assert accepted["outcome"] == "accepted"
    assert [slot["code"] for slot in accepted["slots"]] == ["S1", "S2", "S3"]
    assert len({slot["lesson"] for slot in accepted["slots"]}) == 3
    blocked = entries["G3-B"]["blocked"]
    assert blocked["type"] == "capacity"
    assert {slot["code"] for slot in blocked["slots"]} == {"S1", "S2", "S3"}


def test_review_plan_from_earlier_round_cannot_double_book(client, db):
    three_school_scenario(db)
    operator = auth(client, "op1", "operator")
    admin = auth(client, "ad1", "admin")
    queued = client.post("/cohorts/SCH-A/plans", headers=operator)
    assert queued.status_code == 202, queued.text
    assert perform_one() is True
    with transaction() as conn:
        review_plan = conn.execute(
            "SELECT id FROM wild_plans WHERE cohort_code='SCH-A' AND state='review'"
        ).fetchone()["id"]

    confirm(client, DAY, operator)
    attempt = client.post(f"/plans/{review_plan}/book", headers=admin)
    assert attempt.status_code == 409
    assert "已有生效课单" in attempt.json()["detail"]


def test_read_back_outcome_and_slots_per_cohort(client, db):
    three_school_scenario(db)
    operator = auth(client, "op1", "operator")
    viewer = auth(client, "vw1", "viewer")
    view = confirm(client, DAY, operator)

    accepted = client.get("/cohorts/SCH-A/confirmation", headers=viewer)
    assert accepted.status_code == 200
    assert accepted.json()["outcome"] == "accepted"
    assert [slot["code"] for slot in accepted.json()["slots"]] == ["S1", "S2"]
    assert accepted.json()["batch_id"] == view["batch_id"]

    rejected = client.get("/cohorts/SCH-B/confirmation", headers=viewer)
    assert rejected.json()["outcome"] == "rejected"
    assert rejected.json()["blocked"]["type"] == "capacity"

    missing = client.get("/cohorts/SCH-X/confirmation", headers=viewer)
    assert missing.status_code == 404

    detail = client.get(f"/confirmations/{view['batch_id']}", headers=viewer)
    assert detail.status_code == 200
    assert {entry["cohort"] for entry in detail.json()["entries"]} == {"SCH-A", "SCH-B", "SCH-C"}


def test_roles_and_authentication(client, db):
    three_school_scenario(db)
    viewer = auth(client, "vw1", "viewer")
    denied = client.post("/confirmations", json={"day": DAY}, headers=viewer)
    assert denied.status_code == 403
    anonymous = client.post("/confirmations", json={"day": DAY})
    assert anonymous.status_code == 401


def test_concurrent_confirms_share_one_list(db):
    import threading
    from datetime import date

    from domain.confirmations import confirm_day

    three_school_scenario(db)
    day = date(2026, 12, 20)
    results = []

    def worker():
        with transaction() as conn:
            view, reused = confirm_day(conn, day, None)
            results.append((view["batch_id"], reused))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(results) == 4
    assert {batch_id for batch_id, _ in results} == {results[0][0]}
    assert sum(1 for _, reused in results if not reused) == 1
    with transaction() as conn:
        assert overbooked_slots(conn) == []
        reservations = conn.execute("SELECT count(*) AS n FROM wild_reservations").fetchone()
        batches = conn.execute(
            "SELECT count(*) AS n FROM wild_confirm_batches WHERE state='confirmed'"
        ).fetchone()
    assert reservations["n"] == 2
    assert batches["n"] == 1
