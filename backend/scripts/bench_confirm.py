"""Time the joint confirmation pass: 300 waiting cohorts, 100 slots, one day.

Builds a synthetic Sunday program, runs confirm_day, checks that the list can
be fulfilled together and that a retry reuses it, then removes the synthetic
data again (unless --keep is given). The confirmation pass itself must stay
under three seconds.

    python -m scripts.bench_confirm [--keep]
"""

import argparse
import time
from datetime import date

from core.bootstrap import migrate
from core.db import transaction
from domain.confirmations import confirm_day

DAY = date(2026, 12, 13)
LESSONS = (
    ("BL1", "池岸观察", "pond", "water", ["water", "plants"], 8, 12, True),
    ("BL2", "池中微栖地", "pond", "water", ["water"], 8, 13, True),
    ("BL3", "种子拓印", "lab", "plants", ["plants"], 7, 11, True),
    ("BL4", "树皮触迹", "grove", "habitat", ["plants", "animals"], 8, 11, False),
    ("BL5", "水样计数", "lab", "water", ["water", "fieldwork"], 10, 14, True),
    ("BL6", "山脊样方", "ridge", "habitat", ["fieldwork"], 8, 13, False),
    ("BL7", "林下植物", "grove", "plants", ["plants", "animals"], 6, 10, True),
    ("BL8", "滩涂寻踪", "pond", "habitat", ["animals", "fieldwork"], 9, 13, True),
)
TAG_SETS = (
    ["water"], ["water", "plants"], ["plants"],
    ["animals", "fieldwork"], ["water", "fieldwork"], ["plants", "animals"],
)
SIZES = (10, 14, 16, 16, 20, 26)


def install(conn):
    for code, title, venue, theme, tags, age_min, age_max, step_free in LESSONS:
        conn.execute(
            """INSERT INTO wild_lessons(code,title,venue,theme,interest_tags,age_min,age_max,step_free)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (code, title, venue, theme, tags, age_min, age_max, step_free),
        )
    for n in range(100):
        starts = 480 + (n // 8) * 42 + (n % 8) * 4
        conn.execute(
            """INSERT INTO wild_slots(code,lesson_code,session_day,starts,ends,capacity,open)
               VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (f"BS{n:03d}", LESSONS[n % 8][0], DAY, starts, starts + 35,
             (16, 20, 24, 26, 32, 48)[n % 6], n % 11 != 0),
        )
    for n in range(300):
        arrival = 480 + (n % 9) * 30
        youngest = 7 + n % 4
        conn.execute(
            """INSERT INTO wild_cohorts(code,school,session_day,party_size,youngest,oldest,
                       arrival_minute,departure_minute,step_free,interest_tags,lesson_count)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,2) ON CONFLICT DO NOTHING""",
            (f"B{n:04d}", f"演练学校{n:03d}", DAY, SIZES[n % 6], youngest, youngest + 2,
             arrival, arrival + 240, n % 4 != 0, TAG_SETS[n % 6]),
        )


def verify(conn):
    overbooked = conn.execute(
        """SELECT r.slot_code,sum(r.headcount) AS used,s.capacity
           FROM wild_reservations r JOIN wild_slots s ON s.code=r.slot_code
           WHERE r.released_at IS NULL AND s.session_day=%s
           GROUP BY r.slot_code,s.capacity
           HAVING sum(r.headcount) > s.capacity""",
        (DAY,),
    ).fetchall()
    assert not overbooked, f"班次超售: {overbooked}"
    repeated = conn.execute(
        """SELECT ps.plan_id FROM wild_plan_slots ps
           JOIN wild_slots s ON s.code=ps.slot_code
           JOIN wild_plans p ON p.id=ps.plan_id
           WHERE p.cohort_code LIKE 'B%' AND p.state='booked'
           GROUP BY ps.plan_id HAVING count(DISTINCT s.lesson_code) <> count(*)"""
    ).fetchall()
    assert not repeated, f"课单课程重复: {repeated}"
    reservations = conn.execute(
        "SELECT count(*) AS n FROM wild_reservations WHERE released_at IS NULL"
    ).fetchone()["n"]
    return reservations


def cleanup(conn):
    conn.execute(
        """DELETE FROM wild_confirm_entries WHERE batch_id IN
               (SELECT id FROM wild_confirm_batches WHERE session_day=%s)""",
        (DAY,),
    )
    conn.execute("DELETE FROM wild_confirm_batches WHERE session_day=%s", (DAY,))
    conn.execute(
        """DELETE FROM wild_reservations WHERE plan_id IN
               (SELECT id FROM wild_plans WHERE cohort_code LIKE 'B____')"""
    )
    conn.execute(
        """DELETE FROM wild_plan_slots WHERE plan_id IN
               (SELECT id FROM wild_plans WHERE cohort_code LIKE 'B____')"""
    )
    conn.execute("DELETE FROM wild_plans WHERE cohort_code LIKE 'B____'")
    conn.execute("DELETE FROM wild_cohorts WHERE code LIKE 'B____'")
    conn.execute("DELETE FROM wild_slots WHERE code LIKE 'BS%'")
    conn.execute("DELETE FROM wild_lessons WHERE code LIKE 'BL_'")
    conn.execute("DELETE FROM wild_capacity_revisions WHERE session_day=%s", (DAY,))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="保留演练数据")
    args = parser.parse_args()
    migrate()
    with transaction() as conn:
        install(conn)
    with transaction() as conn:
        started = time.perf_counter()
        view, reused = confirm_day(conn, DAY, None)
        elapsed = time.perf_counter() - started
    assert not reused
    summary = view["summary"]
    print(
        f"批次 {view['batch_id']}: 候团 {summary['waiting']}，"
        f"接 {summary['accepted']}，拒 {summary['rejected']}，耗时 {elapsed:.3f}s"
    )
    assert elapsed < 3.0, f"确认耗时 {elapsed:.3f}s 超过 3 秒"
    with transaction() as conn:
        retry, reused = confirm_day(conn, DAY, None)
    assert reused and retry["batch_id"] == view["batch_id"], "同批重试必须沿用原名单"
    with transaction() as conn:
        reservations = verify(conn)
    print(f"联合校验通过：{reservations} 条占位无超售、课程互异；重试沿用原名单")
    with transaction() as conn:
        if args.keep:
            print("演练数据已保留（--keep）")
        else:
            cleanup(conn)
            print("演练数据已清理")


if __name__ == "__main__":
    main()
