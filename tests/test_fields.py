"""Independent checks of wide-field coverage, cadence and stable attribution."""

from copy import deepcopy
import json
import math
from random import Random
import unittest

from astrofollow import extensions
from astrofollow.extensions.fields import evaluate, validate


def target(name="T", **changes):
    return dict(dict(id=name, ra_deg=0, dec_deg=0, release_ms=0, close_ms=500,
                     visits=1, gap_ms=0, min_exposure_ms=20), **changes)


def pointing(name="A", ra=0, dec=0, release=0):
    return dict(id=name, ra_deg=ra, dec_deg=dec, release_ms=release, close_ms=500)


def config(*targets, radii=None):
    return dict(pointings={"A": 3} if radii is None else radii, targets=list(targets))


def exposure(name, start, end):
    return dict(request=name, kind="expose", start_ms=start, end_ms=end, team=["S1", "S2"])


def finished(event, name, start, end, delivered=True, on_time=True):
    return dict(exposure(name, start, end), event=event, delivered=delivered, on_time=on_time)


class FieldContractTests(unittest.TestCase):
    def test_strict_target_contract(self):
        scene = dict(horizon_ms=500, requests=[pointing()])
        invalid = [None, {}, config(), dict(config(target()), extra=1), dict(targets=[target()]),
                   dict(pointings={"A": 3}, targets={}), config(None),
                   config(target(), target()), config(target(extra=2))]
        for key in target():
            row = target()
            del row[key]
            invalid.append(config(row))
        for key, values in {
            "id": ["", "two words", True],
            "ra_deg": [-1, 360, float("nan"), True],
            "dec_deg": [-90.1, 90.1, float("inf")],
            "release_ms": [0.5, False, -1, 500],
            "close_ms": [0, 501],
            "min_exposure_ms": [0, -1, 3.5],
            "visits": [0, 1.5, True],
            "gap_ms": [-1, 2**53],
        }.items():
            invalid.extend(config(target(**{key: v})) for v in values)
        for item in invalid:
            with self.subTest(config=item), self.assertRaises(ValueError):
                validate(item, scene)

    def test_unreachable_targets_stay_in_the_denominator(self):
        cfg = config(target("north", dec_deg=90), target("south", dec_deg=-90),
                     target("short", min_exposure_ms=501, visits=3))
        validate(cfg, dict(horizon_ms=500, requests=[pointing()]))
        out = evaluate(cfg, {"A": pointing()}, [finished(1, "A", 0, 500)], 500, None)
        self.assertEqual(out["summary"]["requested_visits"], 5)
        self.assertEqual(out["summary"]["observed_visits"], 0)
        self.assertTrue(all(t["next_eligible_ms"] is None for t in out["targets"]))


