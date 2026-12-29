"""Enumerate physical opportunities without ranking tasks or predicting their value."""
from collections import defaultdict

from .physics import slew_ms
from .resources import compressed, duration, gaps, intersection


def _fit_radio(resource, sid, station, p, rate, start, end, setup, retry):
    limit = min(p["remaining_kb"], (end-start)*rate//1000)
    if limit <= 0:
        return None

    def option(kb):
        return dict(id=f"tx/{p['id']}/{station}", kind="transmit", request=p["request"],
                    sat=sid, station=station, product=p["id"], setup_ms=setup,
                    start_ms=start, end_ms=start+duration(kb, rate), send_kb=kb)

    if resource.energy_ok([option(limit)]):
        return option(limit)
    # With a fixed start, each additional kilobyte can only add nonnegative load.
    low, high = 0, limit
    while high-low > 1:
        mid = (low+high)//2
        if resource.energy_ok([option(mid)]):
            low = mid
        else:
            high = mid
    if low:
        return option(low)
    retry(option(1), end)
    return None


class Opportunities:
    def __init__(self, cfg, resources, wake):
        self.cfg = cfg
        self.resource = resources
        self.wake = wake
        self.links = defaultdict(list)
        for link in cfg["links"]:
            self.links[link["sat"]].append(link)
        self.groups = {}

    def _retry_energy(self, action, limit):
        """Search for recovery before the next tick and rebuild the menu then."""
        start, end = action["start_ms"], action["end_ms"]
        setup = action.get("setup_ms", 0)
        lead = max(setup.values()) if isinstance(setup, dict) else setup
        if action["kind"] == "transmit":
            # Waiting ends a continuous pass session.
            lead = self.cfg["acquisition_ms"]
            action = dict(action, setup_ms=lead)
        low = max(0, self.resource.now + lead - start)
        high = min(limit - end, low + 60_000)
        if high <= low or lead > self.cfg["lookahead_ms"]:
            return

        delta = self.resource.energy_recovery(action, low + 1, high)
        if delta is not None:
            self.wake(start + delta - lead)

    def release(self, r):
        data = []
        for candidate in r["teams"]:
            team = sorted(candidate)
            slots = [(r["release_ms"], r["close_ms"])]
            for sid in team:
                slots = list(intersection(slots, r["visibility"][sid]))
            data.append((team, [(a, b) for a, b in slots if b-a >= r["exposure_ms"]]))
        self.groups[r["id"]] = data

    def watch_compression(self, job, released, visits):
        """A CPU commitment can enable an exposure before any other event fires."""
        sid = job["sat"]
        free = self.resource.fleet[sid]["capacity_kb"] - self.resource.used[sid]
        for r in released:
            if (r["volume_kb"] <= free or visits[r["id"]] >= r["visits"]
                    or job["end_ms"] > r["close_ms"]):
                continue
            for team, slots in self.groups[r["id"]]:
                if sid in team and slots:
                    setup = max(self.rotation(s, r) for s in team)
                    when = job["end_ms"] - r["exposure_ms"] - setup
                    self.wake(max(self.resource.now + 1, when))

    def rotation(self, sid, r):
        prev = self.resource.last.get(sid)
        if prev and prev["kind"] == "transmit":
            return self.cfg["acquisition_ms"]
        earlier = self.resource.requests[prev["request"]] if prev else None
        return slew_ms(earlier, r, self.resource.fleet[sid]["attitude"])

    def observations(self, r, visits, earliest, pending, products):
        now = self.resource.now
        latest = min(self.cfg["horizon_ms"], now+self.cfg["lookahead_ms"])
        if earliest > latest or r["close_ms"] < now+r["exposure_ms"]:
            return
        for team, slots in self.groups[r["id"]]:
            ready = {s: self.resource.free_at(s) for s in team}
            if not slots or min(ready.values()) > now:
                continue
            setup = {s: self.rotation(s, r) for s in team}
            arrive = max(ready[s]+setup[s] for s in team)
            for left, right in slots:
                start = max(earliest, left, arrive)
                if start > latest:
                    break
                end = start + r["exposure_ms"]
                if end > right:
                    continue
                option = dict(id=f"obs/{r['id']}/" + "+".join(team), kind="expose",
                              request=r["id"], team=team, visit=visits+1, setup_ms=setup,
                              start_ms=start, end_ms=end)
                if not self.resource.fits(team, end, r["volume_kb"], pending, products):
                    # A committed CPU can release storage exactly at exposure end.
                    for job in pending:
                        if (job["kind"] == "process" and job["sat"] in team
                                and end < job["end_ms"] <= right):
                            self.wake(job["end_ms"] - r["exposure_ms"] - max(setup.values()))
                    continue
                if not self.resource.energy_ok([option]):
                    self._retry_energy(option, right)
                    continue
                yield option
                break

    def transmissions(self, p, link):
        sid = p["sat"]
        station = link["station"]
        now = self.resource.now
        prev = self.resource.last.get(sid)
        latest = now + self.cfg["lookahead_ms"]
        first = True
        for a, b in link["windows"]:
            if a > latest:
                break
            if b <= now:
                continue
            same_pass = (prev and prev["kind"] == "transmit" and prev["station"] == station
                         and prev["end_ms"] == now and a <= prev["start_ms"])
            for left, right in gaps(max(a, now), b, self.resource.reserved[station]):
                if left > latest:
                    break
                continuous = same_pass and left == now
                setup = self.cfg["continuation_ms" if continuous else "acquisition_ms"]
                start = max(now+setup, left)
                if start >= right or start > latest:
                    continue
                offer = _fit_radio(self.resource, sid, station, p, link["rate_kb_s"],
                                   start, right, setup, self._retry_energy)
                if offer:
                    # Keep the original ID for the first feasible slot. The same
                    # product and receiver can also have later bookable gaps.
                    if not first:
                        offer["id"] += f"@{start}"
                    first = False
                    yield offer

    def available(self, released, visits, earliest, pending, products):
        now = self.resource.now
        reserved = {a["request"] for a in pending if a["kind"] == "expose"}
        cpu_busy = {a["sat"] for a in pending if a["kind"] == "process"}
        occupied = {a["product"] for a in pending if "product" in a}
        for r in released:
            rid = r["id"]
            if rid not in reserved and visits[rid] < r["visits"]:
                yield from self.observations(r, visits[rid], earliest[rid], pending, products)
        for pid, p in products.items():
            if not p["remaining_kb"] or pid in occupied:
                continue
            sid = p["sat"]
            processor = self.resource.fleet[sid]["processor"]
            if processor and sid not in cpu_busy and not p["sent_kb"] and not p["processed"]:
                if "rate_kb_min" in processor:
                    elapsed = duration(60 * p["remaining_kb"], processor["rate_kb_min"])
                else:
                    elapsed = duration(p["remaining_kb"], processor["rate_kb_s"])
                end = now + elapsed
                output = compressed(p["remaining_kb"], processor["size_ratio"])
                act = dict(id=f"cpu/{pid}", kind="process", request=p["request"], sat=sid,
                           product=pid, start_ms=now, end_ms=end, output_kb=output)
                if end <= self.cfg["horizon_ms"]:
                    if self.resource.energy_ok([act]):
                        yield act
                    else:
                        self._retry_energy(act, self.cfg["horizon_ms"])
            if self.resource.free_at(sid) == now:
                for link in self.links[sid]:
                    yield from self.transmissions(p, link)
