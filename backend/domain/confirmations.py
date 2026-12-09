"""Confirm a whole day of waiting cohorts against one shared capacity snapshot.

A confirmation batch replans every cohort of the day that has no booked plan,
in cohort code order, against the live remaining seats. Accepted cohorts are
booked directly (new plan plus reservations in the same transaction) and the
seats are deducted before the next cohort is evaluated, so the resulting list
can always be fulfilled together. Rejected cohorts keep a structured reason
naming the slot that ran out of seats or the admission filters in the way.

Retrying the same day while nothing changed returns the stored list. A
booking, release or new registration in between bumps the day's capacity
revision, which supersedes the old list; the next call recomputes from the
latest seats without touching plans that are already booked.
"""

from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import revisions
from domain.catalog import lock_slots, slots_by_code
from domain.itinerary_search import plan_slots
from domain.pair_search import PairIndex, evaluate

_FULL_HOUSE = 48  # wild_cohorts.party_size upper bound, used to ignore capacity


def _waiting_cohorts(conn, day):
    return conn.execute(
        """SELECT c.* FROM wild_cohorts c
           WHERE c.session_day=%s
             AND NOT EXISTS (SELECT 1 FROM wild_plans p
                             WHERE p.cohort_code=c.code AND p.state='booked')
           ORDER BY c.code FOR UPDATE OF c""",
        (day,),
    ).fetchall()


def _locked_slots(conn, day):
    codes = [row["code"] for row in conn.execute(
        "SELECT code FROM wild_slots WHERE session_day=%s ORDER BY code", (day,))]
    if not codes:
        return []
    lock_slots(conn, codes)
    return slots_by_code(conn, codes)


def _book(conn, group, picks, summary, by_code, actor):
    plan_id = conn.execute(
        """INSERT INTO wild_plans(cohort_code,state,ranking,booked_by,booked_at)
           VALUES (%s,'booked',%s,%s,now()) RETURNING id""",
        (group["code"], Jsonb(summary), actor),
    ).fetchone()["id"]
    for position, (code, score) in enumerate(picks, start=1):
        conn.execute(
            """INSERT INTO wild_plan_slots(plan_id,slot_code,position,relevance)
               VALUES (%s,%s,%s,%s)""",
            (plan_id, code, position, score),
        )
        conn.execute(
            "INSERT INTO wild_reservations(plan_id,slot_code,headcount) VALUES (%s,%s,%s)",
            (plan_id, code, group["party_size"]),
        )
        by_code[code]["remaining"] -= group["party_size"]
    return plan_id


def _explain_pair(result, group, slots):
    if result["possible"] is not None:
        blockers = [
            {"code": slots[pos]["code"], "remaining": slots[pos]["remaining"],
             "needed": group["party_size"]}
            for pos in result["possible"][:2]
            if slots[pos]["remaining"] < group["party_size"]
        ]
        return {"type": "capacity", "slots": blockers}
    counts = result["filter_counts"]
    if counts:
        detail = "访问时段、年龄或无障碍条件内没有可行的两节组合"
    else:
        detail = "班次衔接或课程互异条件不满足两节连课"
    return {"type": "unschedulable", "filter_counts": counts, "detail": detail}


def _place_pair(conn, group, index, by_code, actor):
    result = evaluate(index, group)
    if result["fitting"] is not None:
        left_pos, right_pos, score, idle = result["fitting"]
        slots = index.slots
        picked = [slots[left_pos], slots[right_pos]]
        summary = {
            "source": "batch_confirm",
            "score": score,
            "themes": sorted({slot["theme"] for slot in picked}),
            "idle_after_travel": idle,
        }
        picks = [
            (picked[0]["code"], result["relevance"][left_pos]),
            (picked[1]["code"], result["relevance"][right_pos]),
        ]
        plan_id = _book(conn, group, picks, summary, by_code, actor)
        return "accepted", plan_id, None
    return "rejected", None, _explain_pair(result, group, index.slots)


def _place_generic(conn, group, slots, by_code, actor):
    path, summary = plan_slots(slots, group)
    if len(path) == group["lesson_count"]:
        plan_id = _book(
            conn, group,
            [(slot["code"], slot["relevance"]) for slot in path],
            {**summary, "source": "batch_confirm"}, by_code, actor,
        )
        return "accepted", plan_id, None
    unlimited = [{**slot, "remaining": _FULL_HOUSE} for slot in slots]
    full, _full_summary = plan_slots(unlimited, group)
    if len(full) == group["lesson_count"]:
        blockers = [
            {"code": slot["code"], "remaining": by_code[slot["code"]]["remaining"],
             "needed": group["party_size"]}
            for slot in full
            if by_code[slot["code"]]["remaining"] < group["party_size"]
        ]
        return "rejected", None, {"type": "capacity", "slots": blockers}
    if summary.get("search_limit"):
        return "rejected", None, {
            "type": "unschedulable",
            "filter_counts": summary.get("filter_counts", {}),
            "detail": f"候选班次超过 {summary['search_limit']} 个，请先缩小访问时段",
        }
    return "rejected", None, {
        "type": "unschedulable",
        "filter_counts": summary.get("filter_counts", {}),
        "detail": "访问时段、年龄、无障碍或转场条件内没有可行的连课组合",
    }


def _place(conn, group, index, slots, by_code, actor):
    if not slots:
        return "rejected", None, {
            "type": "unschedulable", "filter_counts": {}, "detail": "当天没有可用班次",
        }
    if group["lesson_count"] == 2:
        return _place_pair(conn, group, index, by_code, actor)
    return _place_generic(conn, group, slots, by_code, actor)


