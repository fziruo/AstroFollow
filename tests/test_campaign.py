"""Recipes, frozen control pairs, action playback and integrity checks."""
from copy import deepcopy
from importlib.util import find_spec
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from astrofollow import metrics, replay
from astrofollow.benchmark import check_suite
from astrofollow.campaign import build_campaign, campaign_template
from astrofollow.exchange import parse, read
from astrofollow.schema import advisories
from tests.test_exchange import cli

SUITE = Path(__file__).resolve().parents[1] / "benchmarks" / "v1"
ORBIT = all(find_spec(m) for m in ("sgp4", "numpy", "astropy"))


def fixture(name):
    src = read(SUITE / f"{name}.json")
    stream = (SUITE / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
    return src, replay(src, map(parse, stream))


class BenchmarkTests(unittest.TestCase):
    def test_verified_without_geometry_or_network(self):
        with patch("socket.socket.connect", side_effect=AssertionError("unexpected network use")):
            cases = check_suite(SUITE)["cases"]
        self.assertEqual(list(cases), ["open", "limited", "blackout"])
        self.assertEqual([c["on_time"] for c in cases.values()], [8, 3, 0])
        self.assertIsNone(cases["blackout"]["station_utilization"])
        self.assertEqual(cli("benchmark", SUITE, "-o", SUITE / "manifest.json")[0], 1)

    def test_matched_conditions_and_exposure_control(self):
        a, b, c = [read(SUITE / f"{key}.recipe.json") for key in ("open", "limited", "blackout")]
        for item in (a, b, c):
            del item["run_id"]
        for name, site in a["stations"].items():
            self.assertEqual(site["rate_kb_s"], 6000)
            self.assertEqual(b["stations"][name]["rate_kb_s"], 750)
            b["stations"][name]["rate_kb_s"] = 6000
            self.assertEqual(c["stations"][name]["reserved"], [[0, a["horizon_ms"]]])
            c["stations"][name]["reserved"] = []
        self.assertEqual(a, b)
        self.assertEqual(a, c)
        work = []
        for name in ("open", "limited", "blackout"):
            scene, trace = fixture(name)
            self.assertEqual(advisories(scene),
                             [{"code": "no_common_exposure_window", "request": "P005-000001"}])
            self.assertEqual(scene["requests"], read(SUITE / "open.json")["requests"])
            work.append([(x["id"], x["start_ms"], x["end_ms"]) for x in trace["actions"]
                         if x["kind"] != "transmit"])
            if name == "limited":
                partial = sum(bool(p["sent_kb"] and p["remaining_kb"]) for p in trace["products"])
                self.assertEqual(partial, 4)
            if name == "blackout":
                busy = sum(p["remaining_kb"] for p in trace["products"] if p["sat"] == "S004")
                self.assertEqual(busy, 1170000)
                self.assertEqual(metrics(scene, trace)["station_totals"]["available_ms"], 0)
        self.assertEqual(work[0], work[1])
        self.assertNotEqual(work[0], work[2])

    def test_refuses_tampering_and_path_components(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "test"
            shutil.copytree(SUITE, target)
            recipe = target / "open.recipe.json"
            obj = read(recipe)
            obj["run_id"] = "modified"
            recipe.write_text(json.dumps(obj), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "changed recipe"):
                check_suite(target)
            manifest = target / "manifest.json"
            data = read(manifest)
            data["cases"][0]["id"] = "../unrelated"
            manifest.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid ID"):
                check_suite(target)


class CampaignTests(unittest.TestCase):
    def test_malformed_recipe_rejected_before_build(self):
        r = read(SUITE / "open.recipe.json")
        r["mystery"] = True
        with self.assertRaisesRegex(ValueError, "unexpected"):
            campaign_template(r)

    @unittest.skipUnless(find_spec("sgp4"), "requires sgp4")
    def test_template_is_independent_and_validated(self):
        r = read(SUITE / "open.recipe.json")
        original = deepcopy(r)
        t = campaign_template(r)
        self.assertEqual(len(t["orbits"]), 6)
        self.assertEqual(len(t["scenario"]["requests"]), 12)
        self.assertTrue(all("roll_deg" not in q for q in t["scenario"]["requests"]))
        t["scenario"]["satellites"]["S001"]["power"]["base_w"] = 99
        self.assertEqual(t["scenario"]["satellites"]["S004"]["power"]["base_w"], 15)
        self.assertEqual(r, original)
        r["stations"]["G1"]["rate_kb_s"] = 0
        with self.assertRaises(ValueError):
            campaign_template(r)
        r["profiles"].pop("UV")
        with self.assertRaisesRegex(ValueError, "profiles"):
            campaign_template(r)

    @unittest.skipUnless(ORBIT, "requires orbit extras")
    def test_rebuild_public_recipe(self):
        frozen = read(SUITE / "open.json")
        with patch("socket.socket.connect", side_effect=AssertionError("unexpected network use")):
            current = build_campaign(read(SUITE / "open.recipe.json"))
        self.assertEqual(current["run_id"], frozen["run_id"])
        self.assertEqual(len(current["metadata"]["geometry"]["roll"]["generated_ids"]), 12)
        for new, ref in zip(current["requests"], frozen["requests"], strict=True):
            self.assertEqual(new["id"], ref["id"])
            self.assertEqual(new["teams"], ref["teams"])
            self.assertAlmostEqual(new["roll_deg"], ref["roll_deg"], delta=.001)
            self.assertEqual(new["release_ms"], ref["release_ms"])
        self.assertEqual(advisories(current), advisories(frozen))
        self.assertTrue(any(link["windows"] for link in current["links"]))


if __name__ == "__main__":
    unittest.main()