class FieldEvaluationTests(unittest.TestCase):
    def test_spherical_boundary_wrap_and_pole(self):
        requests = {"A": pointing(ra=359), "B": pointing("B", 0, 89)}
        cfg = config(target("seam", ra_deg=1), target("edge", ra_deg=2),
                     target("outside", ra_deg=2.0001), target("pole", ra_deg=180, dec_deg=89),
                     radii={"A": 3, "B": 2})
        offers = [exposure("B", 0, 20), exposure("A", 0, 20)]
        out = evaluate(cfg, requests, [], 0, offers)
        self.assertEqual(offers[0]["fields"], dict(radius_deg=2, targets=["pole"]))
        self.assertEqual(offers[1]["fields"], dict(radius_deg=3, targets=["edge", "seam"]))
        self.assertEqual(out["credits"], [])
        self.assertEqual(out["summary"]["observed_visits"], 0)

    def test_release_filter_covers_future_targets_pointings_and_actions(self):
        base = config(target("present", visits=2))
        extra = config(target("future", release_ms=150), *base["targets"], radii={"A": 3, "B": 4})
        requests = {"A": pointing(), "B": pointing("B", release=150), "X": pointing("X")}
        offers = [exposure("A", 150, 175), exposure("B", 150, 175), exposure("X", 150, 175),
                  dict(kind="process", request="A"), dict(kind="transmit", request="A")]
        baseline, extended = deepcopy(offers), deepcopy(offers)
        prior = [finished(1, "A", 100, 140)]
        history = prior + [finished(2, "B", 150, 175)]
        original = deepcopy((extra, requests, history))
        a = evaluate(base, requests, prior, 140, baseline)
        b = evaluate(extra, requests, history, 140, extended)
        self.assertEqual((a, baseline), (b, extended))
        self.assertEqual(b["pointings"], {"A": 3})
        self.assertEqual(extended[0]["fields"]["targets"], ["present"])
        self.assertEqual(extended[1:], offers[1:])
        self.assertNotIn("future", json.dumps(b))
        at_release = evaluate(extra, requests, history, 150, offers)
        self.assertEqual(at_release["pointings"], {"A": 3, "B": 4})
        self.assertEqual(at_release["summary"]["targets"], 2)
        self.assertEqual(at_release["summary"]["observed_visits"], 1)
        for offer in offers[:2]:
            self.assertEqual(offer["fields"]["targets"], ["future", "present"])
        self.assertEqual((extra, requests, history), original)

    def test_cadence_cap_and_attribution_are_independent_of_delivery(self):
        cfg = config(target("T", visits=2, gap_ms=10), target("U"), radii={"A": 1, "B": 1})
        requests = {"A": pointing(), "B": pointing("B")}
        events = [
            finished(9, "B", 100, 150),                    # both targets already full
            finished(2, "A", 50, 80, False, False),       # exactly end + gap
            finished(7, "B", 49, 79),                     # one millisecond too early
            finished(8, "B", 0, 40),                      # event number loses the tie
            finished(1, "B", 5, 40),                      # equal end, later start
            finished(4, "A", 0, 40, True, False),         # first even though delivered late
            finished(6, "B", 25, 55),                     # overlapping exposure
        ]
        result = evaluate(cfg, requests, events, 200, [])
        self.assertEqual(result["summary"], dict(
            targets=2, requested_visits=3, observed_visits=3, delivered_visits=2,
            on_time_visits=0, completed_targets=2, delivered_targets=1, on_time_targets=0))
        credited = [(c["target"], c["event"]) for c in result["credits"]]
        self.assertEqual(credited, [("T", 4), ("U", 4), ("T", 2)])
        self.assertEqual(result, evaluate(cfg, requests, reversed(events), 200, []))
        events[1].update(delivered=True, on_time=True)
        updated = evaluate(cfg, requests, events, 210, [])
        self.assertEqual([(c["target"], c["event"]) for c in updated["credits"]], credited)
        self.assertEqual(updated["summary"]["delivered_targets"], 2)
        self.assertEqual(updated["summary"]["on_time_visits"], 1)
        self.assertEqual(updated["summary"]["on_time_targets"], 0)
        self.assertEqual(json.loads(json.dumps(updated, allow_nan=False)), updated)

    def test_full_interval_minimum_duration_and_touching_visits(self):
        cfg = config(target(release_ms=100, close_ms=200, visits=4, min_exposure_ms=25))
        events = [finished(i, "A", a, b) for i, (a, b) in enumerate([
            (90, 125), (100, 113), (113, 125), (125, 150), (149, 174),
            (150, 175), (175, 200), (176, 201),
        ], 1)]
        out = evaluate(cfg, {"A": pointing()}, events, 210, None)
        self.assertEqual([c["event"] for c in out["credits"]], [4, 6, 7])
        self.assertEqual(out["targets"][0]["on_time"], 3)
        self.assertIsNone(out["targets"][0]["next_eligible_ms"])

    def test_one_joint_field_needs_every_product_and_counts_each_target_once(self):
        layers = {"fields": config(target("T"), target("U", ra_deg=2))}
        actions = [dict(exposure("A", 0, 100), event=1, visit=1)]
        products = [dict(request="A", visit=1, sat=s, deadline_ms=170, delivered_ms=t)
                    for s, t in (("S1", 120), ("S2", 170))]

        def progress(now):
            state = extensions.evaluate(layers, {"A": pointing()}, actions, products, now, [])
            summary = state["fields"]["summary"]
            return (summary["observed_visits"], summary["delivered_visits"],
                    summary["on_time_visits"])

        self.assertEqual(progress(99), (0, 0, 0))
        self.assertEqual(progress(100), (2, 0, 0))
        self.assertEqual(progress(120), (2, 0, 0))
        self.assertEqual(progress(170), (2, 2, 2))
        products[1]["delivered_ms"] = 171
        self.assertEqual(progress(171), (2, 2, 0))
        products[1]["delivered_ms"] = None
        self.assertEqual(progress(500), (2, 0, 0))

    def test_options_are_independent_and_respect_cadence(self):
        cfg = config(target(visits=2, gap_ms=40, close_ms=170))
        prior = [finished(1, "A", 50, 100)]
        requests = {"A": pointing()}
        options = {k: exposure("A", a, b) for k, a, b in [
            ("gap", 139, 159), ("brief", 140, 159), ("edge", 150, 170),
            ("late", 151, 171), ("ok", 140, 165),
        ]}
        out = evaluate(cfg, requests, prior, 110, options)
        expected = {"gap": [], "brief": [], "edge": ["T"], "late": [], "ok": ["T"]}
        self.assertEqual({k: v["fields"]["targets"] for k, v in options.items()}, expected)
        self.assertEqual(out["targets"][0]["next_eligible_ms"], 140)
        for now, next_time in [(145, 145), (150, 150), (151, None)]:
            row = evaluate(cfg, requests, prior, now, [])["targets"][0]
            self.assertEqual(row["next_eligible_ms"], next_time)

    def test_random_spherical_coverage_against_cartesian_dot_products(self):
        rng = Random(890)

        def xyz(row):
            a, d = math.radians(row["ra_deg"]), math.radians(row["dec_deg"])
            return math.cos(a)*math.cos(d), math.sin(a)*math.cos(d), math.sin(d)

        requests = {str(i): pointing(str(i), rng.uniform(0, 360), rng.uniform(-90, 90))
                    for i in range(14)}
        radii = {rid: rng.uniform(2, 90) for rid in requests}
        targets = [target(str(i), ra_deg=rng.uniform(0, 360), dec_deg=rng.uniform(-90, 90))
                   for i in range(120)]
        options = [exposure(rid, 0, 20) for rid in requests]
        evaluate(config(*targets, radii=radii), requests, [], 0, options)
        for option in options:
            rid = option["request"]
            center, threshold = xyz(requests[rid]), math.cos(math.radians(radii[rid]))
            expected = sorted(t["id"] for t in targets
                              if sum(x*y for x, y in zip(center, xyz(t))) >= threshold)
            self.assertEqual(option["fields"]["targets"], expected)


if __name__ == "__main__":
    unittest.main()
