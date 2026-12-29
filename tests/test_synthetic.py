"""Checks for isolated random streams, common visibility and physical units."""

from collections import Counter
import json
import random
import unittest

from astrofollow.engine import simulate
from astrofollow.schema import digest, validate
from astrofollow.synthetic import generate


MINUTE = 60_000


class SyntheticTests(unittest.TestCase):
    def test_deterministic_json_and_no_global_random_state_change(self):
        state = random.getstate()
        first = generate()
        second = generate(seed=8)
        self.assertEqual(random.getstate(), state)
        self.assertEqual(first, generate())
        self.assertEqual(json.loads(json.dumps(first, allow_nan=False)), first)
        self.assertNotEqual(first["requests"], second["requests"])
        self.assertNotEqual(first["stations"], second["stations"])
        self.assertNotEqual(first["links"], second["links"])

    def test_nested_fleets_and_fixed_workload(self):
        prior = None
        for multiple in (1, 3, 9):
            n = 14 * multiple
            scene = generate(satellites=n)
            validate(scene)
            fleet = scene["satellites"]
            roles = Counter(craft["role"] for craft in fleet.values())
            self.assertEqual(roles, dict(A=12*multiple, B=multiple, C=multiple))
            self.assertEqual(len(scene["links"]), 4*n)
            if prior:
                for sid, craft in prior["satellites"].items():
                    self.assertEqual(fleet[sid], craft)
                self.assertEqual(prior["stations"], scene["stations"])
                self.assertEqual(prior["links"], scene["links"][:len(prior["links"])])
                for old, new in zip(prior["requests"], scene["requests"]):
                    for key in old.keys() - {"visibility", "teams"}:
                        self.assertEqual(old[key], new[key])
            prior = scene

    def test_no_future_count_in_decision_handle(self):
        # Appending future alerts must not change a decision at time zero.
        class Snapshot(Exception):
            pass

        def initial(scene):
            def stop(view):
                raise Snapshot(view)
            with self.assertRaises(Snapshot) as caught:
                simulate(scene, stop)
            return caught.exception.args[0]

        a, b = generate(requests=1), generate(requests=99)
        self.assertEqual(a["run_id"], b["run_id"])
        self.assertNotEqual(digest(a), digest(b))
        self.assertEqual(a["requests"][0], b["requests"][0])
        x, y = initial(a), initial(b)
        self.assertEqual(x, y)
        self.assertEqual(x["now_ms"], 0)
        self.assertNotIn("metadata", x)

    def test_visibility_fits_every_visit_before_resources_are_shared(self):
        for seed in (0, 7, 123):
            scene = generate(seed, 42, 42)
            alerts = scene["requests"]
            self.assertGreaterEqual(len({r["source_class"] for r in alerts}), 6)
            self.assertEqual({len(r["teams"][0]) for r in alerts}, {1, 3})
            self.assertTrue(any(r["visits"] > 1 for r in alerts))
            for r in alerts:
                self.assertLess(r["release_ms"], 300*MINUTE)
                self.assertLessEqual(r["close_ms"], 360*MINUTE)
                self.assertLessEqual(r["close_ms"]+r["ttl_ms"], scene["horizon_ms"])
                self.assertLessEqual(len(r["teams"]), 3)
                for team in r["teams"]:
                    prior = r["release_ms"]
                    for j in range(r["visits"]):
                        windows = [r["visibility"][s][j] for s in team]
                        start = max(prior, max(left for left, _ in windows))
                        end = start + r["exposure_ms"]
                        self.assertLessEqual(end, min(right for _, right in windows))
                        self.assertLessEqual(end, r["close_ms"])
                        prior = end + r["gap_ms"]

    def test_stations_and_lighting(self):
        scene = generate()
        horizon = scene["horizon_ms"]
        self.assertEqual(420*MINUTE, horizon)
        for s in scene["stations"].values():
            self.assertEqual(sum(b-a for a, b in s["reserved"]), horizon//2)
        for sat in scene["satellites"].values():
            lit = sum(b-a for a, b in sat["sunlit"])
            self.assertTrue(0 < lit < horizon)
        self.assertTrue(all(link["windows"] for link in scene["links"]))

    def test_small_sizes_and_bad_arguments(self):
        self.assertEqual(generate(requests=0)["requests"], [])
        for n in (1, 2, 3):
            scene = generate(satellites=n, requests=2)
            self.assertEqual(len(scene["requests"][1]["teams"][0]), n)
        for bad in (dict(seed=True), dict(seed="7"), dict(satellites=0),
                    dict(requests=-1), dict(requests=2.5), dict(seed=2**53)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                generate(**bad)


if __name__ == "__main__":
    unittest.main()
