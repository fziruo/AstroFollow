"""Hand-computed examples for probability maps and delivery coverage."""

from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from astrofollow.extensions import gw


def sky(version, release, *pixels):
    return dict(id=version, release_ms=release,
                pixels=[dict(id=key, ra_deg=ra, dec_deg=0, probability=p)
                        for key, ra, p in pixels])


def fixture():
    requests = {
        "W": dict(id="W", ra_deg=359, dec_deg=0, release_ms=10),
        "E": dict(id="E", ra_deg=2, dec_deg=0, release_ms=15),
        "X": dict(id="X", ra_deg=180, dec_deg=0, release_ms=70),
        "OTHER": dict(id="OTHER", ra_deg=180, dec_deg=0, release_ms=0),
    }
    # W and E overlap on the zero meridian. The second map replaces
    # the grid and reuses the identifier a at a different position.
    maps = [
        sky("v1", 10, ("a", 358, .2), ("b", 0, .3), ("c", 3, .4), ("d", 180, .1)),
        sky("v2", 50, ("a", 180, .1), ("m", 0, .1), ("west", 359, .2), ("east", 3, .6)),
        sky("v3", 80, ("p", 358, .4), ("q", 0, .25), ("r", 3, .15), ("s", 180, .2)),
    ]
    return dict(pointings={"W": 2, "E": 2, "X": 1}, maps=maps), requests


def exposure(event, rid, end, delivered=False, on_time=False):
    return dict(kind="expose", request=rid, team=["A", "B"], start_ms=end-5,
                end_ms=end, event=event, delivered=delivered, on_time=on_time)


class GWValidationTests(unittest.TestCase):
    def test_config_and_release_guards(self):
        config, requests = fixture()
        scene = dict(requests=list(requests.values()), horizon_ms=100)
        self.assertIsNone(gw.validate(config, scene))
        for edit in (
            lambda c: c.update(extra=1),
            lambda c: c.update(maps=[]),
            lambda c: c.update(pointings={"MISSING": 1}),
            lambda c: c.update(pointings={"W": 0}),
            lambda c: c["maps"].reverse(),
            lambda c: c["maps"][0].update(release_ms=11),
            lambda c: c["maps"][1].update(release_ms=10),
            lambda c: c["maps"][1].update(release_ms=True),
            lambda c: c["maps"][2].update(release_ms=101),
            lambda c: c["maps"][1].update(id="v1"),
            lambda c: c["maps"][1].update(unknown=0),
            lambda c: c["maps"][0].update(pixels=[]),
            lambda c: c["maps"][0]["pixels"][0].update(id="b"),
            lambda c: c["maps"][0]["pixels"][0].update(ra_deg=360),
            lambda c: c["maps"][0]["pixels"][0].update(dec_deg=91),
            lambda c: c["maps"][0]["pixels"][0].update(probability=.19999),
            lambda c: c["maps"][0]["pixels"][0].update(probability=float("nan")),
            lambda c: c["maps"][0]["pixels"][0].update(probability=-.4),
            lambda c: c["maps"][0]["pixels"][0].update(probability=True),
            lambda c: c["maps"][0]["pixels"][0].update(density=.2),
        ):
            bad = deepcopy(config)
            edit(bad)
            with self.subTest(line=edit.__code__.co_firstlineno), self.assertRaises(ValueError):
                gw.validate(bad, scene)

    def test_normalization_tolerance_and_tiny_marginals(self):
        cfg, req = fixture()
        cfg["maps"] = [sky("v", 10, ("both", 0, 1), ("east", 3, 1e-20))]
        scene = dict(requests=list(req.values()), horizon_ms=100)
        gw.validate(cfg, scene)
        actions = [exposure(1, "W", 25), exposure(2, "E", 35)]
        report = gw.evaluate(cfg, req, actions, 40, [])
        self.assertEqual(report["exposures"][1]["marginal_probability"], 1e-20)
        cfg["maps"][0]["pixels"][1]["probability"] = 1e-10
        gw.validate(cfg, scene)
        self.assertEqual(gw.evaluate(cfg, req, actions, 40, [])["summary"]["covered_probability"], 1)