def confirm_day(conn, day, actor):
    # The revision row is a per-day mutex taken before cohorts and slots, the
    # same order used by book, release and cohort registration.
    revision = revisions.current(conn, day)
    cohorts = _waiting_cohorts(conn, day)
    slots = _locked_slots(conn, day)
    batch = conn.execute(
        """SELECT id,revision_after FROM wild_confirm_batches
           WHERE session_day=%s AND state='confirmed'""",
        (day,),
    ).fetchone()
    if batch and batch["revision_after"] == revision:
        return batch_view(conn, batch["id"]), True
    if batch:
        conn.execute(
            "UPDATE wild_confirm_batches SET state='superseded' WHERE id=%s", (batch["id"],),
        )
    by_code = {slot["code"]: slot for slot in slots}
    index = PairIndex(slots)
    entries = [
        (group["code"], *_place(conn, group, index, slots, by_code, actor))
        for group in cohorts
    ]
    revision_after = revisions.bump(conn, day)
    batch_id = conn.execute(
        """INSERT INTO wild_confirm_batches(session_day,revision_after,requested_by)
           VALUES (%s,%s,%s) RETURNING id""",
        (day, revision_after, actor),
    ).fetchone()["id"]
    for code, outcome, plan_id, blocked in entries:
        conn.execute(
            """INSERT INTO wild_confirm_entries(batch_id,cohort_code,outcome,plan_id,blocked)
               VALUES (%s,%s,%s,%s,%s)""",
            (batch_id, code, outcome, plan_id, Jsonb(blocked) if blocked else None),
        )
    return batch_view(conn, batch_id), False


def _plan_slots(conn, plan_ids):
    rows = conn.execute(
        """SELECT ps.plan_id,ps.position,ps.slot_code AS code,ps.relevance,
                  s.starts,s.ends,l.code AS lesson,l.title,l.venue,l.theme
           FROM wild_plan_slots ps
           JOIN wild_slots s ON s.code=ps.slot_code
           JOIN wild_lessons l ON l.code=s.lesson_code
           WHERE ps.plan_id = ANY(%s)
           ORDER BY ps.plan_id,ps.position""",
        (plan_ids,),
    ).fetchall()
    by_plan = {}
    for row in rows:
        by_plan.setdefault(row.pop("plan_id"), []).append(row)
    return by_plan


def batch_view(conn, batch_id):
    batch = conn.execute(
        """SELECT id,session_day,state,revision_after,requested_by,created_at
           FROM wild_confirm_batches WHERE id=%s""",
        (batch_id,),
    ).fetchone()
    if batch is None:
        raise DomainError(404, "未找到确认批次")
    rows = conn.execute(
        """SELECT e.cohort_code,e.outcome,e.plan_id,e.blocked,c.school,c.party_size
           FROM wild_confirm_entries e JOIN wild_cohorts c ON c.code=e.cohort_code
           WHERE e.batch_id=%s ORDER BY e.cohort_code""",
        (batch_id,),
    ).fetchall()
    slots_by_plan = _plan_slots(conn, [row["plan_id"] for row in rows if row["plan_id"]])
    entries = []
    accepted = 0
    for row in rows:
        entry = {
            "cohort": row["cohort_code"],
            "school": row["school"],
            "party_size": row["party_size"],
            "outcome": row["outcome"],
        }
        if row["outcome"] == "accepted":
            accepted += 1
            entry["plan_id"] = row["plan_id"]
            entry["slots"] = slots_by_plan.get(row["plan_id"], [])
        else:
            entry["blocked"] = row["blocked"]
        entries.append(entry)
    return {
        "batch_id": batch["id"],
        "day": batch["session_day"],
        "state": batch["state"],
        "revision_after": batch["revision_after"],
        "created_at": batch["created_at"],
        "summary": {
            "waiting": len(rows),
            "accepted": accepted,
            "rejected": len(rows) - accepted,
        },
        "entries": entries,
    }


def list_batches(conn, day):
    return conn.execute(
        """SELECT b.id,b.session_day,b.state,b.revision_after,b.created_at,
                  count(e.cohort_code) FILTER (WHERE e.outcome='accepted') AS accepted,
                  count(e.cohort_code) FILTER (WHERE e.outcome='rejected') AS rejected
           FROM wild_confirm_batches b
           LEFT JOIN wild_confirm_entries e ON e.batch_id=b.id
           WHERE (%s::date IS NULL OR b.session_day=%s)
           GROUP BY b.id ORDER BY b.id DESC LIMIT 100""",
        (day, day),
    ).fetchall()


def cohort_entry(conn, code):
    row = conn.execute(
        """SELECT e.batch_id,e.outcome,e.plan_id,e.blocked,
                  b.state AS batch_state,b.session_day,b.created_at
           FROM wild_confirm_entries e
           JOIN wild_confirm_batches b ON b.id=e.batch_id
           WHERE e.cohort_code=%s ORDER BY e.batch_id DESC LIMIT 1""",
        (code,),
    ).fetchone()
    if row is None:
        raise DomainError(404, "该团体不在任何确认批次中")
    result = {
        "cohort": code,
        "batch_id": row["batch_id"],
        "batch_state": row["batch_state"],
        "day": row["session_day"],
        "outcome": row["outcome"],
    }
    if row["outcome"] == "accepted":
        result["plan_id"] = row["plan_id"]
        result["slots"] = _plan_slots(conn, [row["plan_id"]]).get(row["plan_id"], [])
    else:
        result["blocked"] = row["blocked"]
    return result
