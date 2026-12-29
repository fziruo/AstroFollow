"""Regression, causal disclosure and end-to-end checks for the optional sky models."""
from copy import deepcopy
from importlib.util import find_spec
from io import StringIO
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from astrofollow import audit, metrics, recorded, replay, simulate, validate, verify
from astrofollow.benchmark import check_suite
from astrofollow.exchange import exchange, parse, read
from astrofollow.schema import digest
from tests.test_exchange import cli

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "benchmarks" / "coverage-v1"


def fixture(scene, name):
    source = read(SUITE / (scene + ".json"))
    replies = (SUITE / (name + ".jsonl")).read_text(encoding="utf-8")
    return source, replies


def capture(layer, name):
    scene, replies = fixture(layer, name)
    out = StringIO()
    result = exchange(scene, StringIO(replies), out)
    views = {v["now_ms"]: v for v in map(parse, out.getvalue().splitlines())}
    return scene, views, result


def option(view, rid):
    return next(a for a in view["options"] if a["request"] == rid and a["kind"] == "expose")


class CoverageTests(unittest.TestCase):
    def test_point_source_golden_trace_without_extension(self):
        scene = read(ROOT / "examples" / "survey.json")
        replies = iter((ROOT / "examples" / "first.jsonl").read_text(encoding="utf8").splitlines())
        views = []

        def decide(view):
            self.assertNotIn("extensions", view)
            views.append(digest(view))
            return parse(next(replies))

        result = simulate(scene, decide)
        self.assertNotIn("extensions", result)
        self.assertNotIn("extensions", metrics(scene, result))
        # Frozen using the 0.3.0 standard-library implementation.
        self.assertEqual(digest(views), "46f8cece765e28308c4f852fb91042a39743216b09a1e5569305511555cde5b4")
        self.assertEqual(digest(result), "7e9c14c9c8dbfbb1946529f9432602d40897d6789d13d6bfc1789044dfd8b2ea")

    def test_two_exposures_can_satisfy_six_target_visits(self):
        scene, views, result = capture("fields", "revisit")
        self.assertEqual(option(views[0], "WEST")["fields"]["targets"], ["FLASH", "REPEAT", "VARIABLE"])
        self.assertNotIn("ALERT", json.dumps(views[4000]))
        self.assertEqual(option(views[4000], "EAST")["fields"]["targets"], ["TRANSIENT"])
        self.assertIn("ALERT", option(views[8500], "EAST")["fields"]["targets"])
        self.assertIn(10000, views)  # The cadence boundary has its own clock event.
        self.assertEqual(views[22000]["extensions"]["fields"]["summary"]["on_time_visits"], 3)
        self.assertEqual(len(result["products"]), 2)
        self.assertFalse(any("fields" in a for a in result["actions"]))
        stats = metrics(scene, result)
        self.assertEqual((stats["generated_kb"], stats["sent_kb"]), (8000, 8000))
        self.assertEqual(stats["extensions"]["fields"]["on_time_visits"], 6)
        self.assertEqual(result, replay(scene, recorded(result)))
        result["extensions"]["fields"]["credits"][0]["target"] = "BAD"
        with self.assertRaisesRegex(ValueError, "extensions"):
            audit(scene, result)

    def test_tight_revisit_rechecks_in_time_to_turn(self):
        scene, _ = fixture("fields", "revisit")
        config = scene["extensions"]["fields"]
        target = next(t for t in config["targets"] if t["id"] == "REPEAT")
        config["targets"] = [dict(target, close_ms=14000)]
        script = {0: ["obs/WEST/A"], 7500: ["obs/EAST/A"]}
        views = {}

        def answer(view):
            views[view["now_ms"]] = view
            return dict(run_id=view["run_id"], decision_id=view["decision_id"],
                        select=script.get(view["now_ms"], []))

        result = simulate(scene, answer)
        self.assertEqual(option(views[4000], "EAST")["fields"]["targets"], [])
        self.assertEqual(option(views[7500], "EAST")["start_ms"], 10000)
        self.assertEqual(result["extensions"]["fields"]["summary"]["observed_visits"], 2)
        self.assertTrue(verify(scene, result)["replay"])

    def test_map_revision_versus_new_exposure(self):
        scene, views, result = capture("gw", "east")
        self.assertNotIn("revision", json.dumps(views[4000]))
        self.assertAlmostEqual(option(views[4000], "EAST")["gw"]["marginal_probability"], .10)
        self.assertAlmostEqual(option(views[8000], "EAST")["gw"]["marginal_probability"], .55)
        revised = views[8000]["extensions"]["gw"]
        self.assertEqual(revised["map"]["id"], "revision")
        self.assertAlmostEqual(revised["updates"][-1]["delta_probability"], -.25)
        self.assertAlmostEqual(revised["summary"]["covered_probability"], .35)
        self.assertEqual(revised["summary"]["delivered_probability"], 0)
        self.assertAlmostEqual(views[22000]["extensions"]["gw"]["summary"]["delivered_probability"], .35)
        self.assertFalse(any("gw" in a for a in result["actions"]))
        self.assertEqual(len(result["products"]), 2)
        self.assertTrue(verify(scene, result)["replay"])
        result["extensions"]["gw"]["updates"][1]["reprojected_probability"] = 1
        with self.assertRaisesRegex(ValueError, "extensions"):
            audit(scene, result)

    def test_both_models_and_plain_pointing_coexist_without_side_effects(self):
        scene, _ = fixture("fields", "revisit")
        other, _ = fixture("gw", "east")
        # Keep WEST as a field, EAST as an unmodified point and SIDE as a GW pointing.
        del scene["extensions"]["fields"]["pointings"]["EAST"]
        gw = other["extensions"]["gw"]
        gw["pointings"] = {"SIDE": 2}
        scene["extensions"]["gw"] = gw
        side = other["requests"][-1]
        side["release_ms"] = 8000
        scene["requests"].append(side)
        before = deepcopy(scene)
        views = []

        def decide(view):
            views.append(deepcopy(view))
            view["extensions"]["gw"]["map"]["pixels"].clear()
            view["extensions"]["fields"]["targets"].clear()
            view["options"].clear()
            return dict(run_id=view["run_id"], decision_id=view["decision_id"], select=[])

        result = simulate(scene, decide)
        self.assertEqual(before, scene)
        self.assertEqual(result["actions"], [])
        self.assertNotIn("SIDE", json.dumps(views[0]))
        self.assertIn("fields", option(views[0], "WEST"))
        self.assertNotIn("fields", option(views[0], "EAST"))
        self.assertNotIn("gw", option(views[0], "EAST"))
        self.assertIn("gw", option(views[1], "SIDE"))
        self.assertEqual(set(result["extensions"]), {"gw", "fields"})
        self.assertTrue(verify(scene, result)["replay"])

    def test_unknown_config_invalid_radii_shared_and_unknown_references(self):
        scene, _ = fixture("fields", "early")
        f = scene["extensions"]["fields"]
        gw = fixture("gw", "east")[0]["extensions"]["gw"]
        invalid = [{}, None, {"fields": []}, {"extra": f}, {"fields": dict(f, typo=1)},
                   {"fields": f, "gw": dict(gw, pointings={"EAST": 1})}]
        for mapping in ({}, [], {"NONE": 2}, {"WEST": 0}, {"WEST": True}, {"WEST": 90.001},
                        {"WEST": float("nan")}, {"WEST": float("inf")}):
            invalid.append({"fields": dict(f, pointings=mapping)})
        for layers in invalid:
            with self.subTest(layers=layers), self.assertRaises(ValueError):
                validate(dict(scene, extensions=layers))

    def test_frozen_coverage_suite_and_tamper_detection(self):
        cases = check_suite(SUITE)["cases"]
        self.assertEqual(set(cases), {"early", "revisit", "side", "east"})
        self.assertEqual([cases[k]["extensions"]["fields"]["completed_targets"]
                          for k in ("early", "revisit")], [3, 5])
        self.assertEqual([cases[k]["extensions"]["gw"]["covered_probability"]
                          for k in ("side", "east")], [.4, .9])
        self.assertEqual([cases[k]["extensions"]["gw"]["on_time_probability"]
                          for k in ("side", "east")], [.05, .75])
        for k in cases:
            self.assertEqual(cases[k]["completed_visits"], 2)
        with TemporaryDirectory() as tmp:
            dest = Path(tmp) / "suite"
            shutil.copytree(SUITE, dest)
            path = dest / "manifest.json"
            data = read(path)
            data["cases"][0]["extensions_sha256"] = "0" * 64
            path.write_text(json.dumps(data), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "changed coverage"):
                check_suite(dest)
            data["cases"][0]["scenario"] = "../other"
            path.write_text(json.dumps(data), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "invalid ID"):
                check_suite(dest)

    def test_skymap_cli_does_not_overwrite_its_input(self):
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "local.fits"
            src.write_bytes(b"input")
            self.assertEqual(cli("skymap", src, "--map-id", "v1", "--release-ms", "0", "-o", src)[0], 1)
            self.assertEqual(src.read_bytes(), b"input")

    @unittest.skipUnless(all(find_spec(n) for n in ("astropy", "numpy", "sgp4")),
                         "optional orbit dependencies not installed")
    def test_prepare_accepts_an_optional_layer_and_preserves_windows(self):
        from astrofollow.geometry import prepare
        template = read(ROOT / "examples" / "orbit.json")
        request = template["scenario"]["requests"][0]
        target = dict(id="source", ra_deg=request["ra_deg"], dec_deg=request["dec_deg"],
                      release_ms=0, close_ms=request["close_ms"], visits=1,
                      min_exposure_ms=request["exposure_ms"], gap_ms=0)
        layers = {"fields": {"pointings": {request["id"]: 2}, "targets": [target]}}
        template["scenario"]["extensions"] = layers
        prepared = prepare(template)
        self.assertEqual(prepared["extensions"], layers)
        ref = read(ROOT / "examples" / "orbit-prepared.json")
        self.assertEqual(prepared["requests"][0]["visibility"], ref["requests"][0]["visibility"])
        lines = (ROOT / "examples" / "orbit.jsonl").read_text(encoding="utf8").splitlines()
        result = replay(prepared, map(parse, lines))
        self.assertEqual(result["extensions"]["fields"]["summary"]["on_time_targets"], 1)
        verify(prepared, result)
