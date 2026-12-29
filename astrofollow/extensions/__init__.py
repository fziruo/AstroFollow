"""Optional sky coverage layers. Physical actions always refer to request IDs."""
from collections import defaultdict

from ..schema import _real, fields as check_fields, require


def _model(name):
    if name == "fields":
        from . import fields
        return fields
    if name == "gw":
        from . import gw
        return gw
    raise ValueError(f"unknown extension {name}")


def validate(scene):
    layers = scene["extensions"]
    check_fields(layers, "", "fields gw", path="extensions")
    require(layers, "omit extensions when no model is enabled")
    available = {r["id"] for r in scene["requests"]}
    for name, config in layers.items():
        check_fields(config, "pointings " + ("targets" if name == "fields" else "maps"),
                     path=name)
        pointings = config["pointings"]
        require(type(pointings) is dict and pointings, f"{name}: missing pointings")
        for rid, radius in pointings.items():
            require(rid in available, f"{name}: unknown or shared pointing {rid!r}")
            available.remove(rid)
            _real(radius, "radius_deg", high=90)
            require(radius > 0, "radius_deg must be positive")
        _model(name).validate(config, scene)


def releases(layers):
    """Internal clock events. No advance warning of a future alert or map."""
    for t in layers.get("fields", {}).get("targets", []):
        yield t["release_ms"]
        yield t["close_ms"]
    for m in layers.get("gw", {}).get("maps", []):
        yield m["release_ms"]


def _completed(actions, products, now):
    groups = defaultdict(list)
    for product in products:
        groups[product["request"], product["visit"]].append(product)
    rows = []
    for action in actions:
        if action["kind"] != "expose" or action["end_ms"] > now:
            continue
        group = groups[action["request"], action["visit"]]
        require(len(group) == len(action["team"]), "missing exposure product")
        delivered = all(p["delivered_ms"] is not None and p["delivered_ms"] <= now
                        for p in group)
        timely = delivered and all(p["delivered_ms"] <= p["deadline_ms"] for p in group)
        rows.append(dict(action, delivered=delivered, on_time=timely))
    return sorted(rows, key=lambda row: (row["end_ms"], row["start_ms"], row["event"]))


def evaluate(layers, requests, actions, products, now, options):
    """Annotate only copies of options. Completed records are shared across layers."""
    rows = _completed(actions, products, now)
    return {key: _model(key).evaluate(config, requests, rows, now, options)
            for key, config in layers.items()}


def report(scene, actions, products):
    """Derive the final snapshot from exposure and delivery ledgers."""
    requests = {r["id"]: r for r in scene["requests"]}
    return evaluate(scene["extensions"], requests, actions, products, scene["horizon_ms"], [])
