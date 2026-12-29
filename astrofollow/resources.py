"""Platform, processor, recorder and receiving-channel accounting."""
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import combinations

from .physics import PowerModel
from .schema import require


def duration(kb, rate):
    return (1000 * kb + rate - 1) // rate


def compressed(kb, ratio):
    numerator, denominator = Decimal(str(ratio)).as_integer_ratio()
    return (kb * numerator + denominator - 1) // denominator


def intersection(left, right):
    """Intersect two ordered half-open calendars without materializing a time grid."""
    i = j = 0
    while i < len(left) and j < len(right):
        a, b = left[i]
        c, d = right[j]
        if max(a, c) < min(b, d):
            yield max(a, c), min(b, d)
        if b <= d:
            i += 1
        if d <= b:
            j += 1


def gaps(start, stop, reserved):
    for left, right in sorted(reserved):
        if left >= stop:
            break
        if left > start:
            yield start, left
        start = max(right, start)
        if start >= stop:
            return
    if start < stop:
        yield start, stop


def platforms(a):
    if a["kind"] == "expose":
        return a["team"]
    return [] if a["kind"] == "process" else [a["sat"]]


def locks(a):
    result = {("bus", s) for s in platforms(a)}
    if a["kind"] == "expose":
        result.add(("visit", a["request"]))
    else:
        result.add(("product", a["product"]))
        if a["kind"] == "process":
            result.add(("cpu", a["sat"]))
    return result


def power_segments(a, fleet, requests):
    start, end = a["start_ms"], a["end_ms"]
    if a["kind"] == "process":
        sat = a["sat"]
        yield sat, (start, end, fleet[sat]["power"]["cpu_w"])
        return
    for sat in platforms(a):
        power = fleet[sat]["power"]
        if a["kind"] == "expose":
            setup = a["setup_ms"][sat]
            watts = requests[a["request"]]["exposure_w"]
        else:
            setup = a["setup_ms"]
            watts = power["radio_w"]
        if setup:
            yield sat, (start - setup, start, power["slew_w"])
        yield sat, (start, end, watts)


