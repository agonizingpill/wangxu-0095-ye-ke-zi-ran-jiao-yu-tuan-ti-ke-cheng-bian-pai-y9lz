"""The batch pair search must select exactly what plan_slots selects."""

import random

from domain.itinerary_search import plan_slots
from domain.pair_search import PairIndex, evaluate

VENUES = ["pond", "lab", "grove", "ridge"]
THEMES = ["water", "plants", "habitat"]
TAGS = ["water", "plants", "animals", "fieldwork"]


def random_slots(rng, count):
    slots = []
    for pos in range(count):
        starts = rng.randrange(480, 1000, 5)
        age_min = rng.randrange(5, 13)
        slots.append({
            "code": f"S{pos:03d}",
            "lesson_code": f"L{rng.randrange(6)}",
            "venue": rng.choice(VENUES),
            "theme": rng.choice(THEMES),
            "starts": starts,
            "ends": starts + rng.choice([25, 30, 35, 40, 45]),
            "remaining": rng.choice([0, 5, 10, 16, 26, 48]),
            "open": rng.random() < 0.9,
            "age_min": age_min,
            "age_max": rng.randrange(age_min, 19),
            "step_free": rng.random() < 0.7,
            "interest_tags": rng.sample(TAGS, k=rng.randrange(1, 4)),
        })
    return slots


def random_group(rng):
    youngest = rng.randrange(5, 15)
    arrival = rng.randrange(420, 900, 5)
    return {
        "code": "GRP",
        "party_size": rng.randrange(3, 49),
        "youngest": youngest,
        "oldest": rng.randrange(youngest, 19),
        "arrival_minute": arrival,
        "departure_minute": rng.randrange(arrival + 45, 1441, 5),
        "step_free": rng.random() < 0.5,
        "interest_tags": rng.sample(TAGS, k=rng.randrange(1, 5)),
        "lesson_count": 2,
    }


def codes(pair, slots):
    return [slots[pos]["code"] for pos in pair[:2]]


def test_pair_search_matches_plan_slots():
    rng = random.Random(20261209)
    trials = fits = possibles = 0
    for _ in range(2000):
        slots = random_slots(rng, rng.randrange(2, 60))
        group = random_group(rng)
        index = PairIndex(slots)
        result = evaluate(index, group)

        path, summary = plan_slots(slots, group)
        if len(path) == 2:
            fits += 1
            assert result["fitting"] is not None
            assert codes(result["fitting"], index.slots) == [slot["code"] for slot in path]
            assert result["fitting"][2] == summary["score"]
            assert result["fitting"][3] == summary["idle_after_travel"]
        else:
            assert result["fitting"] is None

        unlimited = [{**slot, "remaining": 48} for slot in slots]
        open_path, _open_summary = plan_slots(unlimited, group)
        if len(open_path) == 2:
            possibles += 1
            assert result["possible"] is not None
            assert codes(result["possible"], index.slots) == [slot["code"] for slot in open_path]
        else:
            assert result["possible"] is None
        trials += 1
    assert trials == 2000
    assert fits > 200 and possibles > fits
