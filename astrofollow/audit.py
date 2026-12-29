"""Check a recorded run from first principles, without invoking the simulator."""

from collections import defaultdict
from decimal import Decimal
from math import fsum, isclose

from .physics import slew_ms
from .schema import RESULT, digest, validate

_WH_TOL = 1e-9


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _contains(windows, start, end):
    return any(left <= start and end <= right for left, right in windows)


def _charge(sat, craft, horizon, loads):
    """Integrate energy from the union of all load and illumination boundaries."""
    power = craft["power"]
    sunlight = defaultdict(int)
    changes = defaultdict(list)
    for left, right in craft["sunlit"]:
        sunlight[left] += 1
        sunlight[right] -= 1
    for i, (start, end, watts) in enumerate(loads):
        if start < end:
            changes[start].append((i, watts))
            changes[end].append((i, None))

    charge = power["initial_wh"]
    rows = []
    previous = 0
    net = 0.0
    active = {}
    lit = 0
    for t in sorted({0, horizon} | sunlight.keys() | changes.keys()):
        charge = min(power["capacity_wh"], charge + net * (t - previous) / 3_600_000)
        _require(charge >= -_WH_TOL, f"{sat}: battery depleted at {t} ms")
        rows.append([t, max(charge, 0.0)])
        lit += sunlight[t]
        for i, watts in changes[t]:
            if watts is None:
                del active[i]
            else:
                active[i] = watts
        # Recompute from active loads. Subtracting a large finished load
        # from a running total can permanently perturb a small idle draw.
        net = lit * power["solar_w"] - power["base_w"] - fsum(active.values())
        previous = t
    return rows


def _match(actual, expected, label):
    """Check structure as well as values (e.g. don't accept True for 1)."""
    if type(expected) is dict:
        _require(type(actual) is dict and actual.keys() == expected.keys(), f"{label}: fields")
        for key, value in expected.items():
            _match(actual[key], value, f"{label}.{key}")
    elif type(expected) is list:
        _require(type(actual) is list and len(actual) == len(expected), f"{label}: length")
        for i, item in enumerate(expected):
            _match(actual[i], item, f"{label}[{i}]")
    elif type(expected) is float:
        _require(type(actual) in (float, int) and actual == expected, f"{label}: mismatch")
    else:
        _require(type(actual) is type(expected) and actual == expected, f"{label}: mismatch")


def _ordered(ids):
    return (type(ids) is list and all(type(i) is str and i for i in ids)
            and ids == sorted(set(ids)))


def _batches(result, horizon):
    """Associate the global commitment sequence with each atomic batch, including waits."""
    actions = result["actions"]
    rows = result["decisions"]
    _require(type(actions) is list and type(rows) is list, "actions and decisions must be arrays")
    previous, offset = -1, 0
    for n, d in enumerate(rows, 1):
        _require(set(d) == {"decision_id", "at_ms", "offered", "select", "wake_ms"},
                 f"decision {n}: fields")
        now = d["at_ms"]
        key = f"{n}@{now}"
        _require(type(now) is int and previous < now < horizon and d["decision_id"] == key,
                 f"decision {n}: invalid clock or sequence")
        wake = d["wake_ms"]
        _require(wake is None or type(wake) is int and now < wake <= horizon,
                 f"{key}: invalid wake time")
        offered, selected = d["offered"], d["select"]
        _require(_ordered(offered) and offered and _ordered(selected) and set(selected) <= set(offered),
                 f"{key}: invalid menu or selections")
        batch = actions[offset:offset+len(selected)]
        _require(len(batch) == len(selected), f"{key}: missing actions")
        for aid, action in zip(selected, batch):
            offset += 1
            _require(type(action) is dict and action["id"] == aid
                     and action["decision_id"] == key and type(action["event"]) is int
                     and action["event"] == offset, f"{key}: incorrect action order")
            _require(all(type(action[k]) is int for k in ("at_ms", "start_ms", "end_ms"))
                     and now == action["at_ms"] <= action["start_ms"] < action["end_ms"] <= horizon,
                     f"{key}: invalid action times")
        previous = now
        yield batch
    _require(offset == len(actions), "unselected actions")