class GWCoverageTests(unittest.TestCase):
    def test_joint_delivery_revisit_online_and_replay(self):
        from astrofollow import audit, metrics, simulate, verify
        from astrofollow.exchange import parse, read

        examples = Path(__file__).resolve().parents[1] / "examples"
        scene = read(examples / "survey.json")
        maps = []
        for version, release, p, q in [("m", 0, .4, .6), ("n", 7000, .7, .3)]:
            row = sky(version, release, ("p", 15.5, p), ("q", 85, q))
            row["pixels"][0]["dec_deg"] = 40
            row["pixels"][1]["dec_deg"] = -12
            maps.append(row)
        scene["extensions"] = {"gw": dict(pointings={"BURST": 1, "WATCH": 1}, maps=maps)}
        replies = iter((examples / "first.jsonl").read_text(encoding="utf-8").splitlines())
        views = {}

        def decide(view):
            views[view["now_ms"]] = view["extensions"]["gw"]
            return parse(next(replies))

        result = simulate(scene, decide)
        self.assertEqual(views[0]["pointings"], {"BURST": 1})
        self.assertEqual(views[4000]["summary"]["covered_probability"], .4)
        self.assertEqual(views[7000]["summary"]["covered_probability"], .7)
        # BURST needs both products. One is still pending at 10 s.
        self.assertEqual(views[10000]["summary"]["delivered_probability"], 0)
        self.assertEqual(views[13000]["summary"]["delivered_probability"], .7)
        self.assertEqual(views[15000]["summary"]["delivered_probability"], 1)
        self.assertEqual(views[15000]["summary"]["on_time_probability"], .7)
        layer = result["extensions"]["gw"]
        # WATCH's second visit adds timely delivery despite zero new sky area.
        self.assertEqual(layer["exposures"][-1]["marginal_probability"], 0)
        self.assertEqual(layer["summary"]["on_time_probability"], 1)
        self.assertEqual(metrics(scene, result)["extensions"]["gw"], layer["summary"])
        self.assertTrue(verify(scene, result)["replay"])
        layer["updates"][1]["delta_probability"] = 0
        with self.assertRaisesRegex(ValueError, "extensions"):
            audit(scene, result)

    def test_release_filter_and_no_future_map_in_forecast(self):
        cfg, req = fixture()
        actions = [exposure(1, "W", 30)]
        options = [dict(kind="expose", request=rid, start_ms=55) for rid in req]
        before = deepcopy((cfg, req, actions, options))
        report = gw.evaluate(cfg, req, actions, 9, options)
        self.assertIsNone(report["map"])
        self.assertEqual(report["pointings"], {})
        self.assertEqual(report["updates"], [])
        self.assertEqual(report["exposures"], [])
        self.assertEqual((cfg, req, actions, options), before)
        report = gw.evaluate(cfg, req, actions, 10, options)
        self.assertEqual(report["map"], cfg["maps"][0])
        self.assertEqual(report["pointings"], {"W": 2})
        self.assertEqual(report["summary"]["exposures"], 0)
        self.assertEqual(options[0]["gw"], dict(map_id="v1", coverage_probability=.5,
                                                marginal_probability=.5))
        self.assertFalse(any("gw" in a for a in options[1:]))
        changed = deepcopy(cfg)
        changed["maps"][1:] = [sky("hidden", 40, ("hidden", 11, 1))]
        self.assertEqual(gw.evaluate(changed, req, actions, 10, []), report)
        report["map"]["pixels"].clear()
        self.assertEqual((cfg, req, actions), before[:3])

    def test_reproject_then_count_simultaneous_completion(self):
        cfg, req = fixture()
        actions = [exposure(1, "W", 20), exposure(2, "E", 50, True, True),
                   exposure(3, "OTHER", 55, True, True), exposure(4, "W", 65, True)]
        mid = gw.evaluate(cfg, req, actions, 50, [])
        self.assertEqual(mid["summary"]["exposures"], 2)
        self.assertEqual([r["map_id"] for r in mid["exposures"]], ["v1", "v2"])
        self.assertAlmostEqual(mid["updates"][1]["previous_probability"], .5)
        self.assertAlmostEqual(mid["updates"][1]["reprojected_probability"], .3)
        self.assertAlmostEqual(mid["updates"][1]["delta_probability"], -.2)
        self.assertAlmostEqual(mid["exposures"][1]["marginal_probability"], .6)
        self.assertAlmostEqual(mid["summary"]["covered_probability"], .9)
        self.assertAlmostEqual(mid["summary"]["delivered_probability"], .7)
        self.assertAlmostEqual(mid["summary"]["on_time_probability"], .7)
        final = gw.evaluate(cfg, req, list(reversed(actions)), 100, [])
        self.assertEqual(final["exposures"][:2], mid["exposures"])
        self.assertEqual(final["exposures"][-1]["marginal_probability"], 0)
        self.assertAlmostEqual(final["summary"]["covered_probability"], .8)
        self.assertAlmostEqual(final["summary"]["delivered_probability"], .8)
        self.assertAlmostEqual(final["summary"]["on_time_probability"], .4)
        gains = sum(a["marginal_probability"] for a in final["exposures"])
        revisions = sum(u["delta_probability"] for u in final["updates"])
        self.assertAlmostEqual(gains + revisions, final["summary"]["covered_probability"])
        self.assertEqual(json.loads(json.dumps(final, allow_nan=False)), final)

    def test_overlapping_options_see_the_same_snapshot_and_reuse_footprints(self):
        cfg, req = fixture()
        options = [dict(kind="expose", request=r) for r in ("E", "W", "E", "OTHER")]
        options.append(dict(kind="transmit", request="W"))
        with patch.object(gw, "inside", wraps=gw.inside) as inside:
            gw.evaluate(cfg, req, [], 25, options)
        self.assertLessEqual(inside.call_count, 2 * len(cfg["maps"][0]["pixels"]))
        self.assertEqual([a["request"] for a in options], ["E", "W", "E", "OTHER", "W"])
        self.assertAlmostEqual(options[0]["gw"]["marginal_probability"], .7)
        self.assertAlmostEqual(options[1]["gw"]["marginal_probability"], .5)
        self.assertEqual(options[0]["gw"], options[2]["gw"])
        self.assertNotIn("gw", options[3])
        self.assertNotIn("gw", options[4])
        gw.evaluate(cfg, req, [exposure(1, "W", 20)], 25, options)
        self.assertAlmostEqual(options[0]["gw"]["marginal_probability"], .4)
        self.assertEqual(options[1]["gw"]["marginal_probability"], 0)

    def test_completion_order_and_spherical_pole(self):
        cfg, req = fixture()
        cfg["maps"] = [sky("polar", 10, ("p", 180, 1))]
        cfg["maps"][0]["pixels"][0]["dec_deg"] = 89.5
        for key in ("W", "E"):
            req[key].update(ra_deg=0, dec_deg=89.5)
        actions = [exposure(2, "W", 20), exposure(1, "E", 20)]
        for first in (1, 2):
            rows = gw.evaluate(cfg, req, actions, 20, [])["exposures"]
            self.assertEqual(rows[0]["event"], first)
            self.assertEqual([r["marginal_probability"] for r in rows], [1, 0])
            actions[0]["start_ms"] = 14
