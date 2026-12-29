"""Nominal solar roll and its relation to the simulation's attitude convention."""

from copy import deepcopy
from importlib.util import find_spec
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from astrofollow.geometry import prepare
from astrofollow.geometry._roll import solar_roll
from astrofollow.physics import _orientation
from astrofollow.schema import validate

OPTIONAL = all(find_spec(name) is not None for name in ("sgp4", "astropy", "numpy"))


def fixture():
    path = Path(__file__).resolve().parents[1] / "examples" / "orbit.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["geometry"].update(step_ms=60000, refine_ms=60000)
    config["roll"] = dict(mode="solar", reference_sat="A")
    scene = config["scenario"]
    scene["horizon_ms"] = 300000
    request = scene["requests"][0]
    del request["roll_deg"]
    # The designated reference need not be an eligible observer.
    request.update(release_ms=125789, teams=[["B"]])
    return config


class SolarRollTests(unittest.TestCase):
    def test_sign_wrap_and_polar_longitude(self):
        r = dict(id="x", ra_deg=0, dec_deg=0)
        self.assertEqual(solar_roll(r, [0, 0, 1], 0), 0)
        self.assertEqual(solar_roll(r, [0, 1, 0], 0), -90)
        self.assertEqual(solar_roll(r, [0, -1, 0], 100), -170)
        self.assertEqual(solar_roll(r, [0, 0, -1], 0), -180)
        for pole in (-90, 90):
            r.update(ra_deg=0, dec_deg=pole)
            original = solar_roll(r, [0, 1, 0], 0)
            r["ra_deg"] = 30
            self.assertAlmostEqual(solar_roll(r, [0, 1, 0], 0), original - pole/3)

    def test_axis_alignment_requires_an_explicit_value(self):
        r = dict(id="AXIAL", ra_deg=0, dec_deg=0)
        for sign in (-1, 1):
            with self.assertRaisesRegex(ValueError, "AXIAL.*supply roll_deg"):
                solar_roll(r, [sign, 0, 0], 0)

    def test_config_validation_without_orbital_dependencies(self):
        valid = fixture()["roll"]
        for rule in (None, {}, {"mode": "solar"}, {"reference_sat": "A"},
                     dict(valid, mode="unknown"), dict(valid, epoch=None),
                     dict(valid, epoch="exposure"), dict(valid, offset_deg=True),
                     dict(valid, offset_deg=361), dict(valid, offset_deg=float("nan")),
                     dict(valid, reference_sat=[]), dict(valid, reference_sat="X"),
                     dict(valid, unknown=0)):
            with self.subTest(rule=rule), self.assertRaisesRegex(ValueError, "roll"):
                prepare(dict(fixture(), roll=rule))
        config = fixture()
        del config["roll"]
        with self.assertRaisesRegex(ValueError, "roll_deg"):
            prepare(config)
        for value in (None, True, "auto", -361):
            config = fixture()
            config["scenario"]["requests"][0]["roll_deg"] = value
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "roll_deg"):
                prepare(config)


@unittest.skipUnless(OPTIONAL, "optional orbit dependencies not installed")
class OrbitRollTests(unittest.TestCase):
    def assert_solar_alignment(self, config, request, elapsed_ms, offset_deg):
        """Scalar propagation, direct GCRS sight line and a quaternion vector check."""
        from astropy import units as u
        from astropy.coordinates import CartesianRepresentation, GCRS, SkyCoord, TEME, get_sun
        from astropy.time import Time, TimeDelta
        from astropy.utils import iers
        import numpy as np
        from sgp4.api import Satrec

        with (iers.conf.set_temp("auto_download", False),
              iers.earth_orientation_table.set(iers.IERS_B.open(iers.IERS_B_FILE))):
            t = Time(config["scenario"]["epoch_utc"]) + TimeDelta(elapsed_ms/1000, format="sec")
            record = Satrec.twoline2rv(*config["orbits"][config["roll"]["reference_sat"]])
            status, position, _ = record.sgp4(t.utc.jd1, t.utc.jd2)
            self.assertEqual(status, 0)
            orbit = TEME(CartesianRepresentation(position*u.km), obstime=t)
            baseline = get_sun(t).cartesian - orbit.transform_to(GCRS(obstime=t)).cartesian
            x, y, z = baseline.xyz.to_value(u.km)
            ray = SkyCoord(ra=np.arctan2(y, x)*u.rad, dec=np.arctan2(z, np.hypot(x, y))*u.rad,
                           frame=GCRS(obstime=t)).icrs.cartesian.xyz.value
        sight = SkyCoord(request["ra_deg"]*u.deg, request["dec_deg"]*u.deg).cartesian.xyz.value
        projection = ray - sight * np.dot(sight, ray)
        projection /= np.linalg.norm(projection)
        angle = np.radians(offset_deg)
        expected_z = projection*np.cos(angle) + np.cross(sight, projection)*np.sin(angle)
        w, x, y, z = _orientation(request)
        actual_z = np.array([2*(x*z+w*y), 2*(y*z-w*x), 1-2*(x*x+y*y)])
        np.testing.assert_allclose(actual_z, expected_z, rtol=0, atol=1e-11)

    def test_release_time_reference_and_explicit_override(self):
        config = fixture()
        rows = config["scenario"]["requests"]
        rows.append(dict(rows[0], id="POLE", ra_deg=220, dec_deg=90, release_ms=0))
        rows.append(dict(rows[0], id="MANUAL", roll_deg=360))
        before = deepcopy(config)
        with patch("socket.socket.connect", side_effect=AssertionError("network attempted")):
            result = prepare(config)
        self.assertEqual(config, before)
        validate(result)
        auto, pole, manual = result["requests"]
        self.assertEqual(manual["roll_deg"], 360)
        self.assertEqual(list(auto["visibility"]), ["B"])
        info = result["metadata"]["geometry"]["roll"]
        self.assertEqual(info["generated_ids"], ["PULSE", "POLE"])
        self.assertEqual(info["reference_sat"], "A")
        self.assertEqual(info["epoch"], "release")
        self.assertEqual(info["offset_deg"], 0)
        self.assert_solar_alignment(config, auto, 125789, 0)
        self.assert_solar_alignment(config, pole, 0, 0)

    def test_scene_epoch_and_positive_offset(self):
        config = fixture()
        config["roll"].update(reference_sat="B", epoch="scene", offset_deg=37)
        rows = config["scenario"]["requests"]
        rows.append(dict(rows[0], id="EARLY", release_ms=0))
        rows.append(dict(rows[0], id="FIXED", roll_deg=0))
        scene = prepare(config)
        late, early, fixed = scene["requests"]
        self.assertEqual(late["roll_deg"], early["roll_deg"])
        self.assertEqual(fixed["roll_deg"], 0)
        self.assert_solar_alignment(config, late, 0, 37)
        self.assertEqual(scene["metadata"]["geometry"]["roll"]["offset_deg"], 37)

    def test_explicit_only_input_keeps_the_original_scene(self):
        config = fixture()
        config["scenario"]["requests"][0]["roll_deg"] = -25.5
        explicit = prepare(config)
        self.assertEqual(explicit["metadata"]["geometry"]["roll"]["generated_ids"], [])
        del config["roll"]
        plain = prepare(config)
        self.assertNotIn("roll", plain["metadata"]["geometry"])
        for result in (explicit, plain):
            del result["metadata"]
        self.assertEqual(explicit, plain)
