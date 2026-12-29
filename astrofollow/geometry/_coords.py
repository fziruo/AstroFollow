"""Optional SGP4 and Astropy backend, imported by prepare() only."""

from contextlib import contextmanager
from itertools import groupby
from math import cos, radians, sin

import astropy
import astropy_iers_data
from astropy import units as u
from astropy.coordinates import (
    GCRS, ICRS, ITRS, TEME, CartesianRepresentation, EarthLocation,
    UnitSphericalRepresentation, get_body, get_sun, solar_system_ephemeris,
)
from astropy.time import Time, TimeDelta
from astropy.utils import iers
import numpy as np
import sgp4
from sgp4.api import Satrec, SGP4_ERRORS
from sgp4.earth_gravity import wgs72
from sgp4.io import twoline2rv, verify_checksum

from ._roll import solar_roll
from ._sampling import calendars


@contextmanager
def _offline(source="B"):
    # Astropy uses process-wide science state. Leave all caller settings intact.
    with iers.conf.set_temp("auto_download", False):
        table = (iers.IERS_A.open(iers.IERS_A_FILE) if source == "A"
                 else iers.IERS_B.open(iers.IERS_B_FILE))
        with iers.earth_orientation_table.set(table), solar_system_ephemeris.set("builtin"):
            yield table


def _orbit(sid, lines):
    try:
        verify_checksum(*lines)
        # The pure Python parser checks fixed columns before the native parser.
        twoline2rv(*lines, wgs72)
        return Satrec.twoline2rv(*lines)
    except (ValueError, ArithmeticError, IndexError, TypeError) as exc:
        raise ValueError(f"{sid}: invalid TLE or checksum ({exc})") from exc


def _positions(record, times, sid):
    errors, km, _ = record.sgp4_array(times.utc.jd1, times.utc.jd2)
    if errors.any():
        i = int(np.flatnonzero(errors)[0])
        raise ValueError(f"{sid}: SGP4 failed at {times[i].utc.isot}: "
                         f"{SGP4_ERRORS.get(int(errors[i]), 'unknown error')}")
    if not np.isfinite(km).all():
        raise ValueError(f"{sid}: non-finite SGP4 position")
    teme = TEME(CartesianRepresentation(km.T * u.km), obstime=times)
    earth_fixed = teme.transform_to(ITRS(obstime=times))
    celestial = earth_fixed.transform_to(GCRS(obstime=times))
    return (earth_fixed.cartesian.xyz.to_value(u.km).T,
            celestial.cartesian.xyz.to_value(u.km).T)


def _site(site):
    lon = radians(site["lon_deg"])
    lat = radians(site["lat_deg"])
    location = EarthLocation.from_geodetic(
        site["lon_deg"] * u.deg, site["lat_deg"] * u.deg, site["height_m"] * u.m,
        ellipsoid="WGS84",
    )
    origin = np.array([c.to_value(u.km) for c in location.geocentric])
    up = np.array([cos(lat)*cos(lon), cos(lat)*sin(lon), sin(lat)])
    return origin, up, sin(radians(site["min_elevation_deg"]))


def _unit(vectors):
    return vectors / np.linalg.norm(vectors, axis=-1, keepdims=True)


def _dot(a, b):
    return np.einsum("...i,...i->...", a, b).clip(-1.0, 1.0)


def _mask_vectors(position, sun, moon, radius):
    """GCRS rays as seen from the satellite, including lunar parallax."""
    distance = np.linalg.norm(position, axis=-1)
    if np.any(distance <= radius):
        raise ValueError("satellite is inside the configured Earth model")
    return (-_unit(position), np.arcsin(radius / distance),
            _unit(sun - position), _unit(moon - position))


def _sun_at(epoch, offsets):
    times = epoch + TimeDelta(np.asarray(offsets, dtype=np.float64) / 1000.0, format="sec")
    return times, get_sun(times).cartesian.xyz.to_value(u.km).T


