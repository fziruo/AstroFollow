"""Read small local HEALPix FITS maps into discrete probability masses."""

import gzip
from io import BytesIO
import math
from pathlib import Path
import warnings
import zlib

from ..schema import _id, integer, require

__all__ = ["read_skymap"]

_MAX_BYTES = 64 * 1024**2
_MAX_CELLS = 262144


def _payload(path):
    require(isinstance(path, (str, Path)), "expected a local FITS path")
    require("://" not in str(path) and not str(path).startswith(("//", "\\\\")),
            "expected a local FITS path")
    path = Path(path)
    require(path.is_file(), "expected a local FITS file")
    require(path.stat().st_size <= _MAX_BYTES, "FITS file exceeds 64 MiB")
    with path.open("rb") as f:
        compressed = f.read(2) == b"\x1f\x8b"
        f.seek(0)
        if compressed:
            with gzip.GzipFile(fileobj=f) as stream:
                data = stream.read(_MAX_BYTES + 1)
        else:
            data = f.read(_MAX_BYTES + 1)
    require(len(data) <= _MAX_BYTES, "uncompressed FITS exceeds 64 MiB")
    require(data.startswith(b"SIMPLE  =") and len(data) % 2880 == 0,
            "expected a complete FITS file")
    return data


def _columns(hdu, size):
    header = hdu.header
    semantic = {"PIXTYPE", "COORDSYS", "RADESYS", "EQUINOX", "ORDERING", "INDXSCHM",
                "NSIDE", "MOCORDER", "FIRSTPIX", "LASTPIX", "OBJECT"}
    keys = [k for k in header if k in semantic or k.startswith(("TTYPE", "TUNIT", "TFORM"))]
    require(len(keys) == len(set(keys)), "duplicate HEALPix header keywords")
    require(header.get("PIXTYPE") == "HEALPIX" and header.get("COORDSYS") == "C",
            "expected HEALPIX with celestial COORDSYS=C")
    require(header.get("RADESYS", "ICRS") == "ICRS" and header.get("EQUINOX", 2000) == 2000,
            "expected ICRS coordinates")
    require(0 < header["NAXIS2"] <= _MAX_CELLS and header["PCOUNT"] == 0
            and 0 < header["NAXIS1"] * header["NAXIS2"] <= size,
            "unsupported table size, empty map or heap")
    names = [s.upper() for s in hdu.columns.names]
    require(len(set(names)) == len(names), "duplicate FITS columns")
    require(not {"PIXEL", "IPIX", "PIX"} & set(names), "explicit fixed pixel indices unsupported")
    for column in hdu.columns:
        require(column.format.format not in ("P", "Q"), "variable-length columns unsupported")
    return dict(zip(names, hdu.columns))


def _field(hdu, cols, name, formats, *, vector=False):
    require(name in cols, f"expected {name} column")
    c = cols[name]
    require(c.format.format in formats and (vector or c.format.repeat == 1)
            and c.dim is None and c.null is None and c.bscale is None and c.bzero is None,
            f"unsupported {name} format, scaling or null marker")
    count = c.format.repeat * hdu.header["NAXIS2"]
    require(0 < count <= _MAX_CELLS, f"{name} exceeds {_MAX_CELLS} cells or is empty")
    values = hdu.data[c.name].reshape(-1)
    require(len(values) == count, f"inconsistent {name} length")
    return values


