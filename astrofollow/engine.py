"""Deterministic online execution. The only source of choices is the caller."""
from collections import Counter, defaultdict
from copy import deepcopy
import heapq

from .menu import Opportunities
from .resources import Resources
from .schema import RESULT, VIEW, digest, fields, integer, require, validate


class _Clock:
    def __init__(self, cfg):
        self.now = -1
        self.stop = cfg["horizon_ms"]
        self.lead = cfg["lookahead_ms"]
        self.queue = []
        self.queued = set()
        self.add(0)
        self.add(self.stop)
        for link in cfg["links"]:
            self.windows(link["windows"])
        for station in cfg["stations"].values():
            self.windows(station["reserved"])
        for sat in cfg["satellites"].values():
            self.windows(sat["sunlit"])
        # Before release only the release event may affect the clock.
        for request in cfg["requests"]:
            self.add(request["release_ms"])
        if "extensions" in cfg:
            from .extensions import releases
            for stamp in releases(cfg["extensions"]):
                self.add(stamp)

    def add(self, t):
        if self.now < t <= self.stop and t not in self.queued:
            self.queued.add(t)
            heapq.heappush(self.queue, t)

    def windows(self, rows):
        for left, right in rows:
            for edge in (left, right):
                self.add(edge)
                self.add(edge-self.lead)

    def step(self, reconsider):
        # Don't leave stale periodic ticks behind when an earlier event fires.
        if reconsider and self.queue[0] > self.now + 60_000:
            self.now += 60_000
            return self.now
        self.now = heapq.heappop(self.queue)
        self.queued.remove(self.now)
        return self.now


def _response(view, reply, options):
    fields(reply, "run_id decision_id select", "wake_ms", path="reply")
    for key in ("run_id", "decision_id"):
        require(view[key] == reply[key], f"wrong {key} at {view['decision_id']}")
    ids = reply["select"]
    require(type(ids) is list and all(type(k) is str and k in options for k in ids),
            "select must contain only offered action IDs")
    require(len(ids) == len(set(ids)), "duplicate selection")
    wake = reply.get("wake_ms")
    if wake is not None:
        integer(wake, "wake_ms")
        require(view["now_ms"] < wake <= view["horizon_ms"], "invalid wake_ms")
    return dict(decision_id=view["decision_id"], at_ms=view["now_ms"],
                offered=sorted(options), select=sorted(ids), wake_ms=wake)