def _set_rolls(requests, rule, epoch, orbits, radius):
    sid = rule["reference_sat"]
    when = rule.get("epoch", "release")
    offset = rule.get("offset_deg", 0)
    pending = [r for r in requests if "roll_deg" not in r]
    if pending:
        instants = [r["release_ms"] if when == "release" else 0 for r in pending]
        unique = sorted(set(instants))
        times, sun = _sun_at(epoch, unique)
        _, satellite = _positions(orbits[sid], times, sid)
        if np.any(np.linalg.norm(satellite, axis=-1) <= radius):
            raise ValueError(f"{sid}: reference satellite is inside the configured Earth model")
        # Drop distance before the frame change. The requested quantity is
        # a direction at the observer, not the Sun's barycentric position.
        rays = CartesianRepresentation((sun - satellite).T * u.km)
        sky = GCRS(rays.represent_as(UnitSphericalRepresentation), obstime=times)
        directions = dict(zip(unique, sky.transform_to(ICRS()).cartesian.xyz.value.T))
        for request, t in zip(pending, instants):
            request["roll_deg"] = solar_roll(request, directions[t], offset)
    return dict(mode="solar", model="ICRS projected Sun aligned with +Z before offset",
                reference_sat=sid, epoch=when, offset_deg=offset,
                generated_ids=[r["id"] for r in pending])


def _evaluate(offsets, keys, epoch, orbits, sites, directions, params):
    times, sun = _sun_at(epoch, offsets)
    moon = get_body("moon", times, ephemeris="builtin").cartesian.xyz.to_value(u.km).T
    rays = {}
    result = {}
    for sid, tests in groupby(sorted(keys), key=lambda key: key[0]):
        fixed, celestial = _positions(orbits[sid], times, sid)
        nadir, limb, solar, lunar = _mask_vectors(celestial, sun, moon, params["earth_radius_km"])
        for key in tests:
            _, kind, name = key
            if kind == "light":
                # Point-source shadow, without the pointing avoidance margin.
                result[key] = _dot(solar, nadir) < np.cos(limb)
            elif kind == "contact":
                station, up, cutoff = sites[name]
                result[key] = _dot(_unit(fixed - station), up) >= cutoff
            else:
                if name not in rays:
                    direction = directions[name].transform_to(GCRS(obstime=times))
                    rays[name] = _unit(direction.cartesian.xyz.value.T)
                ray = rays[name]
                result[key] = (
                    (_dot(ray, nadir) < np.cos(np.minimum(
                        np.pi, limb + radians(params["earth_margin_deg"]))))
                    & (_dot(ray, solar) <= cos(radians(params["sun_avoid_deg"])))
                    & (_dot(ray, lunar) <= cos(radians(params["moon_avoid_deg"])))
                )
    return result


def compile_windows(scene, config):
    params = config["geometry"]
    orbits = {s: _orbit(s, lines) for s, lines in config["orbits"].items()}
    sites = {name: _site(site) for name, site in config["sites"].items()}
    directions = {r["id"]: ICRS(ra=r["ra_deg"] * u.deg, dec=r["dec_deg"] * u.deg)
                  for r in scene["requests"]}
    keys = [(sid, "light", None) for sid in orbits]
    keys += [(link["sat"], "contact", link["station"]) for link in scene["links"]]
    keys += [(sid, "target", r["id"]) for r in scene["requests"] for sid in r["visibility"]]
    horizon = scene["horizon_ms"]

    source = params.get("iers_table", "B")
    with _offline(source) as table:
        epoch = Time(scene["epoch_utc"], format="isot", scale="utc")
        last = epoch + TimeDelta(horizon / 1000, format="sec")
        limits = table["MJD"][[0, -1]].to_value(u.day)
        if epoch.utc.mjd < limits[0] or last.utc.mjd >= limits[1]:
            raise ValueError(f"epoch and horizon must lie within the local IERS-{source} table "
                             f"(UTC MJD {limits[0]:.0f} to <{limits[1]:.0f})")
        predicted = any(query(last, return_status=True)[-1] == iers.FROM_IERS_A_PREDICTION
                        for query in (table.ut1_utc, table.pm_xy))

        def evaluate(offsets, active):
            return _evaluate(offsets, active, epoch, orbits, sites, directions, params)

        extra = {}
        if "roll" in config:
            extra["roll"] = _set_rolls(scene["requests"], config["roll"], epoch, orbits,
                                       params["earth_radius_km"])
        windows = calendars(keys, horizon, params["step_ms"], params["refine_ms"], evaluate)
    return windows, {
        **extra,
        "astropy": astropy.__version__,
        "sgp4": sgp4.__version__,
        "numpy": np.__version__,
        f"iers_{source.lower()}": astropy_iers_data.__version__,
        "iers_predictions": predicted,
        "target_frame": "ICRS",
        "shadow": "point-source",
        "sampling": "bracketed edges, inward rounding; sub-step transitions can be missed",
    }
