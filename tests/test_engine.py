from copy import deepcopy
from pathlib import Path
import unittest

from astrofollow import audit, metrics, recorded, replay, simulate, validate, verify
from astrofollow.exchange import parse, read

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def survey():
    return read(EXAMPLES / "survey.json")


def record(name="first"):
    return [parse(row) for row in (EXAMPLES / f"{name}.jsonl").read_text().splitlines()]


def send(view, *ids, **more):
    return dict(run_id=view["run_id"], decision_id=view["decision_id"], select=list(ids), **more)


def empty(view):
    return send(view)


def one_sat():
    s = survey()
    del s["satellites"]["B"]
    s["links"] = [s["links"][0]]
    r = s["requests"][0]
    r.update(visits=2, gap_ms=0, exposure_ms=1000, volume_kb=1000,
             teams=[["A"]], visibility={"A": [[0, 9000]]})
    s["requests"] = [r]
    return s


class MissionTests(unittest.TestCase):
    def test_two_records_same_exposures_different_delivery(self):
        s = survey()
        first, second = (replay(s, record(name)) for name in ("first", "second"))
        for result, due in ((first, 3), (second, 4)):
            self.assertTrue(verify(s, result)["ok"])
            self.assertEqual(replay(s, recorded(result)), result)
            m = metrics(s, result)
            self.assertEqual(m["on_time"], due)
            self.assertEqual((m["completed_visits"], m["requested_visits"]), (3, 4))
            self.assertEqual((m["generated"], m["delivered"]), (4, 4))
            self.assertEqual(m["unobserved"], ["FADE"])
            self.assertEqual(m["pending_kb"], 0)
            self.assertEqual(m["stations"]["G"]["available_ms"], 20000)
            self.assertEqual(result["products"][-1]["delivered_ms"], s["horizon_ms"])
            self.assertEqual([p["sent_kb"] for p in result["products"][:2]], [6000, 3000])
        def times(result):
            return [(a["team"], a["start_ms"], a["end_ms"])
                    for a in result["actions"] if a["kind"] == "expose"]
        self.assertEqual(times(first), times(second))
        self.assertEqual(times(first), [(["A", "B"], 0, 4000), (["A"], 7000, 10000),
                                        (["A"], 17000, 20000)])
        self.assertEqual([p["delivered_ms"] for p in first["products"]], [13000,10000,15000,24000])
        self.assertEqual([p["delivered_ms"] for p in second["products"]], [17000,10000,14000,24000])

    def test_live_client_cannot_see_hidden_events_or_mutate_state(self):
        s = survey()
        s["metadata"] = {"generator": "NEVER_SENT"}
        s["requests"][2]["visibility"]["B"] = [[100, 500], [19000, 21000]]
        original = deepcopy(s)
        snapshots = []
        def mutate(v):
            snapshots.append(deepcopy(v))
            v["satellites"].clear()
            v["options"].clear()
            v["requests"].clear()
            return empty(v)
        output = simulate(s, mutate)
        self.assertEqual(s, original)
        self.assertTrue(all(v["options"] and v["requests"] for v in snapshots))
        for v in snapshots:
            self.assertNotIn("NEVER_SENT", str(v))
            if v["now_ms"] < 19000:
                self.assertNotIn("FADE", str(v))
                self.assertNotIn(v["now_ms"], [100, 500])
        self.assertTrue(verify(s, output)["ok"])

    def test_selection_order_does_not_change_committed_events(self):
        commands = record()
        expected = replay(survey(), commands)
        for cmd in commands:
            cmd["select"].reverse()
        self.assertEqual(expected, replay(survey(), commands))

    def test_invalid_reply_is_not_silently_repaired(self):
        for bad in ({"select": ["obs/WATCH/A"]}, {"wake_ms": True}, {"wake_ms": 0},
                    {"run_id": "foreign"}, {"decision_id": "stale"}, {"method": "hidden"},
                    {"select": ["obs/BURST/A+B"] * 2}, {"select": None}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                simulate(survey(), lambda v: {**empty(v), **bad})
        with self.assertRaisesRegex(ValueError, "missing"):
            replay(survey(), record()[:-1])
        with self.assertRaisesRegex(ValueError, "extra"):
            replay(survey(), record() + [{}])

    def test_batch_conflicts_include_shared_station_and_shared_products(self):
        s = survey()
        s["links"][1]["windows"][0][0] = 4000
        for other in ("tx/BURST.1.B/G", "cpu/BURST.1.A"):
            def conflict(v):
                if not v["now_ms"]:
                    return send(v, "obs/BURST/A+B")
                pair = sorted(["tx/BURST.1.A/G", other])
                self.assertIn(pair, v["conflicts"])
                return send(v, *pair)
            with self.subTest(other=other), self.assertRaisesRegex(ValueError, "conflict"):
                simulate(s, conflict)

    def test_concurrent_jobs_exceed_joint_energy(self):
        s = one_sat()
        sat = s["satellites"]["A"]
        sat["power"].update(initial_wh=0.015, base_w=0, solar_w=0, cpu_w=40)
        # After 25 J exposure 29 J remain. CPU takes 20 J, revisit 25 J.
        sat["processor"]["rate_kb_s"] = 2000
        s["requests"][0]["exposure_w"] = 25
        def choose(v):
            if not v["now_ms"]:
                return send(v, "obs/BURST/A")
            pair = ["cpu/BURST.1.A", "obs/BURST/A"]
            self.assertIn(pair, v["conflicts"])
            return send(v, *pair)
        with self.assertRaisesRegex(ValueError, "battery"):
            simulate(s, choose)

    def test_partial_transfer_stops_at_energy_limit_and_data_stays(self):
        s = one_sat()
        s["satellites"]["A"]["power"].update(
            initial_wh=0.005, base_w=0, solar_w=0, radio_w=36)
        r = s["requests"][0]
        r.update(exposure_w=0, ttl_ms=0, visits=1)
        s["links"][0]["windows"] = [[1000, 8000]]
        cmds = {0: ["obs/BURST/A"], 1000: ["tx/BURST.1.A/G"]}
        result = simulate(s, lambda v: send(v, *cmds.get(v["now_ms"], [])))
        verify(s, result)
        self.assertEqual(result["actions"][-1]["send_kb"], 500)
        self.assertEqual(result["products"][0]["remaining_kb"], 500)
        self.assertFalse(result["products"][0]["processed"])
        self.assertEqual(metrics(s, result)["pending_expired"], 1)

    def test_charging_reopens_short_window_without_an_external_tick(self):
        s = one_sat()
        s.update(horizon_ms=6000, links=[], stations={})
        sat = s["satellites"]["A"]
        sat["sunlit"] = [[0, 6000]]
        sat["power"].update(initial_wh=0, capacity_wh=1, base_w=0, solar_w=36)
        s["requests"][0].update(exposure_w=72, visits=1, close_ms=6000,
                                visibility={"A": [[0, 6000]]})
        result = simulate(s, lambda v: send(v, "obs/BURST/A")
                          if not v["products"] else empty(v))
        self.assertEqual(result["actions"][0]["start_ms"], 1000)
        verify(s, result)

    def test_storage_freed_at_end_of_last_possible_exposure(self):
        s = one_sat()
        s["links"] = []
        s["satellites"]["A"]["capacity_kb"] = 6000
        s["requests"][0].update(volume_kb=4000, gap_ms=100, close_ms=3000,
                                visibility={"A": [[0, 3000]]})
        cmds = {0: ["obs/BURST/A"], 1000: ["cpu/BURST.1.A"], 2000: ["obs/BURST/A"]}
        for gap in (0, 100):
            with self.subTest(gap=gap):
                s["requests"][0]["gap_ms"] = gap
                result = simulate(s, lambda v: send(v, *cmds.get(v["now_ms"], [])))
                self.assertEqual([a["end_ms"] for a in result["actions"]], [1000, 3000, 3000])
                self.assertEqual(result["summary"][0]["pending_kb"], 6000)
                verify(s, result)

    def test_charge_reopens_processor_and_radio_in_short_horizon(self):
        for kind in ("cpu", "tx"):
            with self.subTest(kind=kind):
                s = one_sat()
                s.update(horizon_ms=3000)
                sat = s["satellites"]["A"]
                sat["sunlit"] = [[1000, 3000]]
                sat["power"].update(initial_wh=0, base_w=0, solar_w=36, radio_w=72, cpu_w=72)
                s["requests"][0].update(exposure_w=0, visits=1, close_ms=1000,
                                        visibility={"A": [[0, 1000]]}, volume_kb=1)
                if kind == "cpu":
                    sat["processor"]["rate_kb_s"] = 1
                    s["links"] = []
                    option = "cpu/BURST.1.A"
                else:
                    sat["processor"] = None
                    s["links"][0].update(rate_kb_s=1, windows=[[1000, 3000]])
                    option = "tx/BURST.1.A/G"
                answers = {0: ["obs/BURST/A"], 2000: [option]}
                result = simulate(s, lambda v: send(v, *answers.get(v["now_ms"], [])))
                self.assertEqual([a["end_ms"] for a in result["actions"]], [1000, 3000])
                verify(s, result)

    def test_revisit_uses_previous_end(self):
        s = one_sat()
        s["requests"][0]["gap_ms"] = 1900
        def visit(v):
            return send(v, "obs/BURST/A") if v["now_ms"] in (0, 2900) else empty(v)
        result = simulate(s, visit)
        self.assertEqual([a["start_ms"] for a in result["actions"]], [0, 2900])
        verify(s, result)

    def test_continuation_cost_and_reacquisition_after_wait(self):
        s = one_sat()
        s.update(acquisition_ms=500, continuation_ms=100, lookahead_ms=1000)
        s["links"][0]["windows"] = [[2500, 8000]]
        for wait in (False, True):
            cmds = {0:["obs/BURST/A"], 1000:["obs/BURST/A"], 2000:["tx/BURST.1.A/G"],
                    4000 if wait else 3500:["tx/BURST.2.A/G"]}
            def visit(v):
                if v["now_ms"] == 3500 and wait:
                    return send(v, wake_ms=4000)
                return send(v, *cmds.get(v["now_ms"], []))
            result = simulate(s, visit)
            verify(s, result)
            self.assertEqual([a["setup_ms"] for a in result["actions"][-2:]],
                             [500, 500 if wait else 100])

    def test_null_denominators_and_unobserved_requests(self):
        s = survey()
        s.update(links=[], requests=[])
        result = simulate(s, lambda v: self.fail("no candidate expected"))
        stats = metrics(s, result)
        self.assertIsNone(stats["visit_completion"])
        self.assertIsNone(stats["on_time_per_generated"])
        self.assertIsNone(stats["stations"]["G"]["utilization"])
        self.assertTrue(verify(s, result)["ok"])

    def test_verify_also_checks_unchosen_options(self):
        s = survey()
        result = replay(s, record())
        result["decisions"][0]["offered"].append("unreal")
        self.assertTrue(audit(s, result)["ok"])
        with self.assertRaisesRegex(ValueError, "exact replay"):
            verify(s, result)

    def test_invalid_scenarios_fail_before_first_callback(self):
        for patch in ({"teams": [["A", "A"]]}, {"exposure_ms": True}, {"ra_deg": 360},
                      {"exposure_w": -1}, {"visibility": {"A":[[1, 3], [2, 5]]}},
                      {"gap_ms": -1}, {"id": "a/b"}, {"ttl_ms": 1.5}):
            s = one_sat()
            s["requests"][0].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                validate(s)


if __name__ == "__main__":
    unittest.main()
