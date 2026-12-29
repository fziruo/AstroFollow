"""Regression cases at the boundary between calendar, resource checks and menus."""
from copy import deepcopy
import random
import unittest

from astrofollow import simulate, validate, verify
from astrofollow.resources import Resources
from tests.test_engine import one_sat, send


class OpportunityTests(unittest.TestCase):
    def test_preflight_flags_impossible_requests_without_eliminating_them(self):
        from astrofollow.schema import advisories
        s = one_sat()
        s["acquisition_ms"] = 1
        s["requests"][0].update(visits=30, visibility={"A": [[0, 999]]})
        validate(s)
        flags = [item["code"] for item in advisories(s)]
        self.assertEqual(flags, ["no_initial_acquisition", "too_short_for_requested_visits",
                                 "no_common_exposure_window"])
        s["requests"][0]["volume_kb"] = 999999
        self.assertEqual(advisories(s)[-1]["code"], "product_too_large")
        result = simulate(s, lambda v: self.fail("no action should be offered"))
        self.assertEqual(result["summary"][0]["requested_visits"], 30)
        verify(s, result)

    def test_current_session_and_reacquisition_in_the_same_snapshot(self):
        s = one_sat()
        s.update(acquisition_ms=500, continuation_ms=0, lookahead_ms=1000)
        s["links"][0]["windows"] = [[2500, 4000], [4000, 6000]]
        def choose(v):
            t = v["now_ms"]
            if t in (0, 1000):
                return send(v, "obs/BURST/A")
            if t == 2000:
                return send(v, "tx/BURST.1.A/G")
            if t == 3500:
                tx = [a for a in v["options"] if a["id"].startswith("tx/BURST.2.A/")]
                self.assertEqual([(a["start_ms"], a["setup_ms"]) for a in tx],
                                 [(3500, 0), (4000, 500)])
                return send(v, tx[1]["id"])
            return send(v)
        result = simulate(s, choose)
        self.assertEqual(result["actions"][-1]["id"], "tx/BURST.2.A/G@4000")
        verify(s, result)

    def test_only_interior_exposures_can_fit_between_charge_and_eclipse(self):
        s = one_sat()
        s.update(horizon_ms=3000, links=[], stations={})
        sat = s["satellites"]["A"]
        sat["sunlit"] = [[0, 1500]]
        sat["power"].update(initial_wh=22/3600, capacity_wh=40/3600, base_w=0, solar_w=36)
        sat["processor"] = None
        s["requests"][0].update(exposure_w=72, visits=1, close_ms=3000,
                                visibility={"A": [[0, 3000]]})
        # The 1 s job consumes 72 J. At 389 ms the available precharge
        # first reaches 36 J. Past 611 ms, clipping and shadow make it fail.
        result = simulate(s, lambda view: send(view, "obs/BURST/A"))
        self.assertEqual([a["start_ms"] for a in result["actions"]], [389])
        verify(s, result)

    def test_shift_search_matches_every_millisecond_for_small_joint_cases(self):
        rng = random.Random(170)
        match = [0, 0]
        for _ in range(160):
            s = one_sat()
            s["horizon_ms"] = 130
            s["satellites"]["B"] = deepcopy(s["satellites"]["A"])
            for sat in s["satellites"].values():
                sat["power"].update(initial_wh=rng.randrange(18)/36000, capacity_wh=18/36000,
                                    base_w=0, solar_w=rng.randrange(10, 60))
                a, b, c, d = sorted(rng.sample(range(0, 131), 4))
                sat["sunlit"] = [[a,b], [c,d]]
            r = s["requests"][0]
            r["exposure_w"] = rng.randrange(10, 80)
            state = Resources(s, {"BURST": r})
            state.tail["A"] = [(8, 46, 1)]
            act = dict(kind="expose", request="BURST", team=["A", "B"],
                       setup_ms={"A": 6, "B": 2}, start_ms=6, end_ms=36)
            expected = next((d for d in range(1, 95) if state.energy_ok([
                dict(act, start_ms=6+d, end_ms=36+d)])), None)
            self.assertEqual(state.energy_recovery(act, 1, 94), expected)
            match[expected is None] += 1
        self.assertTrue(all(match))

    def test_later_pass_and_later_gap_remain_selectable(self):
        for reserved in (True, False):
            with self.subTest(reserved=reserved):
                s = one_sat()
                s["requests"][0]["visits"] = 1
                s.update(lookahead_ms=6000, acquisition_ms=500)
                if reserved:
                    s["stations"]["G"]["reserved"] = [[2000, 4000]]
                    s["links"][0]["windows"] = [[1500, 7000]]
                else:
                    s["links"][0]["windows"] = [[1500, 2000], [4000, 7000]]

                def choose(v):
                    if v["now_ms"] == 0:
                        return send(v, "obs/BURST/A")
                    tx = [a for a in v["options"] if a["kind"] == "transmit"]
                    self.assertEqual([(a["start_ms"], a["send_kb"]) for a in tx],
                                     [(1500, 500), (4000, 1000)])
                    self.assertIn([a["id"] for a in tx], v["conflicts"])
                    return send(v, tx[-1]["id"])

                result = simulate(s, choose)
                self.assertEqual(result["products"][0]["delivered_ms"], 5000)
                verify(s, result)

    def test_exact_minutes_and_zero_fidelity(self):
        s = one_sat()
        s.update(links=[], horizon_ms=61000)
        sat = s["satellites"]["A"]
        sat.update(capacity_kb=50000, processor=dict(rate_kb_min=50000, size_ratio=.45, fidelity=0))
        s["requests"][0].update(visits=1, volume_kb=50000)
        result = simulate(s, lambda v: send(v, "obs/BURST/A" if not v["now_ms"] else "cpu/BURST.1.A"))
        self.assertEqual(result["actions"][-1]["end_ms"], 61000)
        self.assertEqual(result["products"][0]["fidelity"], 0)
        self.assertEqual(result["products"][0]["remaining_kb"], 22500)
        verify(s, result)
        sat["processor"]["rate_kb_s"] = 833
        with self.assertRaisesRegex(ValueError, "exactly one"):
            validate(s)
        del sat["processor"]["rate_kb_min"], sat["processor"]["rate_kb_s"]
        with self.assertRaisesRegex(ValueError, "exactly one"):
            validate(s)

    def test_triple_can_book_a_busy_partner_after_its_commitment(self):
        s = one_sat()
        s.update(links=[], lookahead_ms=5000)
        for name in ("B", "C"):
            s["satellites"][name] = deepcopy(s["satellites"]["A"])
        first = s["requests"][0]
        first.update(visits=1, exposure_ms=2000, teams=[["B"]], visibility={"B": [[0, 2000]]})
        second = dict(first, id="TRIPLE", release_ms=250, close_ms=5000, teams=[["C","B","A"]],
                      visibility={name: [[0, 1900], [2000, 4100]] for name in "ABC"})
        s["requests"].append(second)
        cmds = {0: ["obs/BURST/B"], 250: ["obs/TRIPLE/A+B+C"]}
        result = simulate(s, lambda v: send(v, *cmds.get(v["now_ms"], [])))
        self.assertEqual([a["start_ms"] for a in result["actions"]], [0, 2100])
        self.assertEqual(len(result["products"]), 4)
        verify(s, result)


if __name__ == "__main__":
    unittest.main()
