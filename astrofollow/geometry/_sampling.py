"""Boolean interval extraction with batched bisection of detected changes."""

from dataclasses import dataclass


@dataclass
class _Edge:
    key: tuple
    lo: int
    hi: int
    before: bool


def calendars(keys, horizon, step, tolerance, evaluate):
    """evaluate(offsets, keys) returns one Boolean array per key."""
    # Keep coordinates and masks bounded even for a long or finely sampled run.
    limit = max(2, min(4096, 4_000_000 // max(1, len(keys))))
    span = (limit - 1) * step
    merged = {key: [] for key in keys}
    for start in range(0, horizon, span):
        end = min(start + span, horizon)
        grid = [*range(start, end, step), end]
        for key, rows in _segment(grid, keys, tolerance, limit, evaluate).items():
            for left, right in rows:
                if merged[key] and left == merged[key][-1][1]:
                    merged[key][-1][1] = right
                else:
                    merged[key].append([left, right])
    return merged


def _segment(grid, keys, tolerance, limit, evaluate):
    states = evaluate(grid, keys)
    edges = []
    for key, mask in states.items():
        for i in (mask[:-1] != mask[1:]).nonzero()[0]:
            edges.append(_Edge(key, grid[i], grid[i+1], bool(mask[i])))

    # Batch transitions sharing an epoch. Always round an uncertain edge
    # inward to the nearest confirmed visible sample.
    pending = [edge for edge in edges if edge.hi - edge.lo > tolerance]
    while pending:
        by_epoch = {}
        for edge in pending:
            by_epoch.setdefault((edge.lo + edge.hi) // 2, []).append(edge)
        epochs = sorted(by_epoch)
        for first in range(0, len(epochs), limit):
            times = epochs[first:first+limit]
            active = dict.fromkeys(e.key for t in times for e in by_epoch[t])
            flags = evaluate(times, list(active))
            for i, t in enumerate(times):
                for edge in by_epoch[t]:
                    if flags[edge.key][i] == edge.before:
                        edge.lo = t
                    else:
                        edge.hi = t
        pending = [edge for edge in pending if edge.hi - edge.lo > tolerance]

    starts = {key: grid[0] for key in keys if states[key][0]}
    intervals = {key: [] for key in keys}
    for edge in edges:
        if edge.before:
            start = starts.pop(edge.key)
            if start < edge.lo:
                intervals[edge.key].append([start, edge.lo])
        else:
            starts[edge.key] = edge.hi
    for key, start in starts.items():
        if start < grid[-1]:
            intervals[key].append([start, grid[-1]])
    return intervals
