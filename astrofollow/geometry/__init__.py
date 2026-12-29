"""Prepare observation, illumination and contact calendars from local TLEs.

Optional numerical dependencies load only when prepare() is called.
"""

from copy import deepcopy
from math import isfinite

from ..schema import digest, validate

__all__ = ["prepare"]


def _keys(obj, expected, label, optional=()):
    if not isinstance(obj, dict) or set(obj).difference(optional) != set(expected):
        extra = f", optional: {sorted(optional)}" if optional else ""
        raise ValueError(f"{label} required keys: {sorted(expected)}{extra}")


def _bounded(value, low, high, label):
    if type(value) not in (int, float) or not low <= value <= high or not isfinite(value):
        raise ValueError(f"{label} outside [{low}, {high}]")


def _empty(row, key, generated):
    if not isinstance(row, dict) or key in row:
        raise ValueError(f"omit {key} from the geometry template; it will be computed")
    row[key] = generated


def _template(config):
    _keys(config, ("scenario", "orbits", "sites", "geometry"), "geometry input",
          optional=("roll",))
    g = config["geometry"]
    _keys(g, ("step_ms", "refine_ms", "earth_radius_km", "earth_margin_deg",
              "sun_avoid_deg", "moon_avoid_deg"), "geometry", optional=("iers_table",))
    if g.get("iers_table", "B") not in ("A", "B"):
        raise ValueError("iers_table must be A or B")
    for key in ("step_ms", "refine_ms"):
        if type(g[key]) is not int or g[key] <= 0:
            raise ValueError(f"{key} must be a positive integer")
    if g["refine_ms"] > g["step_ms"]:
        raise ValueError("refine_ms cannot exceed step_ms")
    _bounded(g["earth_radius_km"], 1, 100000, "Earth radius in km")
    for key in ("earth_margin_deg", "sun_avoid_deg", "moon_avoid_deg"):
        _bounded(g[key], 0, 180, key)

    scene = deepcopy(config["scenario"])
    if not isinstance(scene, dict):
        raise ValueError("scenario must be an object")
    if "roll" in config:
        rule = config["roll"]
        _keys(rule, ("mode", "reference_sat"), "roll", optional=("epoch", "offset_deg"))
        if rule["mode"] != "solar":
            raise ValueError("roll.mode must be solar")
        if rule.get("epoch", "release") not in ("release", "scene"):
            raise ValueError("roll.epoch must be release or scene")
        _bounded(rule.get("offset_deg", 0), -360, 360, "roll.offset_deg")
    missing_roll = []
    try:
        for satellite in scene["satellites"].values():
            _empty(satellite, "sunlit", [[0, scene["horizon_ms"]]])
        for link in scene["links"]:
            _empty(link, "windows", [])
        for request in scene["requests"]:
            members = {s for team in request["teams"] for s in team}
            _empty(request, "visibility", {s: [] for s in sorted(members)})
            if "roll" in config and "roll_deg" not in request:
                # Validate all other fields before invoking the orbital backend.
                missing_roll.append(request)
                request["roll_deg"] = 0
    except (AttributeError, TypeError, KeyError) as exc:
        raise ValueError("invalid scenario template") from exc
    validate(scene)
    for request in missing_roll:
        del request["roll_deg"]
    if "roll" in config:
        sid = config["roll"]["reference_sat"]
        if not isinstance(sid, str) or sid not in scene["satellites"]:
            raise ValueError("roll.reference_sat must name a satellite in this scene")
    _keys(config["orbits"], scene["satellites"], "orbits")
    _keys(config["sites"], scene["stations"], "sites")
    for sid, lines in config["orbits"].items():
        if (not isinstance(lines, list) or len(lines) != 2
                or not all(isinstance(line, str) and line.isascii() and line.isprintable()
                           and len(line) == 69
                           and line[-1].isdigit() and line.startswith(f"{i} ")
                           for i, line in enumerate(lines, 1))
                or lines[0][2:7] != lines[1][2:7]):
            raise ValueError(f"{sid}: expected two 69-column TLE lines for the same satellite")
    for gid, site in config["sites"].items():
        _keys(site, ("lon_deg", "lat_deg", "height_m", "min_elevation_deg"), gid)
        _bounded(site["lon_deg"], -180, 180, "longitude")
        _bounded(site["lat_deg"], -90, 90, "latitude")
        _bounded(site["height_m"], -1000, 100000, "station height in m")
        _bounded(site["min_elevation_deg"], 0, 90, "minimum elevation")
    return scene


def prepare(config: dict) -> dict:
    """Build a ready-to-simulate scenario from an orbit template, leaving it intact."""
    scene = _template(config)
    try:
        from ._coords import compile_windows
    except ImportError as exc:
        raise ValueError("Orbit preparation needs astropy, numpy and sgp4. "
                         "Install the optional orbit dependencies.") from exc
    windows, provenance = compile_windows(scene, config)
    for sid, sat in scene["satellites"].items():
        sat["sunlit"] = windows[sid, "light", None]
    for link in scene["links"]:
        link["windows"] = windows[link["sat"], "contact", link["station"]]
    for request in scene["requests"]:
        for sid in request["visibility"]:
            request["visibility"][sid] = windows[sid, "target", request["id"]]

    metadata = scene.setdefault("metadata", {})
    if "geometry" in metadata:
        raise ValueError("metadata.geometry is reserved for generated provenance")
    metadata["geometry"] = dict(
        backend="sgp4-astropy/v1",
        parameters=deepcopy(config["geometry"]),
        input_sha256=digest(config),
        **provenance,
    )
    validate(scene)
    return scene
