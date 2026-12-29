"""JSON Lines boundary. A client owns its implementation and returns only action IDs."""
import json
import math
from pathlib import Path

from .engine import simulate
from .schema import require


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, f"duplicate key {key!r}")
        obj[key] = value
    return obj


def _number(token):
    number = float(token)
    require(math.isfinite(number), "non-finite number")
    return number


def parse(text):
    obj = json.loads(text, object_pairs_hook=_unique, parse_float=_number, parse_constant=_number)
    require(type(obj) is dict, "expected a JSON object")
    return obj


def read(path):
    return parse(Path(path).read_text(encoding="utf-8-sig"))


def emit(obj, stream):
    stream.write(json.dumps(obj, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n")
    stream.flush()


def exchange(scenario, incoming, outgoing):
    """Send each visible snapshot before blocking for one reply. Never wait for EOF."""
    def ask(view):
        emit(view, outgoing)
        line = incoming.readline()
        require(bool(line), "missing reply at " + view["decision_id"])
        return parse(line)
    return simulate(scenario, ask)


def replay(scenario, replies):
    """Replay an iterable of reply dictionaries, refusing omissions and stale extra rows."""
    it = iter(replies)
    end = object()

    def ask(view):
        reply = next(it, end)
        require(reply is not end, "missing reply at " + view["decision_id"])
        return reply

    result = simulate(scenario, ask)
    require(next(it, end) is end, "extra replies after final decision")
    return result


def recorded(result):
    """Extract a command stream without ranks, implementation details or user code."""
    for row in result["decisions"]:
        reply = dict(run_id=result["run_id"], decision_id=row["decision_id"],
                     select=list(row["select"]))
        if row["wake_ms"] is not None:
            reply["wake_ms"] = row["wake_ms"]
        yield reply


def verify(scenario, result):
    """Independent audit followed by exact command replay on this implementation."""
    from .audit import audit
    from .schema import digest

    report = audit(scenario, result)
    repeated = replay(scenario, recorded(result))
    require(digest(result) == digest(repeated), "recorded trace differs from exact replay")
    return dict(report, replay=True, result_sha256=digest(result))
