"""Probability coverage for a sequence of discrete sky localizations."""

from math import fsum, isclose

from ..schema import _id, _real, fields, integer, require
from .common import inside


def validate(config, scene):
    """Validate a GW localization history against the prepared requests."""
    fields(config, "pointings maps", path="gw")
    maps = config["maps"]
    require(type(maps) is list and maps, "gw.maps must be a nonempty array")
    previous = -1
    seen = set()
    for row in maps:
        fields(row, "id release_ms pixels", path="gw map")
        _id(row["id"])
        require(row["id"] not in seen, "duplicate gw map ID")
        seen.add(row["id"])
        release = row["release_ms"]
        integer(release, "gw map release_ms")
        require(previous < release <= scene["horizon_ms"],
                "gw map releases must increase strictly within the horizon")
        previous = release
        pixels = row["pixels"]
        require(type(pixels) is list and pixels, "gw pixels must be a nonempty array")
        ids = set()
        for pixel in pixels:
            fields(pixel, "id ra_deg dec_deg probability", path="gw pixel")
            _id(pixel["id"])
            require(pixel["id"] not in ids, "duplicate pixel ID in gw map")
            ids.add(pixel["id"])
            _real(pixel["ra_deg"], "gw ra_deg", high=360)
            require(pixel["ra_deg"] < 360, "gw RA must be less than 360 degrees")
            _real(pixel["dec_deg"], "gw dec_deg", -90, 90)
            _real(pixel["probability"], "gw probability", high=1)
        total = fsum(pixel["probability"] for pixel in pixels)
        require(isclose(total, 1, abs_tol=1e-9, rel_tol=0),
                "gw probability masses must sum to 1")

    pointings = config["pointings"]
    require(type(pointings) is dict and pointings, "gw requires a pointing")
    releases = {r["id"]: r["release_ms"] for r in scene["requests"]}
    for rid, radius in pointings.items():
        require(rid in releases, f"unknown gw pointing {rid}")
        _real(radius, "gw radius", high=90)
        require(radius > 0, "gw radius must be positive")
        require(releases[rid] >= maps[0]["release_ms"],
                f"gw pointing {rid} precedes the first map")


class _Projection:
    """Each map has its own sample space, even if some pixel IDs are reused."""

    def __init__(self, row, requests, radii):
        self.row = row
        self.requests = requests
        self.radii = radii
        self.weights = {p["id"]: p["probability"] for p in row["pixels"]}
        self.total = fsum(self.weights.values())
        self.footprints = {}

    def footprint(self, rid):
        if rid not in self.footprints:
            center, radius = self.requests[rid], self.radii[rid]
            self.footprints[rid] = {
                p["id"] for p in self.row["pixels"] if inside(center, p, radius)
            }
        return self.footprints[rid]

    def union(self, pointings):
        covered = set()
        for rid in pointings:
            covered.update(self.footprint(rid))
        return covered

    def mass(self, pixels):
        return fsum(self.weights[k] for k in pixels) / self.total

    def measure(self, rid, covered):
        footprint = self.footprint(rid)
        return dict(map_id=self.row["id"], coverage_probability=self.mass(footprint),
                    marginal_probability=self.mass(footprint - covered))


def evaluate(config, requests, completed, now_ms, options):
    """Compute coverage as of now and annotate each eligible exposure in place.

    Delivery flags on completed exposures refer to the current snapshot.
    The historical exposure gain uses the map available at exposure end.
    """
    pointings = {rid: radius for rid, radius in sorted(config["pointings"].items())
                 if requests[rid]["release_ms"] <= now_ms}
    maps = [m for m in config["maps"] if m["release_ms"] <= now_ms]
    actions = sorted((a for a in completed
                      if a["request"] in pointings and a["end_ms"] <= now_ms),
                     key=lambda a: (a["end_ms"], a["start_ms"], a["event"]))
    summary = dict(exposures=0, covered_probability=0.0, delivered_probability=0.0,
                   on_time_probability=0.0)
    exposures, updates = [], []
    report = dict(map=None, pointings=pointings, summary=summary,
                  exposures=exposures, updates=updates)
    if not maps:
        return report

    observed, delivered, on_time = set(), set(), set()
    cursor = 0
    previous = 0.0
    for i, row in enumerate(maps):
        # Reproject only exposures completed strictly before this update.
        # A simultaneous completion will be attributed to the new map.
        projection = _Projection(row, requests, pointings)
        covered = projection.union(observed)
        reprojected = projection.mass(covered)
        updates.append(dict(map_id=row["id"], release_ms=row["release_ms"],
                            previous_probability=previous,
                            reprojected_probability=reprojected,
                            delta_probability=reprojected - previous))
        stop = maps[i+1]["release_ms"] if i+1 < len(maps) else now_ms + 1
        while cursor < len(actions) and actions[cursor]["end_ms"] < stop:
            a = actions[cursor]
            rid = a["request"]
            exposures.append(dict(event=a["event"], request=rid, end_ms=a["end_ms"],
                                  delivered=a["delivered"], on_time=a["on_time"],
                                  **projection.measure(rid, covered)))
            observed.add(rid)
            covered.update(projection.footprint(rid))
            if a["delivered"]:
                delivered.add(rid)
            if a["on_time"]:
                on_time.add(rid)
            cursor += 1
        previous = projection.mass(covered)

    report["map"] = dict(row, pixels=[dict(p) for p in row["pixels"]])
    summary.update(exposures=len(exposures), covered_probability=previous,
                   delivered_probability=projection.mass(projection.union(delivered)),
                   on_time_probability=projection.mass(projection.union(on_time)))

    # All options see the same completed union, independent of their order.
    annotations = {}
    candidates = options.values() if isinstance(options, dict) else options
    for option in candidates or ():
        if option["kind"] == "expose" and option["request"] in pointings:
            rid = option["request"]
            if rid not in annotations:
                annotations[rid] = projection.measure(rid, covered)
            option["gw"] = dict(annotations[rid])
    return report
