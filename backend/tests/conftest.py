import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("DATABASE_URL", "postgresql://wangxu@127.0.0.1:15432/wangxu_test")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/0")
os.environ.setdefault("PROJECT_ID", "wangxu-0095-test")
os.environ.setdefault("JWT_SECRET", "test-secret-key-with-at-least-32-chars")

import pytest
import psycopg
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from core.bootstrap import migrate
from core.config import DATABASE_URL
from core.db import transaction
from core.passwords import encode_password

DAY = "2026-12-20"
TABLES = (
    "audit_events,jobs,wild_confirm_entries,wild_confirm_batches,wild_reservations,"
    "wild_plan_slots,wild_plans,wild_cohorts,wild_slots,wild_lessons,"
    "wild_capacity_revisions,users"
)


@pytest.fixture(scope="session", autouse=True)
def _schema():
    migrate()


@pytest.fixture(autouse=True)
def _clean():
    with transaction() as conn:
        conn.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
    yield


@pytest.fixture()
def client():
    from main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def db():
    # Autocommit so rows are visible to the app's own connections at once.
    with psycopg.connect(DATABASE_URL, row_factory=dict_row, autocommit=True) as conn:
        yield conn


def auth(client, username, role):
    with transaction() as conn:
        conn.execute(
            "INSERT INTO users(username,password,role) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
            (username, encode_password(f"pw-{username}"), role),
        )
    response = client.post(
        "/auth/login", json={"username": username, "password": f"pw-{username}"}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def add_lesson(conn, code, venue, theme, tags, age_min=8, age_max=12, step_free=True):
    conn.execute(
        """INSERT INTO wild_lessons(code,title,venue,theme,interest_tags,age_min,age_max,step_free)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (code, f"课程{code}", venue, theme, list(tags), age_min, age_max, step_free),
    )


def add_slot(conn, code, lesson, starts, ends, capacity, day=DAY, open=True):
    conn.execute(
        """INSERT INTO wild_slots(code,lesson_code,session_day,starts,ends,capacity,open)
           VALUES (%s,%s,%s,%s,%s,%s,%s)""",
        (code, lesson, day, starts, ends, capacity, open),
    )


def add_cohort(
    conn, code, size=16, day=DAY, tags=("water", "plants"), lesson_count=2,
    arrival=480, departure=720, youngest=8, oldest=10, step_free=True,
):
    conn.execute(
        """INSERT INTO wild_cohorts(code,school,session_day,party_size,youngest,oldest,
                   arrival_minute,departure_minute,step_free,interest_tags,lesson_count)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (code, f"学校{code}", day, size, youngest, oldest, arrival, departure,
         step_free, list(tags), lesson_count),
    )


def three_school_scenario(conn):
    """Two 26-seat slots that only one 16-person school can take."""
    add_lesson(conn, "L1", "pond", "water", ["water", "plants"])
    add_lesson(conn, "L2", "lab", "plants", ["plants"], age_min=7, age_max=11)
    add_slot(conn, "S1", "L1", 540, 575, 26)
    add_slot(conn, "S2", "L2", 590, 630, 26)
    for code in ("SCH-A", "SCH-B", "SCH-C"):
        add_cohort(conn, code)


def confirm(client, day, headers):
    response = client.post("/confirmations", json={"day": day}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def entries_by_cohort(view):
    return {entry["cohort"]: entry for entry in view["entries"]}


def overbooked_slots(conn):
    return conn.execute(
        """SELECT r.slot_code,sum(r.headcount) AS used,s.capacity
           FROM wild_reservations r JOIN wild_slots s ON s.code=r.slot_code
           WHERE r.released_at IS NULL
           GROUP BY r.slot_code,s.capacity
           HAVING sum(r.headcount) > s.capacity"""
    ).fetchall()