_COMMON = {"id", "kind", "request", "event", "decision_id", "at_ms", "start_ms", "end_ms"}
_SPECIFIC = {
    "expose": {"team", "visit", "setup_ms"},
    "process": {"sat", "product", "output_kb"},
    "transmit": {"sat", "product", "station", "send_kb", "setup_ms"},
}


def _reservations(action):
    """Locks needed at commitment, not just during physical execution."""
    kind = action["kind"]
    _require(kind in _SPECIFIC and action.keys() == _COMMON | _SPECIFIC[kind],
             f"event {action['event']}: unexpected action fields")
    if kind == "expose":
        return {("visit", action["request"])} | {("bus", sat) for sat in action["team"]}
    lane = "cpu" if kind == "process" else "bus"
    return {(lane, action["sat"]), ("product", action["product"])}


class _Ledger:
    def __init__(self, scenario):
        self.s = scenario
        self.fleet = scenario["satellites"]
        self.requests = {r["id"]: r for r in scenario["requests"]}
        self.links = {(x["sat"], x["station"]): x for x in scenario["links"]}
        self.bookings = {k: list(map(tuple, v["reserved"])) for k, v in scenario["stations"].items()}
        self.last_platform = {}
        self.last_cpu = {}
        self.last_visit = {}
        self.products = {}
        self.product_ready = {}
        self.loads = defaultdict(list)
        self.storage = defaultdict(lambda: defaultdict(int))
        self.committed_kb = defaultdict(int)

    def book(self, batch):
        locks = set()
        for action in batch:
            keys = _reservations(action)
            _require(not locks.intersection(keys), "overlapping commitments in a single decision")
            locks.update(keys)
            _require(action["start_ms"] - action["at_ms"] <= self.s["lookahead_ms"],
                     "commitment outside lookahead")
        # A new exposure must fit without a speculative release by a CPU job
        # being submitted in this very same decision.
        for a in batch:
            if a["kind"] == "expose":
                self.expose(a)
        for a in batch:
            if a["kind"] != "expose":
                self.handle_product(a)
        # Session eligibility was evaluated before *any* selection in this
        # batch. Record the radio bookings together, after checking all of it.
        for a in batch:
            if a["kind"] == "transmit":
                self.bookings[a["station"]].append((a["start_ms"], a["end_ms"]))

    def change_storage(self, sat, t, amount):
        self.storage[sat][t] += amount
        self.committed_kb[sat] += amount

    def expose(self, a):
        rid, team = a["request"], a["team"]
        r = self.requests[rid]
        now, start, end = a["at_ms"], a["start_ms"], a["end_ms"]
        _require(_ordered(team) and any(sorted(t) == team for t in r["teams"]), "ineligible team")
        _match(a["id"], f"obs/{rid}/" + "+".join(team), "exposure ID")
        _require(r["release_ms"] <= now and end <= r["close_ms"]
                 and end-start == r["exposure_ms"], f"{rid}: release, deadline or duration")
        last = self.last_visit.get(rid)
        visit = 1 if last is None else last["visit"] + 1
        _match(a["visit"], visit, "visit sequence")
        _require(visit <= r["visits"], f"{rid}: too many visits")
        if last is not None:
            _require(last["end_ms"] <= now and last["end_ms"] + r["gap_ms"] <= start,
                     f"{rid}: visit pending or revisit too early")
        _require(any(self.last_platform.get(sat, {}).get("end_ms", 0) <= now for sat in team),
                 f"{rid}: no free participant")
        setups = {}
        for sat in team:
            craft = self.fleet[sat]
            _require(_contains(r["visibility"][sat], start, end), f"{sat}: exposure not visible")
            previous = self.last_platform.get(sat)
            if previous and previous["kind"] == "transmit":
                duration = self.s["acquisition_ms"]
            else:
                prior = self.requests[previous["request"]] if previous else None
                duration = slew_ms(prior, r, craft["attitude"])
            setups[sat] = duration
            _require(start-duration >= now and (not previous or start-duration >= previous["end_ms"]),
                     f"{sat}: slew before decision or overlapping another commitment")
            self.last_platform[sat] = a
            self.loads[sat].extend([(start-duration, start, craft["power"]["slew_w"]),
                                    (start, end, r["exposure_w"])])

            # All earlier platform actions finish by this exposure. Only the
            # last CPU action can have a storage release later than its end.
            cpu_end, release = self.last_cpu.get(sat, (0, 0))
            self.change_storage(sat, end, r["volume_kb"])
            used = self.committed_kb[sat] + (release if cpu_end > end else 0)
            _require(used <= craft["capacity_kb"], f"{sat}: overcommitted storage")
            pid = f"{rid}.{visit}.{sat}"
            _require(pid not in self.products, f"duplicate product {pid}")
            self.products[pid] = dict(
                id=pid, request=rid, visit=visit, sat=sat, created_ms=end,
                deadline_ms=end+r["ttl_ms"], processed=False, fidelity=1.0,
                sent_kb=0, remaining_kb=r["volume_kb"], delivered_ms=None,
            )
            self.product_ready[pid] = end
        _match(a["setup_ms"], setups, "slew times")
        self.last_visit[rid] = a

    def handle_product(self, a):
        sat, pid = a["sat"], a["product"]
        p = self.products[pid]
        _require(p["request"] == a["request"] and p["sat"] == sat,
                 f"{pid}: wrong satellite or request")
        _require(self.product_ready[pid] <= a["at_ms"] and p["remaining_kb"] > 0,
                 f"{pid}: product not available")
        old = p["remaining_kb"]
        if a["kind"] == "process":
            self.process(a, p)
        else:
            self.transmit(a, p)
        self.change_storage(sat, a["end_ms"], p["remaining_kb"]-old)
        self.product_ready[pid] = a["end_ms"]

    def process(self, a, p):
        sat, start, end = a["sat"], a["start_ms"], a["end_ms"]
        cpu = self.fleet[sat]["processor"]
        _match(a["id"], "cpu/" + p["id"], "CPU ID")
        _require(cpu is not None and not p["sent_kb"] and not p["processed"],
                 "processing requires a CPU and an intact raw product")
        _require(start == a["at_ms"] and self.last_cpu.get(sat, (0, 0))[0] <= start,
                 f"{sat}: CPU conflict or delayed start")
        size = p["remaining_kb"]
        if "rate_kb_min" in cpu:
            period, rate = 60_000, cpu["rate_kb_min"]
        else:
            period, rate = 1000, cpu["rate_kb_s"]
        _require(end-start == (size*period + rate-1)//rate, f"{sat}: CPU duration")
        numerator, scale = Decimal(str(cpu["size_ratio"])).as_integer_ratio()
        output = (size*numerator + scale-1)//scale
        _match(a["output_kb"], output, "processed size")
        self.last_cpu[sat] = end, size-output
        self.loads[sat].append((start, end, self.fleet[sat]["power"]["cpu_w"]))
        p.update(remaining_kb=output, processed=True, fidelity=float(cpu["fidelity"]))

    def transmit(self, a, p):
        sat, station = a["sat"], a["station"]
        now, start, end = a["at_ms"], a["start_ms"], a["end_ms"]
        base = f"tx/{p['id']}/{station}"
        _require(a["id"] in (base, f"{base}@{start}"), "transmission ID mismatch")
        previous = self.last_platform.get(sat)
        _require(not previous or previous["end_ms"] <= now, f"{sat}: radio platform busy")
        link = self.links[sat, station]
        _require(_contains(link["windows"], start, end), "transfer outside a contact window")

        ongoing = (previous and previous["kind"] == "transmit"
                   and previous["station"] == station and previous["end_ms"] == now
                   and start == now + self.s["continuation_ms"]
                   and _contains(link["windows"], previous["start_ms"], end)
                   and not any(left < start and now < right
                               for left, right in self.bookings[station]))
        setup = self.s["continuation_ms"] if ongoing else self.s["acquisition_ms"]
        _match(a["setup_ms"], setup, "antenna setup")
        _require(start-setup >= now, "antenna setup before decision")
        amount, rate = a["send_kb"], link["rate_kb_s"]
        _require(type(amount) is int and 0 < amount <= p["remaining_kb"],
                 "transmission exceeds product balance")
        _require(end-start == (amount*1000 + rate-1)//rate, "inconsistent transfer duration")
        self.last_platform[sat] = a
        power = self.fleet[sat]["power"]
        self.loads[sat].extend([(start-setup, start, power["slew_w"]),
                                (start, end, power["radio_w"])])
        p["sent_kb"] += amount
        p["remaining_kb"] -= amount
        if p["remaining_kb"] == 0:
            p["delivered_ms"] = end

    def check_ledgers(self, result):
        for station, occupied in self.bookings.items():
            last = 0
            for start, end in sorted(occupied):
                _require(start >= last, f"{station}: station conflict at {start} ms")
                last = end

        by_request = defaultdict(list)
        pending = defaultdict(int)
        for p in self.products.values():
            by_request[p["request"]].append(p)
            pending[p["sat"]] += p["remaining_kb"]
        _match(result["products"], [self.products[k] for k in sorted(self.products)], "products")
        summary = []
        for rid in sorted(self.requests):
            rows = by_request[rid]
            received = [p for p in rows if p["delivered_ms"] is not None]
            summary.append(dict(
                request=rid, requested_visits=self.requests[rid]["visits"],
                completed_visits=self.last_visit.get(rid, {}).get("visit", 0),
                generated=len(rows), delivered=len(received),
                on_time=sum(p["delivered_ms"] <= p["deadline_ms"] for p in received),
                pending_kb=sum(p["remaining_kb"] for p in rows),
            ))
        _match(result["summary"], summary, "summary")

        energy = result["energy"]
        _require(type(energy) is dict and energy.keys() == self.fleet.keys(), "energy satellites")
        for sat, craft in self.fleet.items():
            used = 0
            for t, delta in sorted(self.storage[sat].items()):
                used += delta
                _require(0 <= used <= craft["capacity_kb"], f"{sat}: capacity at {t} ms")
            _require(used == pending[sat], f"{sat}: storage balance")
            rows = _charge(sat, craft, self.s["horizon_ms"], self.loads[sat])
            _require(type(energy[sat]) is list and len(rows) == len(energy[sat]),
                     f"{sat}: energy boundaries")
            for (t, wh), logged in zip(rows, energy[sat]):
                _require(type(logged) is list and len(logged) == 2
                         and type(logged[0]) is int and logged[0] == t
                         and type(logged[1]) in (int, float)
                         and 0 <= logged[1] <= craft["power"]["capacity_wh"]
                         and isclose(logged[1], wh, rel_tol=0, abs_tol=_WH_TOL),
                         f"{sat}: energy mismatch at {t} ms")


def audit(scenario: dict, result: dict) -> dict:
    """Validate recorded commitments and physical outcomes, raising ValueError on failure.

    This is an independent feasibility check, not a second option generator.
    Use exact replay to check the unselected menu and all decision opportunities.
    """
    try:
        validate(scenario)
        expected_keys = {
            "schema", "run_id", "scenario_sha256", "decisions", "actions", "products",
            "summary", "energy",
        }
        if "extensions" in scenario:
            expected_keys.add("extensions")
        _require(type(result) is dict and result.keys() == expected_keys, "invalid result fields")
        _require(result["schema"] == RESULT and result["run_id"] == scenario["run_id"]
                 and result["scenario_sha256"] == digest(scenario), "incorrect scenario or version")
        ledger = _Ledger(scenario)
        for batch in _batches(result, scenario["horizon_ms"]):
            ledger.book(batch)
        ledger.check_ledgers(result)
        if "extensions" in scenario:
            from .extensions import report
            expected = report(scenario, result["actions"], ledger.products.values())
            _match(result["extensions"], expected, "extensions")
    except (KeyError, IndexError, TypeError, ArithmeticError, RecursionError) as exc:
        raise ValueError("invalid record or unknown reference in scenario/result") from exc
    return {"ok": True, "decisions": len(result["decisions"]), "actions": len(result["actions"]),
            "products": len(ledger.products)}
