"""Sky, release process and role eligibility checks for synthetic requests."""

from copy import deepcopy
from importlib.util import find_spec
from itertools import combinations
import json
import math
from pathlib import Path
import random
from statistics import mean, pvariance
import unittest

from astrofollow.alerts import generate_alerts


ROLES = {"s2": "A", "s1": "A", "s4": "B", "s3": "A", "s5": "B"}


def population(**overrides):
    options = dict(source_class="test", count=8, release_ms=[100, 8000], window_ms=500,
                   exposure_ms=10, exposure_w=8, gap_ms=100, visits=2, volume_kb=4,
                   ttl_ms=300, roles=["A"])
    if "expected_count" in overrides:
        del options["count"]
    return dict(options, **overrides)


def alerts(*populations, roles=ROLES, seed=7):
    return generate_alerts(dict(seed=seed, horizon_ms=10_000, populations=list(populations)), roles)


class AlertTests(unittest.TestCase):
    def test_fixed_events_and_clipped_window_are_retained(self):
        p = population(sky=dict(ra_deg=345, dec_deg=-90), release_ms=[9999, 9999], priority=0)
        prior, state = deepcopy(p), random.getstate()
        rows = alerts(p)
        self.assertEqual(rows, alerts(p, roles=dict(reversed(ROLES.items()))))
        self.assertEqual((p, random.getstate()), (prior, state))
        self.assertEqual([r["id"] for r in rows], [f"P001-{i:06d}" for i in range(1, 9)])
        for row in rows:
            self.assertEqual((row["release_ms"], row["close_ms"]), (9999, 10000))
            self.assertEqual((row["ra_deg"], row["dec_deg"], row["priority"]), (345, -90, 0))
            self.assertNotIn("visibility", row)
            self.assertNotIn("roll_deg", row)
            self.assertEqual(row["teams"], [["s1"], ["s2"], ["s3"]])
        rows[0]["teams"][0].clear()
        self.assertEqual(rows[1]["teams"][0], ["s1"])

    def test_independent_population_and_parameter_streams(self):
        p = population(seed=-11, roles=["A", "B"], max_teams=2)
        q = population(roles=["B"])
        rows = alerts(p, q)
        self.assertEqual(rows, sorted(rows, key=lambda r: (r["release_ms"], r["id"])))
        self.assertEqual([r for r in rows if r["id"].startswith("P001")], alerts(p, seed=30))
        q_rows = [r for r in rows if r["id"].startswith("P002")]
        self.assertEqual(q_rows, alerts(dict(p, count=0), q))
        self.assertNotEqual(q_rows, alerts(dict(p, count=0), q, seed=30))
        for a, b in zip(alerts(p), alerts(dict(p, max_teams=4))):
            self.assertEqual(dict(a, teams=None), dict(b, teams=None))

    def test_isotropic_and_small_circular_fields(self):
        rows = alerts(population(count=8000))
        z = [math.sin(math.radians(r["dec_deg"])) for r in rows]
        self.assertAlmostEqual(mean(z), 0, delta=.03)
        self.assertAlmostEqual(mean(x*x for x in z), 1/3, delta=.02)
        self.assertAlmostEqual(mean(r["release_ms"] for r in rows), 4050, delta=120)
        for ra, dec in ((359.99, 4), (0, -90), (10, 90)):
            sky = dict(ra_deg=ra, dec_deg=dec, radius_deg=.1)
            rows = alerts(population(count=1500, sky=sky))
            fractions = []
            for r in rows:
                self.assertTrue(0 <= r["ra_deg"] < 360 and -90 <= r["dec_deg"] <= 90)
                lat, lat0 = math.radians(r["dec_deg"]), math.radians(dec)
                delta = math.radians(r["ra_deg"] - ra)
                h = (math.sin((lat - lat0)/2)**2
                     + math.cos(lat0)*math.cos(lat)*math.sin(delta/2)**2)
                fractions.append(h / math.sin(math.radians(.05))**2)
            self.assertLessEqual(max(fractions), 1 + 1e-10)
            self.assertAlmostEqual(mean(fractions), .5, delta=.04)

    def test_poisson_process_empty_and_coincident_arrivals(self):
        self.assertEqual(alerts(), [])
        self.assertEqual(alerts(population(expected_count=0)), [])
        p = population(expected_count=4.5, release_ms=[12, 13])
        runs = [alerts(p, seed=i) for i in range(600)]
        self.assertTrue(all(r["release_ms"] == 12 for run in runs for r in run))
        counts = list(map(len, runs))
        self.assertAlmostEqual(mean(counts), 4.5, delta=.4)
        self.assertAlmostEqual(pvariance(counts), 4.5, delta=.9)

    def test_repeated_roles_and_large_combination_sampling(self):
        rows = alerts(population(roles=["A", "B", "A"]))
        expected = [list(pair) + [sid] for pair in combinations(["s1", "s2", "s3"], 2)
                    for sid in ("s4", "s5")]
        self.assertEqual(rows[0]["teams"], expected)
        roles = {f"S{i}": "A" for i in range(100)}
        p = population(roles=["A"] * 50, count=1)
        with self.assertRaisesRegex(ValueError, "max_teams"):
            alerts(p, roles=roles)
        teams = alerts(dict(p, max_teams=8), roles=roles)[0]["teams"]
        self.assertEqual(len({tuple(t) for t in teams}), 8)
        self.assertTrue(all(len(t) == len(set(t)) == 50 for t in teams))

    def test_reject_invalid_configuration_even_with_zero_events(self):
        for change in (
            {"count": True}, {"seed": 1.2}, {"expected_count": 1}, {"count": 100001},
            {"visits": 0}, {"gap_ms": -1}, {"roles": []}, {"roles": ["B"] * 3},
            {"max_teams": 0}, {"release_ms": [20, 5]}, {"release_ms": [10000, 10000]},
            {"ttl_ms": 2**53 - 1}, {"window_ms": 0}, {"priority": float("nan")},
            {"sky": dict(ra_deg=360, dec_deg=0)}, {"sky": dict(ra_deg=0, dec_deg=91)},
            {"sky": dict(ra_deg=0, dec_deg=0, radius_deg=181)}, {"visibility": {}},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                alerts(dict(population(count=0), **change))
        with self.assertRaises(ValueError):
            alerts(population(expected_count=1, release_ms=[10, 10]))

    @unittest.skipUnless(all(find_spec(n) for n in ("sgp4", "astropy", "numpy")),
                         "optional geometry dependencies")
    def test_geometry_with_auto_roll(self):
        from astrofollow.geometry import prepare
        from astrofollow.schema import validate
        path = Path(__file__).resolve().parents[1] / "examples" / "orbit.json"
        template = json.loads(path.read_text(encoding="utf-8"))
        scene = template["scenario"]
        roles = {s: craft["role"] for s, craft in scene["satellites"].items()}
        p = population(count=1, roles=["optical", "infrared"])
        cfg = dict(seed=1, horizon_ms=scene["horizon_ms"], populations=[p])
        scene["requests"] = generate_alerts(cfg, roles)
        template["roll"] = dict(mode="solar", reference_sat="A")
        prepared = prepare(template)
        validate(prepared)
        row = prepared["requests"][0]
        self.assertEqual(set(row["visibility"]), {"A", "B"})
        self.assertIn("roll_deg", row)
        self.assertNotIn("roll_deg", scene["requests"][0])
