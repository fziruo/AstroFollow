"""Validation for the prepared, JSON-native window contract."""
from datetime import datetime, timedelta
import hashlib
import json
import re

from .physics import PowerModel

SCENARIO = "astrofollow.scenario/v1"
RESULT = "astrofollow.result/v1"
VIEW = "astrofollow.view/v1"


def digest(obj):
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fields(obj, required, optional="", path="object"):
    require(type(obj) is dict, f"{path}: expected an object")
    missing = set(required.split()) - obj.keys()
    extra = obj.keys() - set((required + " " + optional).split())
    require(not missing, f"{path}: missing {missing}")
    require(not extra, f"{path}: unexpected {extra}")


def _id(x):
    require(isinstance(x, str) and re.fullmatch("[a-zA-Z0-9_-]{1,96}", x),
            f"invalid ID {x!r}")


def integer(x, name, low=0):
    require(type(x) is int and low <= x < 2**53, f"{name}: expected integer >= {low}")


def _real(x, name, low=0, high=1e12):
    require(type(x) in (int, float) and low <= x <= high, f"{name}: out of range")


def _windows(rows, horizon, label):
    require(type(rows) is list, f"{label}: expected a list of windows")
    prior = 0
    for pair in rows:
        require(type(pair) is list and len(pair) == 2, f"{label}: expected [start, end]")
        a, b = pair
        integer(a, label)
        integer(b, label)
        require(prior <= a < b <= horizon, f"{label}: unsorted, overlapping or invalid windows")
        prior = b


def _satellite(name, sat, horizon):
    _id(name)
    fields(sat, "role capacity_kb power attitude processor sunlit", path=name)
    _id(sat["role"])
    integer(sat["capacity_kb"], "capacity_kb", 1)
    power = sat["power"]
    fields(power, "capacity_wh initial_wh base_w solar_w slew_w radio_w cpu_w", path=name)
    for k, v in power.items():
        _real(v, k)
    _windows(sat["sunlit"], horizon, name + ".sunlit")
    require(PowerModel(power, sat["sunlit"], horizon).feasible([]),
            f"{name}: cannot sustain standby through the horizon")
    attitude = sat["attitude"]
    fields(attitude, "rate_deg_s accel_deg_s2 settle_ms", path=name)
    for k in ("rate_deg_s", "accel_deg_s2"):
        _real(attitude[k], k, low=1e-12)
    integer(attitude["settle_ms"], "settle_ms")
    cpu = sat["processor"]
    if cpu is not None:
        fields(cpu, "size_ratio fidelity", "rate_kb_s rate_kb_min", path=name)
        require(("rate_kb_s" in cpu) != ("rate_kb_min" in cpu),
                f"{name}: specify exactly one processor rate in kB/s or kB/min")
        integer(cpu.get("rate_kb_s", cpu.get("rate_kb_min")), "processor rate", 1)
        _real(cpu["size_ratio"], "size_ratio", low=1e-12, high=1)
        _real(cpu["fidelity"], "fidelity", high=1)


def _request(r, fleet, horizon):
    fields(r, "id source_class ra_deg dec_deg roll_deg release_ms close_ms "
           "exposure_ms exposure_w visits gap_ms volume_kb ttl_ms teams visibility",
           "event_id priority", path="request")
    _id(r["id"])
    _id(r["source_class"])
    if "event_id" in r:
        _id(r["event_id"])
    if "priority" in r:
        _real(r["priority"], "priority")
    _real(r["ra_deg"], "ra_deg", high=360)
    require(r["ra_deg"] < 360, "RA must be less than 360 degrees")
    _real(r["dec_deg"], "dec_deg", -90, 90)
    _real(r["roll_deg"], "roll_deg", -360, 360)
    _real(r["exposure_w"], "exposure_w")
    for key in ("release_ms", "gap_ms", "ttl_ms"):
        integer(r[key], key)
    for key in ("close_ms", "exposure_ms", "visits", "volume_kb"):
        integer(r[key], key, 1)
    require(r["release_ms"] < r["close_ms"] <= horizon, "invalid release window")
    require(horizon + r["ttl_ms"] < 2**53, "deadline out of range")
    require(type(r["teams"]) is list and r["teams"], "expected nonempty teams")
    groups = set()
    for team in r["teams"]:
        require(type(team) is list and team, "invalid team")
        for sat in team:
            _id(sat)
        group = frozenset(team)
        require(group <= fleet.keys() and len(group) == len(team) and group not in groups,
                "unknown satellite or duplicate team/member")
        groups.add(group)
    visible = r["visibility"]
    require(type(visible) is dict and visible.keys() == set().union(*groups),
            "visibility must cover precisely the eligible satellites")
    for sid, rows in visible.items():
        _windows(rows, horizon, r["id"] + "/" + sid)


