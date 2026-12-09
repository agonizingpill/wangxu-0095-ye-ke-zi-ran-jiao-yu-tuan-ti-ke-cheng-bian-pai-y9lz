"""Per-day capacity revision used to detect changes between confirmation batches.

Every write that alters a day's remaining seats or waiting cohorts bumps the
day's revision: booking or releasing a plan, registering a cohort, and the
joint confirmation pass itself. All of those paths take the revision row
before touching cohorts, plans or slots, so the row doubles as a per-day
mutex that keeps a confirmation batch from interleaving with them.
"""


def bump(conn, day):
    return conn.execute(
        """INSERT INTO wild_capacity_revisions(session_day,revision) VALUES (%s,1)
           ON CONFLICT (session_day)
           DO UPDATE SET revision = wild_capacity_revisions.revision + 1
           RETURNING revision""",
        (day,),
    ).fetchone()["revision"]


def current(conn, day):
    conn.execute(
        """INSERT INTO wild_capacity_revisions(session_day,revision) VALUES (%s,0)
           ON CONFLICT (session_day) DO NOTHING""",
        (day,),
    )
    return conn.execute(
        "SELECT revision FROM wild_capacity_revisions WHERE session_day=%s FOR UPDATE",
        (day,),
    ).fetchone()["revision"]
