"""Account for multiple science targets in a circular field of view."""

from ..schema import _id, _real, fields, integer, require
from .common import inside


def validate(config, scene):
    """Validate target demands. The extension dispatcher checks the pointing map."""
    fields(config, "pointings targets", path="fields")
    targets = config["targets"]
    require(type(targets) is list and targets, "fields.targets must be a nonempty array")
    ids = set()
    for row in targets:
        fields(row, "id ra_deg dec_deg release_ms close_ms visits gap_ms min_exposure_ms",
               path="field target")
        _id(row["id"])
        require(row["id"] not in ids, "duplicate field target ID")
        ids.add(row["id"])
        _real(row["ra_deg"], "ra_deg", high=360)
        require(row["ra_deg"] < 360, "ra_deg must be less than 360")
        _real(row["dec_deg"], "dec_deg", -90, 90)
        for key in ("release_ms", "gap_ms"):
            integer(row[key], key)
        for key in ("close_ms", "visits", "min_exposure_ms"):
            integer(row[key], key, 1)
        require(row["release_ms"] < row["close_ms"] <= scene["horizon_ms"],
                "invalid field target release window")


def _eligible(row, start, end):
    """The entire exposure must fit. Short exposures cannot be coadded."""
    return (row["observed"] < row["visits"]
            and row["next_eligible_ms"] <= start
            and end <= row["close_ms"]
            and end - start >= row["min_exposure_ms"])


def _summary(rows):
    return dict(
        targets=len(rows),
        requested_visits=sum(r["visits"] for r in rows),
        observed_visits=sum(r["observed"] for r in rows),
        delivered_visits=sum(r["delivered"] for r in rows),
        on_time_visits=sum(r["on_time"] for r in rows),
        completed_targets=sum(r["observed"] == r["visits"] for r in rows),
        delivered_targets=sum(r["delivered"] == r["visits"] for r in rows),
        on_time_targets=sum(r["on_time"] == r["visits"] for r in rows),
    )


def evaluate(config, requests, completed, now_ms, options):
    """Return released target progress and annotate each candidate independently.

    Completed joint exposures have one event each, with delivery flags computed
    for the entire team by the caller. Neither flag participates in attribution.
    """
    pointings = {rid: radius for rid, radius in sorted(config["pointings"].items())
                 if requests[rid]["release_ms"] <= now_ms}
    rows = [dict(t, observed=0, delivered=0, on_time=0, next_eligible_ms=t["release_ms"])
            for t in config["targets"] if t["release_ms"] <= now_ms]
    rows.sort(key=lambda row: row["id"])
    coverage = {}

    def beneficiaries(action):
        rid = action["request"]
        if rid not in coverage:
            coverage[rid] = [row for row in rows if inside(requests[rid], row, pointings[rid])]
        start, end = action["start_ms"], action["end_ms"]
        return (row for row in coverage[rid] if _eligible(row, start, end))

    credits = []
    # Resolve ties by recorded event number. New deliveries cannot reassign
    # an already credited visit to a competing exposure in an overlapping field.
    finished = (a for a in completed if a["request"] in pointings and a["end_ms"] <= now_ms)
    for action in sorted(finished, key=lambda a: (a["end_ms"], a["start_ms"], a["event"])):
        for row in beneficiaries(action):
            row["observed"] += 1
            row["delivered"] += int(action["delivered"])
            row["on_time"] += int(action["on_time"])
            row["next_eligible_ms"] = action["end_ms"] + row["gap_ms"]
            credits.append(dict(target=row["id"], pointing=action["request"],
                                event=action["event"], start_ms=action["start_ms"],
                                end_ms=action["end_ms"], delivered=action["delivered"],
                                on_time=action["on_time"]))

    candidates = options.values() if isinstance(options, dict) else options
    for option in candidates or ():
        if option["kind"] == "expose" and option["request"] in pointings:
            option["fields"] = dict(radius_deg=pointings[option["request"]],
                                    targets=[row["id"] for row in beneficiaries(option)])

    for row in rows:
        earliest = max(now_ms, row["next_eligible_ms"])
        row["next_eligible_ms"] = (
            earliest if _eligible(row, earliest, earliest + row["min_exposure_ms"]) else None
        )
    return dict(pointings=pointings, targets=rows, credits=credits, summary=_summary(rows))


def revisit_wakes(snapshot, requests, options, now_ms):
    """Recheck an offered team early enough to slew into a tight revisit."""
    waiting = [row for row in snapshot["targets"]
               if row["next_eligible_ms"] is not None and row["next_eligible_ms"] > now_ms]
    if not waiting:
        return
    for option in options:
        if "fields" not in option:
            continue
        r = requests[option["request"]]
        setup = max(option["setup_ms"].values())
        for row in waiting:
            start = row["next_eligible_ms"]
            end = start + r["exposure_ms"]
            if (option["start_ms"] < start and start - setup > now_ms
                    and end <= r["close_ms"] and _eligible(row, start, end)
                    and inside(r, row, option["fields"]["radius_deg"])):
                yield start - setup