def validate(scene: dict) -> None:
    """Require explicit units and sorted half-open intervals. Do not mutate inputs."""
    fields(scene, "schema run_id epoch_utc horizon_ms acquisition_ms continuation_ms "
           "lookahead_ms satellites stations links requests", "metadata extensions", path="scenario")
    require(scene["schema"] == SCENARIO, "unsupported scenario schema")
    _id(scene["run_id"])
    epoch = scene["epoch_utc"]
    require(type(epoch) is str and "T" in epoch and epoch.endswith("Z")
            and datetime.fromisoformat(epoch).utcoffset() == timedelta(0),
            "epoch_utc must be an ISO UTC date and time ending in Z")
    for key in ("acquisition_ms", "continuation_ms", "lookahead_ms"):
        integer(scene[key], key)
    require(scene["continuation_ms"] <= scene["acquisition_ms"], "invalid session times")
    horizon = scene["horizon_ms"]
    integer(horizon, "horizon_ms", 1)
    fleet = scene["satellites"]
    require(isinstance(fleet, dict) and fleet, "empty fleet")
    for sid, sat in fleet.items():
        _satellite(sid, sat, horizon)
    stations = scene["stations"]
    require(type(stations) is dict, "invalid station map")
    for name, station in stations.items():
        _id(name)
        fields(station, "reserved", path=name)
        _windows(station["reserved"], horizon, name + ".reserved")
    require(type(scene["links"]) is list, "invalid links")
    seen = set()
    for link in scene["links"]:
        fields(link, "sat station rate_kb_s windows", path="link")
        sid, ground = link["sat"], link["station"]
        _id(sid)
        _id(ground)
        require(sid in fleet and ground in stations and (sid, ground) not in seen,
                "unknown endpoint or duplicate link")
        seen.add((sid, ground))
        integer(link["rate_kb_s"], "link rate", 1)
        _windows(link["windows"], horizon, f"link {sid}/{ground}")
    require(type(scene["requests"]) is list, "invalid requests")
    ids = set()
    for r in scene["requests"]:
        _request(r, fleet, horizon)
        require(r["id"] not in ids, "duplicate request ID")
        ids.add(r["id"])
    require(type(scene.get("metadata", {})) is dict, "metadata must be an object")
    if "extensions" in scene:
        from . import extensions
        extensions.validate(scene)
    digest(scene)


def advisories(scene):
    """Offline, necessary checks only. Never filter a request or alter the menu."""
    from .resources import intersection

    warnings = []
    if scene["links"] and scene["lookahead_ms"] < scene["acquisition_ms"]:
        warnings.append({"code": "no_initial_acquisition"})
    for r in scene["requests"]:
        reasons = []
        span = r["close_ms"] - r["release_ms"]
        exp, n = r["exposure_ms"], r["visits"]
        if n * exp + (n-1) * r["gap_ms"] > span:
            reasons.append("too_short_for_requested_visits")
        enough_space = False
        for team in r["teams"]:
            if any(scene["satellites"][sid]["capacity_kb"] < r["volume_kb"] for sid in team):
                continue
            enough_space = True
            windows = [(r["release_ms"], r["close_ms"])]
            for sid in team:
                windows = list(intersection(windows, r["visibility"][sid]))
            if any(b - a >= exp for a, b in windows):
                break
        else:
            reasons.append("no_common_exposure_window" if enough_space else "product_too_large")
        warnings.extend({"code": reason, "request": r["id"]} for reason in reasons)
    return warnings
