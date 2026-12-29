"""Create synthetic, circular Walker Delta orbits for local experiments."""

from datetime import datetime, timedelta
from math import isfinite, radians, sqrt
import re

from .schema import fields, integer, require

__all__ = ["build_constellation"]


def _epoch(text):
    """Round to a TLE day tick before export, including a possible year carry."""
    require(isinstance(text, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z",
        text), "epoch_utc must be an ISO UTC timestamp ending in Z")
    try:
        instant = datetime.fromisoformat(text[:-1])
    except ValueError as exc:
        raise ValueError("invalid epoch_utc date or time") from exc
    require(1957 <= instant.year <= 2056, "epoch_utc outside TLE years 1957..2056")
    day = instant.replace(hour=0, minute=0, second=0, microsecond=0)
    delta = instant - day
    # A day field has eight decimals, one tick is 864 microseconds.
    ticks = (delta.seconds * 1_000_000 + delta.microseconds + 432) // 864
    if ticks == 100_000_000:
        day += timedelta(days=1)
        require(day.year <= 2056, "epoch_utc rounds outside the TLE year range")
        ticks = 0
    return (day - datetime(1949, 12, 31)).days + ticks / 100_000_000


def _settings(config):
    fields(config, "epoch_utc planes satellites_per_plane altitude_km inclination_deg",
           "raan_deg phase_deg phasing roles first_id", path="constellation")
    cfg = dict(raan_deg=0, phase_deg=0, phasing=0, roles=["A"], first_id=90001)
    cfg.update(config)
    for name in ("planes", "satellites_per_plane", "first_id"):
        integer(cfg[name], name, 1)
    total = cfg["planes"] * cfg["satellites_per_plane"]
    require(cfg["first_id"] + total - 1 <= 99999, "catalog numbers must fit five digits")
    integer(cfg["phasing"], "phasing")
    require(cfg["phasing"] < cfg["planes"], "phasing must be less than planes")
    roles = cfg["roles"]
    require(isinstance(roles, list) and roles and
            all(isinstance(r, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", r) for r in roles),
            "roles must be a nonempty list of role IDs")
    for name, low, high in (("altitude_km", 150, 50000), ("inclination_deg", 0, 180),
                            ("raan_deg", 0, 360), ("phase_deg", 0, 360)):
        n = cfg[name]
        require(type(n) in (float, int) and low <= n <= high, f"{name} outside [{low}, {high}]")
    cfg["inclination_deg"] = abs(round(cfg["inclination_deg"], 4))  # canonicalize -0.0
    require(cfg["planes"] == 1 or 0 < cfg["inclination_deg"] < 180,
            "equatorial inclination after TLE rounding requires a single plane")
    return cfg, _epoch(cfg["epoch_utc"])


def _angle(degrees):
    # TLE angles have four decimal places. Avoid a rounded value of 360.
    return radians(round(degrees % 360, 4) % 360)


def build_constellation(config: dict) -> dict:
    """Return epoch_utc, TLE pairs and role labels keyed by S001, S002, ...

    The optional sgp4 package is loaded only after validating the inputs.
    See docs/constellation.md for units, defaults and the phasing convention.
    """
    cfg, epoch = _settings(config)
    try:
        from sgp4.api import Satrec, WGS72
        from sgp4.earth_gravity import wgs72
        from sgp4.exporter import export_tle
        from sgp4.io import verify_checksum
    except ImportError as exc:
        raise ValueError("Constellation generation needs sgp4. Install the orbit extra.") from exc

    planes, slots = cfg["planes"], cfg["satellites_per_plane"]
    total = planes * slots
    radius = wgs72.radiusearthkm + cfg["altitude_km"]
    motion = 60 * sqrt(wgs72.mu / radius**3)  # radians per minute
    inclination = radians(cfg["inclination_deg"])
    orbits, roles, seen = {}, {}, set()
    for index in range(total):
        plane, slot = divmod(index, slots)
        sid = f"S{index+1:03d}"
        catalog_id = cfg["first_id"] + index
        node = _angle(cfg["raan_deg"] + 360 * plane / planes)
        phase = _angle(cfg["phase_deg"] + 360 * (slot*planes + plane*cfg["phasing"]) / total)
        record = Satrec()
        # Zero drag, derivatives, eccentricity and argument of perigee.
        record.sgp4init(WGS72, "i", catalog_id, epoch, 0, 0, 0, 0, 0,
                        inclination, phase, motion, node)
        lines = list(export_tle(record))
        require(len(lines) == 2 and all(
            len(line) == 69 and line.isascii() and line.isprintable() and line[-1].isdigit()
            and line.startswith(f"{number} {catalog_id:05d}")
            for number, line in enumerate(lines, 1)), f"{sid}: invalid TLE fields")
        verify_checksum(*lines)

        # Validate the serialized orbit, not just the unrounded input.
        parsed = Satrec.twoline2rv(*lines, WGS72)
        error, position, velocity = parsed.sgp4(parsed.jdsatepoch, parsed.jdsatepochF)
        state = (*position, *velocity)
        require(error == 0 and all(map(isfinite, state)), f"{sid}: SGP4 failed at epoch")
        require(state not in seen, f"{sid}: duplicate orbit state")
        seen.add(state)
        orbits[sid] = lines
        roles[sid] = cfg["roles"][slot % len(cfg["roles"])]
    return {"epoch_utc": cfg["epoch_utc"], "orbits": orbits, "roles": roles}
