"""HEALPix FITS fixtures are generated locally and removed after each test."""

from importlib.util import find_spec
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from astrofollow.extensions.skymap import read_skymap

OPTIONAL = all(find_spec(name) for name in ("numpy", "astropy", "astropy_healpix"))


class MetadataTests(unittest.TestCase):
    def test_missing_optional_package(self):
        with patch.dict(sys.modules, {"numpy": None}):
            with self.assertRaisesRegex(ValueError, "astropy-healpix"):
                read_skymap("unused.fits", "v1", 0)

    def test_rejects_invalid_identifiers_and_release_times_before_loading_packages(self):
        for mid, release in (("", 1), ("a/b", 0), ("v1", -1), ("x", True), ("x", 1.2)):
            with self.subTest(mid=mid, release=release), self.assertRaises(ValueError):
                read_skymap("unused.fits", mid, release)


@unittest.skipUnless(OPTIONAL, "optional HEALPix dependencies not installed")
class SkyMapTests(unittest.TestCase):
    def setUp(self):
        from astropy.io import fits
        import numpy as np

        self.fits = fits
        self.np = np
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "map.fits"

    def _write(self, columns, **header):
        hdu = self.fits.BinTableHDU.from_columns(columns)
        hdu.header.update(PIXTYPE="HEALPIX", COORDSYS="C")
        hdu.header.update(header)
        hdu.writeto(self.path, overwrite=True)

    def fixed(self, weights, fmt="D", unit="pix-1", **override):
        headers = dict(ORDERING="RING", NSIDE=1, INDXSCHM="IMPLICIT")
        headers.update(override)
        self._write([self.fits.Column(name="PROB", format=fmt, unit=unit, array=weights)],
                    **headers)

    def multi(self, indices, density, unit="sr-1", **override):
        headers = dict(ORDERING="NUNIQ", INDXSCHM="EXPLICIT")
        headers.update(override)
        self._write([
            self.fits.Column(name="UNIQ", format="K", array=indices),
            self.fits.Column(name="PROBDENSITY", format="D", unit=unit, array=density),
            self.fits.Column(name="DISTMU", format="D", unit="Mpc", array=[42]*len(indices)),
        ], **headers)

    def read(self):
        return read_skymap(self.path, "local_1", 450)

    def test_cli_converts_fits_to_json(self):
        self.fixed([1]*12)
        target = self.path.parent / "runs" / "map.json"
        result = subprocess.run(
            [sys.executable, "-B", "-m", "astrofollow", "skymap", str(self.path),
             "--map-id", "local_1", "--release-ms", "450", "-o", str(target)],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), self.read())

    def test_fixed_centers_mass_ids_and_gw_contract(self):
        from astrofollow.extensions.gw import validate

        self.fixed([2, 0, 0, 0, 6] + [0]*7)
        with patch("socket.socket.connect", side_effect=AssertionError("network attempted")):
            row = json.loads(json.dumps(self.read(), allow_nan=False))
        self.assertEqual((row["id"], row["release_ms"]), ("local_1", 450))
        a, b = row["pixels"]
        self.assertEqual([a["id"], b["id"]], ["R0", "R4"])
        self.assertEqual([a["probability"], b["probability"]], [0.25, 0.75])
        self.assertAlmostEqual(a["ra_deg"], 45)
        self.assertAlmostEqual(a["dec_deg"], math.degrees(math.asin(2/3)))
        self.assertAlmostEqual(b["ra_deg"], 0)
        self.assertAlmostEqual(b["dec_deg"], 0)
        validate(dict(maps=[row], pointings={"A": 5}),
                 dict(horizon_ms=500, requests=[dict(id="A", release_ms=450)]))

    def test_gzip_vector_column_and_different_orderings(self):
        self.path = self.path.with_suffix(".fits.gz")
        weights = self.np.zeros((4, 12))
        weights[0, 0] = 1
        self.fixed(weights, fmt="12E", NSIDE=2, ORDERING="RING", unit=None)
        ring, = self.read()["pixels"]
        self.assertAlmostEqual(ring["dec_deg"], math.degrees(math.asin(11/12)))
        self.fixed(weights, fmt="12E", NSIDE=2, ORDERING="NESTED")
        nested, = self.read()["pixels"]
        self.assertEqual(nested["id"], "N0")
        self.assertAlmostEqual(nested["ra_deg"], 45)
        self.assertAlmostEqual(nested["dec_deg"], math.degrees(math.asin(1/3)))
        packed = self.np.zeros((192, 1024))
        packed[-1, -1] = 1
        self.fixed(packed, fmt="1024E", NSIDE=128)
        self.assertEqual(self.read()["pixels"][0]["id"], "R196607")

    def test_density_to_mass_with_unequal_areas_and_partial_support(self):
        # One order-1 tile and an unrelated order-0 tile. Equal density gives 1:4 mass.
        for unit in ("sr-1", "1 / sr", "deg-2"):
            with self.subTest(unit=unit):
                self.multi([16, 5, 6], [7, 7, 0], unit=unit, MOCORDER=1)
                fine, coarse = self.read()["pixels"]
                self.assertEqual([fine["id"], coarse["id"]], ["U16", "U5"])
                self.assertAlmostEqual(fine["probability"], 0.2)
                self.assertAlmostEqual(coarse["probability"], 0.8)
                self.assertAlmostEqual(fine["dec_deg"], math.degrees(math.asin(1/3)))
                self.assertAlmostEqual(coarse["ra_deg"], 135)

    def test_nested_overlaps_including_zero_mass_and_order_boundaries(self):
        for indices in ([4, 4], [19, 4], [4, 79], [2**62-1, 15]):
            with self.subTest(indices=indices), self.assertRaisesRegex(ValueError, "overlap"):
                self.multi(indices, [1, 0])
                self.read()
        self.multi([2**62-2, 2**62-1], [1, 1], MOCORDER=29)
        self.assertEqual([p["probability"] for p in self.read()["pixels"]], [0.5, 0.5])

    def test_unsupported_frames_indexing_lengths_and_units(self):
        for options in (dict(COORDSYS="G"), dict(COORDSYS="E"), dict(RADESYS="FK5"),
                        dict(ORDERING="OTHER"), dict(INDXSCHM="EXPLICIT"), dict(NSIDE=3),
                        dict(NSIDE=2), dict(NSIDE=256), dict(FIRSTPIX=1), dict(LASTPIX=12),
                        dict(unit="sr-1"), dict(PIXTYPE="OTHER")):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.fixed([1]*12, **options)
                self.read()
        for options in (dict(unit="pixel-1"), dict(unit=None), dict(unit="m-2"),
                        dict(MOCORDER=0), dict(INDXSCHM="IMPLICIT"), dict(NSIDE=2)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.multi([16], [1], **options)
                self.read()
        for invalid in (-2, 3, 2**62):
            self.multi([invalid], [1])
            with self.assertRaisesRegex(ValueError, "UNIQ"):
                self.read()

    def test_weights_nonfinite_negative_zero_or_very_large(self):
        for bad in (-1, float("nan"), float("inf")):
            self.multi([4, 5], [1, bad])
            with self.assertRaisesRegex(ValueError, "finite"):
                self.read()
        self.fixed([0]*12)
        with self.assertRaisesRegex(ValueError, "zero"):
            self.read()
        self.fixed([1e308]*12)
        self.assertAlmostEqual(math.fsum(p["probability"] for p in self.read()["pixels"]), 1)

    def test_local_files_only_and_malformed_input(self):
        with self.assertRaisesRegex(ValueError, "local"):
            read_skymap("https://example.invalid/test.fits", "event", 0)
        self.path.write_bytes(b"not FITS")
        with self.assertRaisesRegex(ValueError, "FITS"):
            self.read()
        self.fixed([1]*12)
        with self.fits.open(self.path, mode="update") as hdus:
            hdus[1].header.append(("ORDERING", "NESTED"))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.read()
        self.fixed([1]*12)
        self.path.write_bytes(self.path.read_bytes()[:-2880])
        with self.assertRaises(ValueError):
            self.read()
        self.fits.PrimaryHDU().writeto(self.path, overwrite=True)
        with self.assertRaisesRegex(ValueError, "binary table"):
            self.read()
