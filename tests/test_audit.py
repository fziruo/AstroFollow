"""Independent hand calculation and corrupted-trace tests for the offline ledger."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from astrofollow.audit import audit
from astrofollow.metrics import metrics
from astrofollow.schema import digest


def fixture():
    # One 4 kB exposure, 2 kB compressed. Two separate 1 kB transfers.
    # The 500 ms acquisition must be paid twice, even though both use G.
    sat = {
        "role": "test", "capacity_kb": 4, "sunlit": [],
        "power": dict(capacity_wh=1, initial_wh=1, base_w=0, solar_w=0, slew_w=72,
                      radio_w=72, cpu_w=36),
        "attitude": dict(rate_deg_s=1, accel_deg_s2=1, settle_ms=10),
        "processor": dict(rate_kb_s=4, size_ratio=0.5, fidelity=0.9),
    }
    req = dict(id="X", source_class="test", ra_deg=90, dec_deg=5, roll_deg=0,
               exposure_ms=1000, exposure_w=36, gap_ms=0, visits=1, release_ms=0,
               close_ms=1000, ttl_ms=4000, volume_kb=4, teams=[["A"]],
               visibility={"A": [[0, 1000]]})
    scene = dict(schema="astrofollow.scenario/v1", run_id="audit-unit",
                 epoch_utc="2029-01-01T00:00:00Z", horizon_ms=6000,
                 acquisition_ms=500, continuation_ms=0, lookahead_ms=1000,
                 satellites={"A": sat}, requests=[req], stations={"G": {"reserved": []}},
                 links=[dict(sat="A", station="G", rate_kb_s=1,
                             windows=[[2500, 3500], [4000, 5000]])])
    actions, decisions = [], []

    def commit(aid, kind, now, start, end, **details):
        seq = len(decisions)+1
        key = f"{seq}@{now}"
        actions.append(dict(id=aid, kind=kind, request="X", event=seq, decision_id=key,
                            at_ms=now, start_ms=start, end_ms=end, **details))
        decisions.append(dict(decision_id=key, at_ms=now, offered=[aid], select=[aid],
                              wake_ms=None))

    commit("obs/X/A", "expose", 0, 0, 1000, team=["A"], visit=1, setup_ms={"A": 0})
    commit("cpu/X.1.A", "process", 1000, 1000, 2000, sat="A", product="X.1.A", output_kb=2)
    for t in (2000, 3500):
        commit("tx/X.1.A/G", "transmit", t, t+500, t+1500, sat="A", station="G",
               product="X.1.A", send_kb=1, setup_ms=500)

    result = {
        "schema": "astrofollow.result/v1", "run_id": scene["run_id"],
        "scenario_sha256": digest(scene), "actions": actions, "decisions": decisions,
        "energy": {"A": [[0, 1.0], [1000, .99], [2000, .98], [2500, .97],
                         [3500, .95], [4000, .94], [5000, .92], [6000, .92]]},
        "products": [dict(id="X.1.A", request="X", visit=1, sat="A", created_ms=1000,
                          deadline_ms=5000, processed=True, fidelity=.9, sent_kb=2,
                          remaining_kb=0, delivered_ms=5000)],
        "summary": [dict(request="X", requested_visits=1, completed_visits=1, generated=1,
                         delivered=1, on_time=1, pending_kb=0)],
    }
    return scene, result


class LedgerTests(unittest.TestCase):
    def test_radio_alias_requires_the_actual_start(self):
        scene, result = fixture()
        for start in (4000, 3999):
            aid = f"tx/X.1.A/G@{start}"
            result["decisions"][-1].update(offered=[aid], select=[aid])
            result["actions"][-1]["id"] = aid
            if start == 4000:
                audit(scene, result)
            else:
                with self.assertRaisesRegex(ValueError, "transmission ID"):
                    audit(scene, result)

    def test_hand_computed_trajectory_and_no_mutations(self):
        scene, result = fixture()
        before = deepcopy((scene, result))
        self.assertTrue(audit(scene, result)["ok"])
        self.assertEqual((scene, result), before)

    def test_invalid_record_structure_order_assignment_and_fields(self):
        for edit in (
            lambda r: r.update(scenario_sha256="other"),
            lambda r: r["actions"][0].update(event=True),
            lambda r: r["actions"][0].update(visit=2),
            lambda r: r["actions"][0].update(team=["B"]),
            lambda r: r["decisions"][0].update(select=["extra"]),
            lambda r: r["decisions"][1].update(at_ms=0),
            lambda r: r["decisions"][1].update(wake_ms=1000),
            lambda r: r["decisions"][2].update(offered=[]),
            lambda r: r["actions"].reverse(),
            lambda r: r["actions"].pop(),
            lambda r: r["actions"][1].update(product="Y.1.A"),
            lambda r: r["actions"][1].update(output_kb=3),
            lambda r: r["actions"][1].update(end_ms=2200),
            lambda r: r["actions"][2].update(send_kb=2),
            lambda r: r["actions"][3].update(setup_ms=0),
            lambda r: r["actions"][3].update(start_ms=3999),
            lambda r: r["products"][0].update(fidelity=.91),
            lambda r: r["products"][0].update(delivered_ms=3500),
            lambda r: r["summary"][0].update(on_time=True),
            lambda r: r["summary"].clear(),
            lambda r: r["energy"]["A"][1].__setitem__(1, float("nan")),
            lambda r: r["energy"]["A"].pop(1),
            lambda r: r["energy"].clear(),
        ):
            scene, result = fixture()
            edit(result)
            with self.subTest(line=edit.__code__.co_firstlineno), self.assertRaises(ValueError):
                audit(scene, result)

    def test_digest_alone_does_not_make_an_impossible_trajectory_valid(self):
        for change in (
            lambda s: s["stations"]["G"].update(reserved=[[3499, 3501]]),
            lambda s: s["satellites"]["A"].update(capacity_kb=3),
            lambda s: s["satellites"]["A"]["power"].update(initial_wh=.05),
            lambda s: s["requests"][0].update(visibility={"A": [[0, 999]]}),
            lambda s: s["requests"][0].update(release_ms=1),
            lambda s: s["links"][0].update(windows=[[2501, 3500], [4000, 5000]]),
            lambda s: s["satellites"]["A"].update(processor=None),
            lambda s: s.update(lookahead_ms=499),
        ):
            scene, result = fixture()
            change(scene)
            result["scenario_sha256"] = digest(scene)
            with self.subTest(line=change.__code__.co_firstlineno), self.assertRaises(ValueError):
                audit(scene, result)

    def test_reused_session_and_adjacent_station_reservation(self):
        scene, result = fixture()
        scene["links"][0]["windows"] = [[2500, 5000]]
        scene["stations"]["G"]["reserved"] = [[0, 2500], [4500, 6000]]
        result["scenario_sha256"] = digest(scene)
        last = result["actions"][-1]
        last.update(start_ms=3500, end_ms=4500, setup_ms=0)
        result["products"][0]["delivered_ms"] = 4500
        result["energy"]["A"][5:] = [[4500, .93], [6000, .93]]
        self.assertTrue(audit(scene, result)["ok"])
        scene["links"][0]["windows"] = [[2500, 3500], [3500, 5000]]
        result["scenario_sha256"] = digest(scene)
        with self.assertRaises(ValueError):
            audit(scene, result)

    def test_expired_partial_delivery_still_uses_storage(self):
        scene, result = fixture()
        result["actions"].pop()
        result["decisions"].pop()
        result["products"][0].update(remaining_kb=1, sent_kb=1, delivered_ms=None)
        result["summary"][0].update(on_time=0, pending_kb=1, delivered=0)
        result["energy"]["A"][5:] = [[6000, .95]]
        self.assertTrue(audit(scene, result)["ok"])
        result["summary"][0].update(pending_kb=0)
        with self.assertRaises(ValueError):
            audit(scene, result)

    def test_cpu_and_radio_cannot_share_a_product(self):
        scene, result = fixture()
        # Reassign the first radio transfer to the decision issuing compression.
        # Even though physical send starts later, the product is already committed.
        d = result["decisions"]
        d[1]["select"].extend(d[2]["select"])
        d[1]["offered"].extend(d[2]["offered"])
        result["actions"][2].update(at_ms=1000, decision_id=d[1]["decision_id"])
        result["decisions"].pop(2)
        scene["lookahead_ms"] = 1500
        result["scenario_sha256"] = digest(scene)
        with self.assertRaisesRegex(ValueError, "overlapping commitments"):
            audit(scene, result)


class OutcomeTests(unittest.TestCase):
    def test_processed_delivery_right_on_deadline_and_one_ms_late(self):
        scene, result = fixture()
        audit(scene, result)
        report = metrics(scene, result)
        self.assertEqual((report["processed"], report["on_time_processed"],
                          report["on_time_raw"], report["late"]), (1, 1, 0, 0))
        self.assertEqual((report["generated_kb"], report["compression_saved_kb"],
                          report["pending_kb"], report["sent_kb"]), (4, 2, 0, 2))
        self.assertEqual(report["by_team_size"]["1"]["complete_on_time_rate"], 1)
        scene["requests"][0]["ttl_ms"] -= 1
        result["scenario_sha256"] = digest(scene)
        result["products"][0]["deadline_ms"] -= 1
        with self.assertRaisesRegex(ValueError, "summary"):
            audit(scene, result)
        result["summary"][0]["on_time"] = 0
        audit(scene, result)
        report = metrics(scene, result)
        self.assertEqual((report["late"], report["pending_expired_kb"],
                          report["on_time_processed"]), (1, 0, 0))
        self.assertEqual(report["by_team_size"]["1"]["on_time_histogram"], [1, 0])
        result["products"][0]["sent_kb"] += 1
        with self.assertRaisesRegex(ValueError, "volume"):
            metrics(scene, result)

    def test_shared_contacts_parallel_stations_and_incomplete_joint_delivery(self):
        from astrofollow.engine import simulate
        scene, _ = fixture()
        scene["satellites"]["B"] = deepcopy(scene["satellites"]["A"])
        scene["requests"][0].update(teams=[["A", "B"]], ttl_ms=5000,
                                    visibility={"A": [[0, 1000]], "B": [[0, 1000]]})
        scene["stations"] = {"G": {"reserved": [[0, 500]]},
                             "H": {"reserved": []}, "idle": {"reserved": []}}
        scene["links"] = [
            dict(sat="A", station="G", windows=[[1500, 5500]], rate_kb_s=1),
            dict(sat="B", station="G", windows=[[0, 5000]], rate_kb_s=1),
            dict(sat="B", station="H", windows=[[1000, 3000]], rate_kb_s=1),
        ]

        def decide(view):
            ids = {0: ["obs/X/A+B"], 1000: ["tx/X.1.A/G", "tx/X.1.B/H"]}
            return dict(run_id=view["run_id"], decision_id=view["decision_id"],
                        select=ids.get(view["now_ms"], []))

        result = simulate(scene, decide)
        audit(scene, result)
        report = metrics(scene, result)
        self.assertEqual(report["station_totals"],
                         dict(available_ms=7000, used_ms=5000, sent_kb=5, utilization=5/7))
        self.assertEqual(report["stations"]["G"]["sent_kb"], 4)
        self.assertIsNone(report["stations"]["idle"]["utilization"])
        self.assertEqual(report["by_team_size"], {"2": dict(
            visits=1, on_time_histogram=[0, 1, 0], complete_on_time_visits=0,
            complete_on_time_rate=0)})
        self.assertEqual(report["on_time_raw"], 1)
        self.assertEqual((report["pending_expired"], report["pending_expired_kb"]), (1, 3))
        scene["requests"][0]["ttl_ms"] += 1
        result = simulate(scene, decide)
        audit(scene, result)
        report = metrics(scene, result)
        self.assertEqual((report["pending_kb"], report["pending_expired_kb"]), (3, 0))

    def test_empty_denominators_and_idle_power_after_large_load(self):
        from astrofollow.engine import simulate
        scene, _ = fixture()
        scene.update(links=[], stations={}, horizon_ms=36_000_000)
        power = scene["satellites"]["A"]["power"]
        power.update(initial_wh=10_000, capacity_wh=10_000, base_w=0.1)
        scene["satellites"]["A"]["processor"] = None
        scene["requests"][0]["exposure_w"] = 10_000_000
        result = simulate(scene, lambda v: dict(run_id=v["run_id"],
                          decision_id=v["decision_id"], select=["obs/X/A"]))
        audit(scene, result)
        report = metrics(scene, result)
        self.assertIsNone(report["station_totals"]["utilization"])
        self.assertEqual(report["by_team_size"]["1"]["on_time_histogram"], [1, 0])
        scene["requests"] = []
        result = simulate(scene, lambda _: self.fail())
        self.assertEqual(metrics(scene, result)["by_team_size"], {})


class IntegratedAuditTests(unittest.TestCase):
    def test_minute_processor_ceil_and_zero_fidelity(self):
        from astrofollow.engine import simulate
        scene, _ = fixture()
        scene["satellites"]["A"]["processor"] = dict(
            rate_kb_min=241, size_ratio=.5, fidelity=0)

        def decide(view):
            ids = {0: ["obs/X/A"], 1000: ["cpu/X.1.A"]}
            return dict(run_id=view["run_id"], decision_id=view["decision_id"],
                        select=ids.get(view["now_ms"], []))

        result = simulate(scene, decide)
        self.assertEqual(result["actions"][-1]["end_ms"], 1996)
        self.assertEqual(result["products"][0]["fidelity"], 0)
        audit(scene, result)
        result["actions"][-1]["end_ms"] -= 1
        with self.assertRaisesRegex(ValueError, "CPU duration"):
            audit(scene, result)

    def test_survey_pair_and_revisit_gap(self):
        from astrofollow.engine import simulate
        examples = Path(__file__).resolve().parents[1] / "examples"
        scene = json.loads((examples / "survey.json").read_text(encoding="utf-8"))
        for name in ("first", "second"):
            stream = (examples / (name+".jsonl")).read_text(encoding="utf-8")
            replies = iter(stream.splitlines())
            result = simulate(scene, lambda _: json.loads(next(replies)))
            self.assertEqual(audit(scene, result)["products"], 4)
            # Both include WATCH ending at 10 s, then starting again at 17 s.
            bad = deepcopy(scene)
            watch = next(r for r in bad["requests"] if r["id"] == "WATCH")
            watch["gap_ms"] = 7001
            result["scenario_sha256"] = digest(bad)
            with self.assertRaisesRegex(ValueError, "revisit"):
                audit(bad, result)

    def test_idle_spacecraft_saturation_and_standby(self):
        from astrofollow.engine import simulate
        scene, _ = fixture()
        scene["requests"] = []
        craft = scene["satellites"]["A"]
        craft["sunlit"] = [[0, 1000]]
        craft["power"].update(initial_wh=.01, capacity_wh=.05, base_w=36, solar_w=360)
        result = simulate(scene, lambda v: self.fail("empty mission should not dispatch"))
        self.assertTrue(audit(scene, result)["ok"])
        self.assertEqual(result["energy"]["A"][1], [1000, .05])
        self.assertAlmostEqual(result["energy"]["A"][-1][1], 0.0)
        result["energy"]["A"][1][1] += .001
        with self.assertRaisesRegex(ValueError, "energy mismatch"):
            audit(scene, result)

    def test_external_bookings_and_new_reservations_share_one_channel(self):
        from astrofollow.engine import simulate
        scene, _ = fixture()
        scene["stations"]["G"]["reserved"] = [[0, 2500], [5000, 6000]]

        def decide(view):
            ids = {0: "obs/X/A", 1000: "cpu/X.1.A",
                   2000: "tx/X.1.A/G", 3500: "tx/X.1.A/G"}
            now = view["now_ms"]
            return dict(run_id=view["run_id"], decision_id=view["decision_id"],
                        select=[ids[now]] if now in ids else [])

        result = simulate(scene, decide)
        self.assertEqual(result["products"][0]["delivered_ms"], 5000)
        self.assertTrue(audit(scene, result)["ok"])

    def test_later_light_cannot_repair_negative_charge_in_the_dark(self):
        from astrofollow.engine import simulate
        scene, _ = fixture()
        craft = scene["satellites"]["A"]
        craft["sunlit"] = [[5000, 6000]]
        craft["power"].update(initial_wh=.065, base_w=36, solar_w=720)

        def decide(view):
            ids = ["obs/X/A"] if view["now_ms"] == 0 else []
            return dict(run_id=view["run_id"], decision_id=view["decision_id"], select=ids)

        result = simulate(scene, decide)
        self.assertTrue(audit(scene, result)["ok"])
        scene["requests"][0]["exposure_w"] = 72
        result["scenario_sha256"] = digest(scene)
        with self.assertRaisesRegex(ValueError, "battery depleted"):
            audit(scene, result)

    def test_cannot_assume_an_uncommitted_cpu_release(self):
        from astrofollow.engine import simulate
        scene, _ = fixture()
        scene["requests"][0].update(visits=2, close_ms=3000, visibility={"A": [[0, 3000]]})
        scene["satellites"]["A"]["capacity_kb"] = 8

        def decide(view):
            now = view["now_ms"]
            ids = {0: ["obs/X/A"], 1000: ["cpu/X.1.A", "obs/X/A"]}.get(now, [])
            return dict(run_id=view["run_id"], decision_id=view["decision_id"], select=ids)

        result = simulate(scene, decide)
        self.assertTrue(audit(scene, result)["ok"])
        # At 2 s, 4 + 4 - 2 = 6 kB. But at the *decision* at 1 s,
        # the 2 kB CPU release is still speculative.
        scene["satellites"]["A"]["capacity_kb"] = 6
        result["scenario_sha256"] = digest(scene)
        with self.assertRaisesRegex(ValueError, "overcommitted"):
            audit(scene, result)

        def reserve_first(view):
            if view["now_ms"] == 1000:
                return dict(decide(view), select=["cpu/X.1.A"], wake_ms=1100)
            if view["now_ms"] == 1100:
                return dict(decide(view), select=["obs/X/A"])
            return decide(view)

        valid = simulate(scene, reserve_first)
        self.assertEqual(valid["summary"][0]["completed_visits"], 2)
        self.assertTrue(audit(scene, valid)["ok"])

    def test_joint_exposure_can_follow_a_committed_partner_with_setup(self):
        from astrofollow.engine import simulate
        scene, _ = fixture()
        scene["satellites"]["A"]["capacity_kb"] = 8
        scene["satellites"]["B"] = deepcopy(scene["satellites"]["A"])
        scene["requests"].append(dict(scene["requests"][0], id="Y", release_ms=500,
                                      close_ms=3000, teams=[["B", "A"]],
                                      visibility={"A": [[0, 3000]], "B": [[0, 3000]]}))

        def decide(view):
            ids = {0: ["obs/X/A"], 500: ["obs/Y/A+B"]}.get(view["now_ms"], [])
            return dict(run_id=view["run_id"], decision_id=view["decision_id"], select=ids)

        result = simulate(scene, decide)
        self.assertTrue(audit(scene, result)["ok"])
        second = result["actions"][1]
        self.assertEqual(second["start_ms"], 1010)
        second["setup_ms"]["A"] = 0
        with self.assertRaisesRegex(ValueError, "slew"):
            audit(scene, result)
