"""Factual outcomes. Scientific utility is intentionally delegated to the caller."""
from collections import Counter, defaultdict
from statistics import median

from .schema import digest, require


def _ratio(n, d):
    return n/d if d else None


def _timing(values):
    if not values:
        return None
    return dict(min_ms=min(values), median_ms=median(values), max_ms=max(values))


def _available(windows, reserved):
    """A station can receive when at least one link is open and no booking is active."""
    edges = defaultdict(Counter)
    for kind, slots in (("visible", windows), ("blocked", reserved)):
        for start, end in slots:
            edges[start][kind] += 1
            edges[end][kind] -= 1
    active = Counter()
    previous = available = 0
    for t in sorted(edges):
        if active["visible"] and not active["blocked"]:
            available += t - previous
        active.update(edges[t])
        previous = t
    return available


def _station(available, used, sent):
    return dict(available_ms=available, used_ms=used, sent_kb=sent,
                utilization=_ratio(used, available))


def _team_stats(visits):
    histograms = {}
    for visit in visits:
        size = visit["products"]
        if size not in histograms:
            histograms[size] = [0] * (size + 1)
        histograms[size][visit["on_time"]] += 1
    return {
        str(size): dict(visits=sum(hist), on_time_histogram=hist,
                        complete_on_time_visits=hist[-1],
                        complete_on_time_rate=_ratio(hist[-1], sum(hist)))
        for size, hist in sorted(histograms.items())
    }


def metrics(scenario, result):
    """Summarize a trusted trace. Call verify first on data received from others."""
    require(result["scenario_sha256"] == digest(scenario), "different input scenario")
    requests = {r["id"]: r for r in scenario["requests"]}
    summary = {r["request"]: r for r in result["summary"]}
    horizon = scenario["horizon_ms"]
    visits = {}
    first = {}
    station_time = Counter()
    station_kb = Counter()
    usage = defaultdict(Counter)
    generated_kb = saved_kb = 0
    for a in result["actions"]:
        start, end, rid = a["start_ms"], a["end_ms"], a["request"]
        if a["kind"] == "expose":
            visits[rid, a["visit"]] = dict(request=rid, visit=a["visit"], start_ms=start,
                                          end_ms=end, products=len(a["team"]),
                                          delivered=0, on_time=0)
            first[rid] = min(first.get(rid, start), start)
            generated_kb += len(a["team"]) * requests[rid]["volume_kb"]
            for s in a["team"]:
                usage[s]["exposure"] += end-start
                usage[s]["setup"] += a["setup_ms"][s]
        elif a["kind"] == "transmit":
            station_time[a["station"]] += end-start
            station_kb[a["station"]] += a["send_kb"]
            usage[a["sat"]]["radio"] += end-start
            usage[a["sat"]]["setup"] += a["setup_ms"]
        else:
            usage[a["sat"]]["cpu"] += end-start
            saved_kb += requests[rid]["volume_kb"] - a["output_kb"]

    times = []
    expired = expired_kb = processed = on_time_processed = 0
    for p in result["products"]:
        processed += int(p["processed"])
        if p["delivered_ms"] is not None:
            age = p["delivered_ms"] - p["created_ms"]
            times.append(age)
            visit = visits[p["request"], p["visit"]]
            visit["delivered"] += 1
            if p["delivered_ms"] <= p["deadline_ms"]:
                visit["on_time"] += 1
                on_time_processed += int(p["processed"])
        elif p["deadline_ms"] <= horizon:
            expired += 1
            expired_kb += p["remaining_kb"]

    waits = [t - requests[rid]["release_ms"] for rid, t in first.items()]
    count = len(requests)
    desired = sum(r["visits"] for r in requests.values())
    total = len(result["products"])
    on_time = sum(v["on_time"] for v in visits.values())
    stations = {}
    windows = defaultdict(list)
    for link in scenario["links"]:
        windows[link["station"]].extend(link["windows"])
    for name, station in scenario["stations"].items():
        available = _available(windows[name], station["reserved"])
        stations[name] = _station(available, station_time[name], station_kb[name])
    totals = _station(sum(s["available_ms"] for s in stations.values()),
                      sum(station_time.values()), sum(station_kb.values()))

    craft = {}
    for sat, log in result["energy"].items():
        load = usage[sat]
        busy = load["exposure"] + load["radio"] + load["setup"]
        craft[sat] = dict(min_wh=min(v for _, v in log), end_wh=log[-1][1],
                          exposure_ms=load["exposure"], setup_ms=load["setup"],
                          radio_ms=load["radio"], compute_ms=load["cpu"],
                          platform_utilization=busy/horizon, cpu_utilization=load["cpu"]/horizon)
    pending_kb = sum(p["remaining_kb"] for p in result["products"])
    sent_kb = sum(p["sent_kb"] for p in result["products"])
    require(generated_kb == saved_kb + pending_kb + sent_kb
            and sent_kb == totals["sent_kb"], "inconsistent data volume")
    stats = dict(
        run_id=result["run_id"], scenario_sha256=result["scenario_sha256"],
        requests=count, observed_requests=len(first),
        unobserved=sorted(set(requests)-set(first)), first_response=_timing(waits),
        completed_requests=sum(r["completed_visits"] == r["requested_visits"]
                               for r in summary.values()),
        requested_visits=desired, completed_visits=len(visits),
        visit_completion=_ratio(len(visits), desired),
        complete_on_time_visits=sum(v["on_time"] == v["products"] for v in visits.values()),
        by_team_size=_team_stats(visits.values()),
        generated=total, delivered=len(times), on_time=on_time, late=len(times)-on_time,
        processed=processed, on_time_processed=on_time_processed,
        on_time_raw=on_time-on_time_processed,
        pending=total-len(times), pending_expired=expired, pending_expired_kb=expired_kb,
        generated_kb=generated_kb, compression_saved_kb=saved_kb,
        pending_kb=pending_kb, sent_kb=sent_kb,
        on_time_per_generated=_ratio(on_time, total), delivery_age=_timing(times),
        stations=stations, station_totals=totals, spacecraft=craft,
        visits=[visits[k] for k in sorted(visits)])
    if "extensions" in scenario:
        stats["extensions"] = {name: dict(layer["summary"])
                               for name, layer in result["extensions"].items()}
    return stats
