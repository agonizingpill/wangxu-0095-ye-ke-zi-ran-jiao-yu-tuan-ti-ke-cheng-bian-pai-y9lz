"""Evaluate two-lesson combinations for every waiting cohort of one day.

Joint confirmation replans each waiting cohort against the same slot catalog,
so pair feasibility (distinct lessons, timing, transitions) is precomputed
once per day and only eligibility and scoring run per cohort. Selection and
tie-breaking mirror domain.itinerary_search.plan_slots for two-lesson plans.
"""

from domain.itinerary_search import transition_minutes
from domain.relevance import failure_reasons, relevance


class PairIndex:
    """Time-feasible slot pairs of one day, shared across cohort evaluations."""

    def __init__(self, slots):
        self.slots = sorted(slots, key=lambda slot: (slot["starts"], slot["code"]))
        self.pairs = []
        for left_pos, left in enumerate(self.slots):
            for right_pos in range(left_pos + 1, len(self.slots)):
                right = self.slots[right_pos]
                if left["lesson_code"] == right["lesson_code"]:
                    continue
                idle = right["starts"] - left["ends"] - transition_minutes(left, right)
                if idle < 0:
                    continue
                self.pairs.append((
                    left_pos,
                    right_pos,
                    idle,
                    len({left["theme"], right["theme"]}),
                    (left["starts"], right["starts"]),
                    (left["code"], right["code"]),
                ))


def evaluate(index, group):
    """Score every pair for one cohort against the slots' current remaining seats.

    Returns the best pair that fits the whole party, the best pair when
    capacity is ignored (used to explain a rejection), and the counts of
    non-capacity admission failures.
    """
    slots = index.slots
    relevance_of = [0.0] * len(slots)
    fits = [False] * len(slots)
    possible = [False] * len(slots)
    filter_counts = {}
    for pos, slot in enumerate(slots):
        failures = failure_reasons(slot, group)
        hard = [reason for reason in failures if reason != "capacity"]
        for reason in hard:
            filter_counts[reason] = filter_counts.get(reason, 0) + 1
        if hard:
            continue
        possible[pos] = True
        relevance_of[pos] = relevance(slot, group)
        if not failures:
            fits[pos] = True
    fitting = fitting_key = None
    open_pair = open_key = None
    for left_pos, right_pos, idle, theme_count, starts_key, codes_key in index.pairs:
        if not (possible[left_pos] and possible[right_pos]):
            continue
        score = round(
            relevance_of[left_pos] + relevance_of[right_pos] + 5 * theme_count - .035 * idle, 3,
        )
        key = (-score, starts_key, codes_key)
        if open_key is None or key < open_key:
            open_key = key
            open_pair = (left_pos, right_pos, score, idle)
        if fits[left_pos] and fits[right_pos] and (fitting_key is None or key < fitting_key):
            fitting_key = key
            fitting = (left_pos, right_pos, score, idle)
    return {
        "fitting": fitting,
        "possible": open_pair,
        "filter_counts": filter_counts,
        "relevance": relevance_of,
    }
