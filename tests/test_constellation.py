"""Independent checks of serialized synthetic element sets and their propagation."""

from collections import Counter
from copy import deepcopy
from importlib.util import find_spec
import json
import math
import sys
import unittest
from unittest.mock import patch

from astrofollow.constellation import build_constellation


def example(**overrides):
    config = dict(epoch_utc="2024-01-01T00:00:00Z", planes=2, satellites_per_plane=3,
                  altitude_km=550, inclination_deg=53, raan_deg=0, phase_deg=0,
                  phasing=1, roles=["A", "B", "C"], first_id=90001)
    return {**config, **overrides}


class ConfigurationTests(unittest.TestCase):
    def test_invalid_configurations_fail_before_import(self):
        cases = [
            None, {}, example(extra=True), example(planes=0), example(planes=True),
            example(satellites_per_plane=-1), example(satellites_per_plane=1.0),
            example(altitude_km=float("nan")), example(altitude_km=149.9),
            example(altitude_km=50001), example(altitude_km="550"),
            example(inclination_deg=0), example(inclination_deg=179.99999),
            example(inclination_deg=181), example(inclination_deg=True),
            example(raan_deg=361), example(phase_deg=-1), example(phase_deg=float("inf")),
            example(phasing=2), example(phasing=-1), example(phasing=False),
            example(first_id=0), example(first_id=99995), example(first_id=1.5),
            example(roles=[]), example(roles="ABC"), example(roles=["a b"]),
            example(roles=[None]), example(roles=["x"*97]), example(roles=[""]),
            example(epoch_utc=None), example(epoch_utc="2024-02-30T00:00:00Z"),
            example(epoch_utc="2024-01-01T00:00:00+01:00"),
            example(epoch_utc="1956-12-31T23:59:59Z"),
            example(epoch_utc="2056-12-31T23:59:59.999999Z"),
            example(epoch_utc="2057-01-01T00:00:00Z"),
        ]
        with patch.dict(sys.modules, {"sgp4.api": None}):
            for config in cases:
                with self.subTest(config=config), self.assertRaises(ValueError) as caught:
                    build_constellation(config)
                self.assertNotIn("needs sgp4", str(caught.exception))

    def test_missing_optional_dependency(self):
        with patch.dict(sys.modules, {"sgp4.api": None}):
            with self.assertRaisesRegex(ValueError, "needs sgp4"):
                build_constellation(example())