def _multiorder(hdu, cols, np, units):
    header = hdu.header
    require(header.get("INDXSCHM", "EXPLICIT") == "EXPLICIT" and "PROB" not in cols
            and "NSIDE" not in header, "expected unambiguous NUNIQ indexing")
    uniq = _field(hdu, cols, "UNIQ", ("J", "K")).astype(np.int64)
    density = _field(hdu, cols, "PROBDENSITY", ("E", "D")).astype(float)
    require(not cols["UNIQ"].unit, "UNIQ must be unitless")
    unit = units.Unit(cols["PROBDENSITY"].unit or "")
    require(unit.is_equivalent(units.sr**-1) and math.isfinite(unit.scale) and unit.scale > 0,
            "PROBDENSITY needs a positive inverse-solid-angle unit, e.g. sr-1")
    require(((uniq >= 4) & (uniq < 2**62)).all(), "invalid UNIQ value")
    # Decode with integer arithmetic even next to the highest order boundary.
    level = np.fromiter(((int(k).bit_length()-3)//2 for k in uniq), dtype=np.int64)
    depth = int(level.max())
    declared = header.get("MOCORDER", depth)
    require(type(declared) is int and depth <= declared <= 29, "invalid MOCORDER")
    nside = 1 << level
    index = uniq - 4 * nside**2
    # A nested pixel is one contiguous interval at the deepest represented level.
    # Compare before dropping any zero-density rows to catch all overlaps.
    width = 1 << (2 * (depth - level))
    start = index * width
    order = np.argsort(start)
    require((start[order[1:]] >= (start + width)[order[:-1]]).all(),
            "overlapping or duplicate UNIQ cells")
    area_sr = (math.pi / 3) / nside.astype(float)**2
    # The single unit conversion factor to sr^-1 cancels in normalization.
    return density, area_sr, index, nside, "nested", "U", uniq


def _fixed(hdu, cols, np, units):
    header = hdu.header
    require(header.get("INDXSCHM", "IMPLICIT") == "IMPLICIT"
            and not {"UNIQ", "PROBDENSITY"} & cols.keys(), "expected implicit PROB indexing")
    nside = header.get("NSIDE")
    require(type(nside) is int and nside > 0 and nside & (nside - 1) == 0,
            "NSIDE must be a positive power of two")
    count = 12 * nside**2
    require(count <= _MAX_CELLS, f"map exceeds {_MAX_CELLS} cells")
    require(header.get("FIRSTPIX", 0) == 0 and header.get("LASTPIX", count-1) == count-1
            and header.get("OBJECT") != "PARTIAL", "expected a full-sky PROB array")
    values = _field(hdu, cols, "PROB", ("E", "D"), vector=True).astype(float)
    require(values.size == count, "PROB length must be 12 * NSIDE^2")
    unit = units.Unit(cols["PROB"].unit or "")
    require(unit in (units.dimensionless_unscaled, units.pix**-1), "PROB needs mass per pixel")
    index = np.arange(count)
    ordering = header["ORDERING"]
    return values, 1.0, index, nside, ordering.lower(), ordering[0], index


def _pixels(hdu, size, np, units, healpix):
    cols = _columns(hdu, size)
    ordering = hdu.header.get("ORDERING")
    require(ordering in ("RING", "NESTED", "NUNIQ"), "unsupported HEALPix ORDERING")
    load = _multiorder if ordering == "NUNIQ" else _fixed
    values, area, index, nside, order, prefix, labels = load(hdu, cols, np, units)
    require(np.isfinite(values).all() and (values >= 0).all(),
            "probabilities must be finite and nonnegative")
    keep = values > 0
    require(keep.any(), "map has zero probability")
    # Rescale first to avoid overflow when accumulating unnormalized inputs.
    mass = ((values / values.max()) * area)[keep]
    mass /= math.fsum(mass)
    require((mass > 0).all(), "probability underflow")
    resolution = nside[keep] if ordering == "NUNIQ" else nside
    lon, lat = healpix.healpix_to_lonlat(index[keep], resolution, order=order)
    require(np.isfinite(lon.deg).all() and np.isfinite(lat.deg).all(),
            "non-finite HEALPix pixel center")
    return [dict(id=f"{prefix}{label}", ra_deg=float(ra) % 360, dec_deg=float(dec),
                 probability=float(weight))
            for label, ra, dec, weight in zip(labels[keep], lon.deg, lat.deg, mass)]


def read_skymap(path, map_id, release_ms):
    """Read a local .fits or .fits.gz file. See docs/skymap.md for accepted formats."""
    _id(map_id)
    integer(release_ms, "release_ms")
    try:
        import numpy as np
        from astropy import units
        from astropy.io import fits
        from astropy.io.fits.verify import VerifyError
        from astropy.utils.exceptions import AstropyWarning
        import astropy_healpix
    except ImportError as exc:
        raise ValueError("FITS sky maps require numpy, astropy and astropy-healpix") from exc

    try:
        raw = _payload(path)
        with warnings.catch_warnings():
            warnings.simplefilter("error", AstropyWarning)
            with fits.open(BytesIO(raw), memmap=False, disable_image_compression=True) as hdus:
                require(len(hdus) == 2 and hdus[0].header.get("NAXIS") == 0
                        and isinstance(hdus[1], fits.BinTableHDU),
                        "expected an empty primary HDU and one binary table")
                hdus.verify("exception")
                pixels = _pixels(hdus[1], len(raw), np, units, astropy_healpix)
    except (OSError, EOFError, zlib.error, ArithmeticError, KeyError, IndexError, TypeError,
            VerifyError, AstropyWarning) as exc:
        raise ValueError(f"invalid local FITS sky map: {exc}") from exc
    return {"id": map_id, "release_ms": release_ms, "pixels": pixels}
