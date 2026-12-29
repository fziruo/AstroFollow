"""Offline checks using synthetic WGS72 elements and independent ITRS calculations."""

from copy import deepcopy
from importlib.util import find_spec
import json
import math
from pathlib import Path
import unittest
from unittest.mock import patch

from astrofollow.geometry import prepare
from astrofollow.geometry._sampling import calendars
from astrofollow.schema import validate


ROOT = Path(__file__).resolve().parents[1]
OPTIONAL = all(find_spec(name) is not None for name in ("sgp4", "astropy", "numpy"))


def sample():
    return json.loads((ROOT / "examples" / "orbit.json").read_text(encoding="utf-8"))


class TemplateTests(unittest.TestCase):
    def test_invalid_templates_fail_before_numerical_setup(self):
        for section, key, value in (
            ("geometry", "step_ms", 0), ("geometry", "step_ms", True),
            ("geometry", "refine_ms", 20001), ("geometry", "moon_avoid_deg", 185),
            ("geometry", "sun_avoid_deg", float("nan")),
            ("geometry", "iers_table", "auto"),
            ("orbits", "A", ["invalid", "lines"]),
            ("sites", "G", {}),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                config = sample()
                config[section][key] = value
                prepare(config)

    def test_never_overwrites_existing_windows(self):
        config = sample()
        config["scenario"]["links"][0]["windows"] = [[5, 90]]
        with self.assertRaisesRegex(ValueError, "omit windows"):
            prepare(config)


@unittest.skipUnless(OPTIONAL, "optional orbit dependencies not installed")
class OrbitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from astropy.utils import iers
        cls.config = sample()
        before = deepcopy(cls.config)
        with iers.conf.set_temp("auto_download", True):
            # Network access during this call is a regression, including on a cold cache.
            with patch("socket.socket.connect", side_effect=AssertionError("network attempted")):
                cls.scene = prepare(cls.config)
            if not iers.conf.auto_download:
                raise AssertionError("IERS policy not restored")
        if cls.config != before:
            raise AssertionError("prepare mutated input")

    def test_elapsed_offsets_across_leap_second(self):
        from astropy.time import Time
        from astrofollow.geometry import _coords

        with _coords._offline(), patch.object(_coords, "get_sun") as sun:
            epoch = Time("2016-12-31T23:59:59", format="isot", scale="utc")
            _coords._evaluate([0, 1000, 2000], [], epoch, {}, {}, {}, {})
            times = sun.call_args.args[0]
            self.assertEqual(list(times.utc.isot), ["2016-12-31T23:59:59.000",
                                                    "2016-12-31T23:59:60.000",
                                                    "2017-01-01T00:00:00.000"])

    def test_fixture_is_reproducible_from_synthetic_elements(self):
        from datetime import date
        from sgp4.api import WGS72, Satrec
        from sgp4.exporter import export_tle

        epoch = (date(2024, 1, 1) - date(1949, 12, 31)).days
        for i, name in enumerate(("A", "B")):
            record = Satrec()
            record.sgp4init(WGS72, "i", 99001+i, epoch, 0, 0, 0, 0.0004, 0,
                            math.radians(50), math.radians((-4*i) % 360),
                            15.05 * math.tau / 1440, math.radians(100))
            self.assertEqual(list(export_tle(record)), self.config["orbits"][name])

    def test_prepared_scenario_is_runnable_and_has_windows(self):
        from astrofollow.exchange import replay, verify

        scene = self.scene
        validate(json.loads(json.dumps(scene, allow_nan=False)))
        self.assertEqual(scene["metadata"]["geometry"]["backend"], "sgp4-astropy/v1")
        for sid, sat in scene["satellites"].items():
            self.assertTrue(sat["sunlit"])
            visible = scene["requests"][0]["visibility"][sid]
            self.assertEqual(visible[0][0], 0)
            self.assertGreater(visible[0][1], 30000)
            self.assertEqual(visible[-1][1], scene["horizon_ms"])
        for link in scene["links"]:
            self.assertEqual(link["windows"][0][0], 0)
            self.assertGreater(link["windows"][0][1], 120000)
        replies = [
            dict(run_id=scene["run_id"], decision_id="1@0", select=["obs/PULSE/A+B"]),
            dict(run_id=scene["run_id"], decision_id="2@30000", select=["tx/PULSE.1.A/G"]),
            dict(run_id=scene["run_id"], decision_id="3@65000", select=["tx/PULSE.1.B/G"]),
        ]
        result = replay(scene, replies)
        self.assertEqual([p["delivered_ms"] for p in result["products"]], [65000, 100000])
        self.assertEqual(result["summary"][0]["on_time"], 2)
        self.assertTrue(verify(scene, result)["replay"])

    def test_boundary_classifications_in_terrestrial_frame(self):
        """Use scalar SGP4 + ITRS angular separation + topocentric AltAz."""
        from astropy import units as u
        from astropy.coordinates import (
            AltAz, CartesianRepresentation, EarthLocation, ITRS, SkyCoord, TEME,
            get_body, get_sun, solar_system_ephemeris,
        )
        from astropy.time import Time, TimeDelta
        from astropy.utils import iers
        import numpy as np
        from sgp4.api import Satrec

        def ray(xyz):
            return SkyCoord(CartesianRepresentation(xyz), frame="icrs")

        g = self.config["geometry"]
        horizon = self.scene["horizon_ms"]
        delta = g["refine_ms"]
        r = self.scene["requests"][0]
        star = SkyCoord(r["ra_deg"]*u.deg, r["dec_deg"]*u.deg)
        site = self.config["sites"]["G"]
        station = EarthLocation.from_geodetic(
            site["lon_deg"]*u.deg, site["lat_deg"]*u.deg, site["height_m"]*u.m)
        with (iers.conf.set_temp("auto_download", False),
              iers.earth_orientation_table.set(iers.IERS_B.open(iers.IERS_B_FILE)),
              solar_system_ephemeris.set("builtin")):
            for link in self.scene["links"]:
                sid = link["sat"]
                record = Satrec.twoline2rv(*self.config["orbits"][sid])
                masks = [self.scene["satellites"][sid]["sunlit"],
                         r["visibility"][sid], link["windows"]]
                checks = []
                for i, intervals in enumerate(masks):
                    for a, b in intervals:
                        checks.extend([(i, a, True), (i, b, True)])
                        if a >= delta:
                            checks.append((i, a - delta, False))
                        if b + delta <= horizon:
                            checks.append((i, b + delta, False))
                    for t in range(0, horizon, g["step_ms"]):
                        checks.append((i, t, any(a <= t <= b for a, b in intervals)))
                offsets = sorted({t for _, t, _ in checks})
                times = Time(self.scene["epoch_utc"]) + TimeDelta(np.array(offsets)/1000, format="sec")
                positions = [record.sgp4(t.utc.jd1, t.utc.jd2)[1] for t in times]
                frame = ITRS(obstime=times)
                xyz = TEME(CartesianRepresentation(np.asarray(positions).T*u.km),
                           obstime=times).transform_to(frame).cartesian
                topocentric = ITRS(xyz - station.get_itrs(obstime=times).cartesian,
                                   obstime=times, location=station)
                alt = topocentric.transform_to(AltAz(obstime=times, location=station)).alt.deg
                solar = ray(get_sun(times).transform_to(frame).cartesian.xyz - xyz.xyz)
                lunar = ray(get_body("moon", times).transform_to(frame).cartesian.xyz - xyz.xyz)
                direction = ray(star.transform_to(frame).cartesian.xyz)
                down = ray(-xyz.xyz)
                limb = np.degrees(np.arcsin(g["earth_radius_km"] / xyz.norm().to_value(u.km)))
                visible = ((direction.separation(down).deg > limb + g["earth_margin_deg"])
                           & (direction.separation(solar).deg >= g["sun_avoid_deg"])
                           & (direction.separation(lunar).deg >= g["moon_avoid_deg"]))
                states = [down.separation(solar).deg > limb, visible,
                          alt >= site["min_elevation_deg"]]
                index = {t: j for j, t in enumerate(offsets)}
                for i, t, expected in checks:
                    self.assertEqual(bool(states[i][index[t]]), expected, (sid, i, t))

    def test_sun_and_moon_avoidance_each_can_exclude_the_target(self):
        for field in ("sun_avoid_deg", "moon_avoid_deg"):
            config = sample()
            config["geometry"][field] = 179.9
            config["geometry"]["step_ms"] = config["geometry"]["refine_ms"] = 60000
            prepared = prepare(config)
            self.assertEqual(prepared["requests"][0]["visibility"], {"A": [], "B": []})
            self.assertTrue(prepared["satellites"]["A"]["sunlit"])

    def test_explicit_offline_predictions(self):
        from astropy.utils import iers
        from astropy.time import Time
        from sgp4.io import fix_checksum

        config = sample()
        with (iers.conf.set_temp("auto_download", True),
              patch("socket.socket.connect", side_effect=AssertionError("network attempted"))):
            table = iers.IERS_A.open(iers.IERS_A_FILE)
            day = Time(table.meta["predictive_mjd"] + 7, format="mjd").datetime
            config["scenario"]["epoch_utc"] = day.strftime("%Y-%m-%dT00:00:00Z")
            for lines in config["orbits"].values():
                lines[0] = fix_checksum(lines[0][:18] + day.strftime("%y%j") + lines[0][23:])
            config["geometry"].update(iers_table="A", step_ms=60000, refine_ms=60000)
            metadata = prepare(config)["metadata"]["geometry"]
            self.assertIn("iers_a", metadata)
            self.assertTrue(metadata["iers_predictions"])
            self.assertFalse(self.scene["metadata"]["geometry"]["iers_predictions"])
            self.assertTrue(iers.conf.auto_download)

    def test_invalid_mean_motion_rejected_even_with_correct_checksum(self):
        from sgp4.io import fix_checksum

        config = sample()
        lines = config["orbits"]["A"]
        lines[1] = fix_checksum(lines[1][:52] + " 0.00000000" + lines[1][63:])
        with self.assertRaisesRegex(ValueError, "A: invalid TLE"):
            prepare(config)

    def test_bad_checksum_and_out_of_range_epoch(self):
        from astropy.utils import iers

        config = sample()
        lines = config["orbits"]["A"]
        lines[0] = lines[0][:-1] + "9"
        with self.assertRaisesRegex(ValueError, "checksum"):
            prepare(config)
        config = sample()
        config["scenario"]["epoch_utc"] = "1961-11-01T00:00:00Z"
        with iers.conf.set_temp("auto_download", True):
            with self.assertRaisesRegex(ValueError, "IERS-B"):
                prepare(config)
            self.assertTrue(iers.conf.auto_download)

    def test_inward_refinement_and_exact_horizon(self):
        import numpy as np

        def evaluate(times, names):
            return {name: np.array([23 <= t < 213 or t >= 230 for t in times]) for name in names}

        data = calendars(["x"], 277, 100, 1, evaluate)
        # The last sampled endpoint is visible, but the 17 ms gap lies
        # between two true samples and cannot be detected at a 100 ms step.
        self.assertEqual(data["x"], [[23, 277]])
        self.assertEqual(calendars(["x"], 277, 10, 1, evaluate)["x"], [[23, 212], [230, 277]])
        self.assertEqual(calendars(["x"], 100003, 10, 1, evaluate)["x"],
                         [[23, 212], [230, 100003]])