class Resources:
    def __init__(self, cfg, requests):
        self.fleet = cfg["satellites"]
        self.requests = requests
        self.models = {
            s: PowerModel(spec["power"], spec["sunlit"], cfg["horizon_ms"])
            for s, spec in self.fleet.items()
        }
        self.now = 0
        self.charge = {s: model.initial_wh for s, model in self.models.items()}
        self.used = Counter()
        self.history = defaultdict(list)
        self.tail = defaultdict(list)
        self.last = {}
        self.reserved = {g: [tuple(slot) for slot in x["reserved"]]
                         for g, x in cfg["stations"].items()}

    def advance(self, now):
        for s, model in self.models.items():
            pending = self.tail[s]
            # Rounding for presentation must not forgive sub-tolerance debt
            # each time an unrelated spacecraft wakes the decision clock.
            self.charge[s] = model.advance_balance(self.now, now, self.charge[s], pending)
            self.tail[s] = [phase for phase in pending if phase[1] > now]
        self.now = now

    def free_at(self, satellite):
        return max(self.now, self.last.get(satellite, {}).get("end_ms", 0))

    def energy_ok(self, batch):
        loads = defaultdict(list)
        for a in batch:
            for sat, phase in power_segments(a, self.fleet, self.requests):
                loads[sat].append(phase)
        return all(self.models[s].can_commit(self.now, self.charge[s], self.tail[s] + phases)
                   for s, phases in loads.items())

    def energy_recovery(self, action, first, last):
        """Earliest feasible integer shift for one rigid job, or None.

        Partition shifts at changes in order between moving and fixed edges.
        Within a part, segment lengths are affine. Adding an affine increment
        and taking the minimum with capacity preserves concavity. So does the
        minimum over all boundaries and participants. A negative value is
        retained during this search only, never accepted as extra energy.
        """
        moving = defaultdict(list)
        cuts = {first, last}
        for sid, phase in power_segments(action, self.fleet, self.requests):
            moving[sid].append(phase)
        for sid, phases in moving.items():
            fixed = {t for pair in self.fleet[sid]["sunlit"] for t in pair}
            fixed.update(t for phase in self.tail[sid] for t in phase[:2])
            cuts.update(t - edge for t in fixed for phase in phases for edge in phase[:2]
                        if first < t - edge < last)

        checked = {}

        def evaluate(delta):
            if delta not in checked:
                minimum, safe = float("inf"), True
                for sid, phases in moving.items():
                    loads = self.tail[sid] + [(a+delta, b+delta, w) for a, b, w in phases]
                    model, charge = self.models[sid], self.charge[sid]
                    minimum = min(minimum, model.minimum_charge(self.now, charge, loads))
                    safe = safe and model.can_commit(self.now, charge, loads)
                checked[delta] = (minimum, safe)
            return checked[delta]

        if evaluate(first)[1]:
            return first
        bounds = sorted(cuts)
        for a, b in zip(bounds, bounds[1:]):
            if not evaluate(b)[1]:
                # Both ends may fail while an interior exposure fits between
                # recharging and the next eclipse. Find a discrete maximum.
                lo, hi = a, b
                while lo < hi:
                    mid = (lo + hi) // 2
                    if evaluate(mid)[0] < evaluate(mid+1)[0]:
                        lo = mid + 1
                    else:
                        hi = mid
                if not evaluate(lo)[1]:
                    continue
                b = lo
            while a + 1 < b:
                mid = (a + b) // 2
                if evaluate(mid)[1]:
                    b = mid
                else:
                    a = mid
            return b
        return None

    def fits(self, team, end, volume, pending, products):
        # Credit only releases that are already irrevocable. Count future exposures
        # already promised by a busy partner even if their products do not exist yet.
        delta = Counter()
        for a in pending:
            if a["end_ms"] > end:
                continue
            if a["kind"] == "expose":
                for s in a["team"]:
                    delta[s] += self.requests[a["request"]]["volume_kb"]
            elif a["kind"] == "process":
                delta[a["sat"]] -= products[a["product"]]["remaining_kb"] - a["output_kb"]
            else:
                delta[a["sat"]] -= a["send_kb"]
        return all(self.used[s] + delta[s] + volume <= self.fleet[s]["capacity_kb"]
                   for s in team)

    def conflicts(self, options):
        """Pairwise exclusions for a snapshot. Only compare shared resources."""
        groups = defaultdict(list)
        for a in options.values():
            for key in locks(a):
                groups[key].append(a)
            if a["kind"] == "transmit":
                groups["station", a["station"]].append(a)
            for s in platforms(a) or [a["sat"]]:
                groups["power", s].append(a)
        pairs = set()
        for (kind, _), members in groups.items():
            for a, b in combinations(members, 2):
                if kind == "station" and (a["end_ms"] <= b["start_ms"]
                                          or b["end_ms"] <= a["start_ms"]):
                    continue
                if kind == "power":
                    # Two actions on the same lane are already excluded.
                    if (a["kind"] == "process") == (b["kind"] == "process"):
                        continue
                    if self.energy_ok([a, b]):
                        continue
                pairs.add(tuple(sorted([a["id"], b["id"]])))
        return [list(pair) for pair in sorted(pairs)]

    def check_batch(self, batch):
        occupied = set()
        channels = defaultdict(list)
        for action in batch:
            keys = locks(action)
            require(not occupied.intersection(keys), "batch conflicts on a resource or product")
            occupied.update(keys)
            if action["kind"] == "transmit":
                a, b = action["start_ms"], action["end_ms"]
                slots = channels[action["station"]]
                require(all(b <= left or a >= right for left, right in slots),
                        "simultaneous transmissions conflict at one station")
                slots.append((a, b))
        require(self.energy_ok(batch), "combined loads violate the battery reserve")

    def commit(self, batch):
        self.check_batch(batch)
        for a in batch:
            for s in platforms(a):
                self.last[s] = a
            for s, phase in power_segments(a, self.fleet, self.requests):
                self.tail[s].append(phase)
                self.history[s].append(phase)
            if a["kind"] == "transmit":
                self.reserved[a["station"]].append((a["start_ms"], a["end_ms"]))

    def energy_trace(self):
        return {s: model.trace(self.history[s]) for s, model in self.models.items()}