class _Mission:
    def __init__(self, cfg):
        self.cfg = cfg
        self.clock = _Clock(cfg)
        self.requests = {r["id"]: r for r in cfg["requests"]}
        self.resources = Resources(cfg, self.requests)
        self.menu = Opportunities(cfg, self.resources, self.clock.add)
        self.releases = defaultdict(list)
        for r in cfg["requests"]:
            self.releases[r["release_ms"]].append(r)
        self.released = []
        self.visits = Counter()
        self.earliest = {}
        self.products = {}
        self.pending = []
        self.actions = []
        self.decisions = []

    def _finish(self, action):
        end = action["end_ms"]
        rid = action["request"]
        r = self.requests[rid]
        if action["kind"] == "expose":
            self.visits[rid] += 1
            self.earliest[rid] = end + r["gap_ms"]
            if self.visits[rid] < r["visits"]:
                self.clock.add(self.earliest[rid])
                self.clock.add(self.earliest[rid] - self.clock.lead)
            for s in action["team"]:
                pid = f"{rid}.{self.visits[rid]}.{s}"
                self.products[pid] = dict(
                    id=pid, request=rid, visit=self.visits[rid], sat=s, created_ms=end,
                    deadline_ms=end+r["ttl_ms"], processed=False, fidelity=1.0,
                    sent_kb=0, remaining_kb=r["volume_kb"], delivered_ms=None)
                self.resources.used[s] += r["volume_kb"]
        else:
            s = action["sat"]
            p = self.products[action["product"]]
            if action["kind"] == "process":
                chip = self.resources.fleet[s]["processor"]
                self.resources.used[s] -= p["remaining_kb"] - action["output_kb"]
                p.update(processed=True, fidelity=chip["fidelity"], remaining_kb=action["output_kb"])
            else:
                self.resources.used[s] -= action["send_kb"]
                p["remaining_kb"] -= action["send_kb"]
                p["sent_kb"] += action["send_kb"]
                if not p["remaining_kb"]:
                    p["delivered_ms"] = end

    def _advance(self):
        unfinished = (any(p["remaining_kb"] for p in self.products.values()) or
                      any(r["close_ms"] > self.clock.now and self.visits[r["id"]] < r["visits"]
                          for r in self.released))
        now = self.clock.step(unfinished)
        self.resources.advance(now)
        # Finish all actions together before exposing the next snapshot.
        field = self.cfg.get("extensions", {}).get("fields")
        observed_field = False
        for action in self.pending:
            if action["end_ms"] == now:
                self._finish(action)
                if field and action["kind"] == "expose" and action["request"] in field["pointings"]:
                    observed_field = True
        if observed_field:
            # A revisit may become useful even when no physical window changes.
            from .extensions import evaluate
            state = evaluate({"fields": field}, self.requests, self.actions,
                             self.products.values(), now, [])
            for target in state["fields"]["targets"]:
                if target["next_eligible_ms"] is not None:
                    self.clock.add(target["next_eligible_ms"])
        self.pending = [a for a in self.pending if a["end_ms"] > now]
        for r in self.releases.get(now, ()):
            self.released.append(r)
            self.earliest[r["id"]] = now
            self.menu.release(r)
            self.clock.add(r["close_ms"])
            for slots in r["visibility"].values():
                self.clock.windows(slots)
        return now

    def _view(self, options):
        now = self.clock.now
        state = self.resources
        view = dict(
            schema=VIEW, run_id=self.cfg["run_id"], decision_id=f"{len(self.decisions)+1}@{now}",
            epoch_utc=self.cfg["epoch_utc"], now_ms=now, horizon_ms=self.clock.stop,
            acquisition_ms=self.cfg["acquisition_ms"], continuation_ms=self.cfg["continuation_ms"],
            lookahead_ms=self.clock.lead, satellites=state.fleet, stations=self.cfg["stations"],
            links=self.cfg["links"], running=self.pending, last_platform=state.last,
            charge_wh={s: max(0.0, q) for s, q in state.charge.items()},
            used_kb={s: state.used[s] for s in state.fleet},
            requests=[dict(r, completed=self.visits[r["id"]], earliest_ms=self.earliest[r["id"]])
                      for r in self.released], products=list(self.products.values()),
            options=[options[k] for k in sorted(options)], conflicts=state.conflicts(options))
        if "extensions" in self.cfg:
            from .extensions import evaluate
            view["options"] = [dict(option) for option in view["options"]]
            view["extensions"] = evaluate(self.cfg["extensions"], self.requests, self.actions,
                                          self.products.values(), now, view["options"])
            if "fields" in view["extensions"]:
                from .extensions.fields import revisit_wakes
                for stamp in revisit_wakes(view["extensions"]["fields"], self.requests,
                                           view["options"], now):
                    self.clock.add(stamp)
        return view

    def execute(self, decide):
        while self._advance() < self.clock.stop:
            now = self.clock.now
            choices = self.menu.available(self.released, self.visits, self.earliest,
                                          self.pending, self.products)
            options = {a["id"]: a for a in choices}
            if not options:
                continue
            view = self._view(options)
            reply = decide(deepcopy(view))
            decision = _response(view, reply, options)
            batch = [options[k] for k in decision["select"]]
            self.resources.commit(batch)
            self.decisions.append(decision)
            if decision["wake_ms"] is not None:
                self.clock.add(decision["wake_ms"])
            for action in batch:
                action.update(event=len(self.actions)+1, at_ms=now, decision_id=view["decision_id"])
                self.actions.append(action)
                self.pending.append(action)
                self.clock.add(action["end_ms"])
                if action["kind"] == "process":
                    self.menu.watch_compression(action, self.released, self.visits)
        return self._result()

    def _result(self):
        grouped = defaultdict(list)
        for p in self.products.values():
            grouped[p["request"]].append(p)
        summary = []
        for rid in sorted(self.requests):
            rows = grouped[rid]
            received = [p for p in rows if p["delivered_ms"] is not None]
            summary.append(dict(
                request=rid, requested_visits=self.requests[rid]["visits"],
                completed_visits=self.visits[rid], generated=len(rows), delivered=len(received),
                on_time=sum(p["delivered_ms"] <= p["deadline_ms"] for p in received),
                pending_kb=sum(p["remaining_kb"] for p in rows)))
        result = dict(schema=RESULT, run_id=self.cfg["run_id"], scenario_sha256=digest(self.cfg),
                      decisions=self.decisions, actions=self.actions,
                      products=[self.products[k] for k in sorted(self.products)],
                      summary=summary, energy=self.resources.energy_trace())
        if "extensions" in self.cfg:
            from .extensions import report
            result["extensions"] = report(self.cfg, self.actions, result["products"])
        return result


def simulate(scenario: dict, decide) -> dict:
    """Run a fresh mission. decide(view) must return one explicit reply per nonempty menu."""
    cfg = deepcopy(scenario)
    validate(cfg)
    return _Mission(cfg).execute(decide)