@unittest.skipUnless(find_spec("sgp4"), "optional sgp4 is not installed")
class ConstellationTests(unittest.TestCase):
    def test_example_plane_and_slot_order(self):
        cfg = example()
        snapshot = deepcopy(cfg)
        with patch("socket.socket.connect", side_effect=AssertionError("network access")):
            output = build_constellation(cfg)
        self.assertEqual(cfg, snapshot)
        self.assertEqual(output, build_constellation(cfg))
        self.assertEqual(json.loads(json.dumps(output, allow_nan=False)), output)
        self.assertEqual(set(output), {"orbits", "roles", "epoch_utc"})
        self.assertEqual(output["epoch_utc"], cfg["epoch_utc"])
        self.assertEqual(list(output["orbits"]), [f"S{i:03d}" for i in range(1, 7)])
        self.assertEqual(list(output["roles"].values()), ["A", "B", "C"] * 2)
        for i, (line1, line2) in enumerate(output["orbits"].values()):
            for number, line in enumerate((line1, line2), 1):
                self.assertEqual(len(line), 69)
                self.assertTrue(line.isascii() and line.isprintable())
                self.assertEqual(line[:7], f"{number} {90001+i}")
                checksum = sum(int(c) for c in line[:68] if c.isdigit()) + line[:68].count("-")
                self.assertEqual(int(line[68]), checksum % 10)
            self.assertEqual(line1[18:32], "24001.00000000")
            self.assertEqual(float(line2[8:16]), 53)
            self.assertEqual(float(line2[17:25]), 180 if i >= 3 else 0)
            self.assertEqual(line2[26:33], "0000000")
            self.assertEqual(float(line2[34:42]), 0)
            self.assertEqual(float(line2[43:51]), [0, 120, 240, 60, 180, 300][i])
            # Derive the implied Keplerian radius from revolutions per day.
            angular_rate = math.tau * float(line2[52:63]) / 86400
            radius_km = (398600.8 / angular_rate**2)**(1 / 3)
            self.assertAlmostEqual(radius_km - 6378.135, 550, delta=0.00001)

    def test_defaults_and_wrapping(self):
        cfg = dict(epoch_utc="2024-01-01T00:00:00Z", planes=1,
                   satellites_per_plane=1, altitude_km=550, inclination_deg=0)
        result = build_constellation(cfg)
        self.assertEqual(result["roles"], {"S001": "A"})
        self.assertEqual(result["orbits"]["S001"][0][2:7], "90001")
        self.assertEqual(build_constellation(dict(cfg, raan_deg=359.99999, phase_deg=360)),
                         result)
        wrapped = build_constellation(example(raan_deg=301, phase_deg=285, roles=["X", "Y"],
                                              first_id=99994))
        self.assertEqual(list(wrapped["roles"].values()), ["X", "Y", "X"] * 2)
        last = wrapped["orbits"]["S006"][1]
        self.assertEqual(last[2:7], "99999")
        self.assertEqual(float(last[17:25]), 121)
        self.assertEqual(float(last[43:51]), 225)

    def test_epoch_rounding_and_calendar_edges(self):
        cases = {
            "1957-01-01T00:00:00Z": "57001.00000000",
            "2000-02-29T12:00:00Z": "00060.50000000",
            "2024-03-01T06:00:00.000432Z": "24061.25000001",
            "2024-12-31T23:59:59.999999Z": "25001.00000000",
            "2056-12-31T23:59:59Z": "56366.99998843",
        }
        for utc, expected in cases.items():
            with self.subTest(utc=utc):
                result = build_constellation(example(epoch_utc=utc, first_id=1))
                self.assertEqual(result["epoch_utc"], utc)
                first = result["orbits"]["S001"][0]
                self.assertEqual(first[2:7], "00001")
                self.assertEqual(first[18:32], expected)

    def test_multiple_scales_propagate_to_distinct_states(self):
        from sgp4.api import Satrec

        for planes in (1, 3, 9):
            cfg = example(planes=planes, satellites_per_plane=14, phasing=int(planes > 1),
                          roles=["A"]*12 + ["B", "C"])
            out = build_constellation(cfg)
            self.assertEqual(Counter(out["roles"].values()), dict(A=12*planes, B=planes, C=planes))
            self.assertEqual(out["orbits"].keys(), out["roles"].keys())
            states = [set(), set(), set()]
            for lines in out["orbits"].values():
                sat = Satrec.twoline2rv(*lines)
                self.assertEqual(sat.jdsatepoch + sat.jdsatepochF, 2460310.5)
                for values, hours in zip(states, (0, 7, 24)):
                    code, position, velocity = sat.sgp4(2460310.5, hours/24)
                    self.assertEqual(code, 0)
                    self.assertAlmostEqual(math.hypot(*position), 6928.135, delta=25)
                    self.assertAlmostEqual(math.hypot(*velocity), 7.59, delta=0.05)
                    values.add(tuple(round(x, 5) for x in (*position, *velocity)))
            for values in states:
                self.assertEqual(len(values), 14 * planes)

    def test_duplicate_serialized_state_and_checksum_faults(self):
        from sgp4.exporter import export_tle
        from sgp4.io import fix_checksum

        first = build_constellation(example())["orbits"]["S001"]

        def duplicate(record):
            line1, line2 = export_tle(record)
            return line1, fix_checksum(line2[:7] + first[1][7:])

        with patch("sgp4.exporter.export_tle", side_effect=duplicate):
            with self.assertRaisesRegex(ValueError, "duplicate orbit state"):
                build_constellation(example())
        with patch("sgp4.exporter.export_tle", return_value=first):
            with self.assertRaisesRegex(ValueError, "invalid TLE fields"):
                build_constellation(example())
        first[0] = first[0][:-1] + str((int(first[0][-1]) + 1) % 10)
        with patch("sgp4.exporter.export_tle", return_value=first):
            with self.assertRaises(ValueError):
                build_constellation(example())

    def test_invalid_propagation_never_returns_a_fleet(self):
        from sgp4.api import Satrec

        for error, position in ((6, (6377, 0, 0)), (0, (6900, float("nan"), 0))):
            with self.subTest(error=error), patch("sgp4.api.Satrec", side_effect=Satrec) as cls:
                cls.twoline2rv.return_value.sgp4.return_value = (error, position, (0, 7.6, 0))
                with self.assertRaisesRegex(ValueError, "SGP4 failed at epoch"):
                    build_constellation(example())


if __name__ == "__main__":
    unittest.main()
