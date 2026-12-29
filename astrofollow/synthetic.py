"""Seeded window scenarios for exercising the simulator without orbital data."""

from random import Random

from .schema import SCENARIO, digest, integer, require, validate


_MIN = 60_000
_HORIZON = 420
_VERSION = "synthetic-windows-v1"
_CLASSES = ("AGN", "GRB", "SN", "TDE", "FRB", "SGR")


def _stream(seed, key):
    # Changing the number of requests should not move a station reservation.
    return Random(f"{_VERSION}/{seed}/{key}")


def _periodic(phase, period, length):
    """Clip a minute-based cycle to the experiment and emit millisecond edges."""
    rows = []
    for start in range(phase % period - period, _HORIZON, period):
        left, right = max(0, start), min(_HORIZON, start + length)
        if left < right:
            rows.append([left * _MIN, right * _MIN])
    return rows


def _stations(seed):
    stations = {}
    for i in range(4):
        name = f"G{i+1}"
        rng = _stream(seed, name)
        starts = [h + rng.randint(0, 30) for h in range(0, _HORIZON, 60)]
        stations[name] = {"reserved": [[t * _MIN, (t+30) * _MIN] for t in starts]}
    return stations


def _fleet(seed, count, stations):
    fleet, links = {}, []
    groups = {"A": [], "B": [], "C": []}
    for index in range(count):
        # Start each block of 14 with one of each role for small examples.
        role = "ABC"[index % 14] if index % 14 < 3 else "A"
        sid = f"{role}{len(groups[role])+1:03d}"
        groups[role].append(sid)
        rng = _stream(seed, sid)
        period = rng.randint(94, 102)
        phase = rng.randrange(period)
        cpu_rate = {"A": 833, "B": 1000, "C": 1200}[role]
        fleet[sid] = dict(
            role=role, capacity_kb=8_192_000,
            power=dict(capacity_wh=80, initial_wh=80, base_w=15, solar_w=60,
                       slew_w=30, radio_w=50, cpu_w=1),
            attitude=dict(rate_deg_s=2, accel_deg_s2=0.25, settle_ms=_MIN),
            processor=dict(rate_kb_s=cpu_rate, size_ratio=0.45, fidelity=0.95),
            sunlit=_periodic(phase, period, rng.randint(56, 63)),
        )
        for i, station in enumerate(stations):
            offset = phase + i * period // len(stations) + rng.randint(-4, 4)
            links.append(dict(
                sat=sid, station=station, rate_kb_s=6250,
                windows=_periodic(offset, period, rng.randint(10, 14)),
            ))
    return fleet, groups, links


def _request(seed, index, groups):
    rid = f"R{index+1:05d}"
    rng = _stream(seed, rid)
    release = 0 if index == 0 else rng.randrange(1, 300)
    close = min(360, release + rng.randint(45, 120))
    duration = rng.randint(1, 3)
    visits = 2 if index == 0 else rng.choice((1, 1, 2, 3))
    gap = rng.randint(3, 7) if visits > 1 else 0
    joint = index == 1 or (index > 1 and rng.random() < 0.35)
    classes = list(_CLASSES)
    _stream(seed, f"classes/{index // len(classes)}").shuffle(classes)

    # Every group has a distinct primary. Never enumerate a Cartesian product.
    pairing = _stream(seed, f"{rid}/team")
    partners = [groups[x] for x in ("B", "C") if joint and groups[x]]
    primaries = pairing.sample(groups["A"], min(3, len(groups["A"])))
    teams = [[a] + [pairing.choice(pool) for pool in partners] for a in primaries]

    # Windows share an exposure-sized core. Margins differ by spacecraft.
    # Even the latest third window ends within 44 minutes of release.
    first = release + rng.randint(2, 6)
    spacing = duration + gap + rng.randint(4, 6)
    visibility = {}
    for sid in sorted({s for team in teams for s in team}):
        margins = _stream(seed, f"{rid}/{sid}")
        rows = []
        for visit in range(visits):
            start = first + visit * spacing
            rows.append([(start - margins.randint(0, 2)) * _MIN,
                         (start + duration + margins.randint(1, 3)) * _MIN])
        visibility[sid] = rows

    return dict(
        id=rid, event_id=f"E{index+1:05d}", source_class=classes[index % len(classes)],
        ra_deg=rng.randrange(360_000)/1000, dec_deg=rng.randint(-75_000, 75_000)/1000,
        roll_deg=rng.randint(-180, 180), release_ms=release * _MIN, close_ms=close * _MIN,
        exposure_ms=duration * _MIN, exposure_w=rng.choice((20, 40, 60, 80, 100)),
        visits=visits, gap_ms=gap * _MIN, volume_kb=duration * 60 * rng.randint(3000, 12000),
        ttl_ms=60 * _MIN, teams=teams, visibility=visibility,
    )


def generate(seed: int = 7, satellites: int = 14, requests: int = 24) -> dict:
    """Build a synthetic scenario. No ephemerides or event catalog are read."""
    require(type(seed) is int and abs(seed) < 2**53, "expected an integer seed within ±2^53")
    integer(satellites, "satellites", 1)
    integer(requests, "requests")
    stations = _stations(seed)
    fleet, groups, links = _fleet(seed, satellites, stations)
    # This handle is visible in online decisions. Hash only public resources.
    resource_id = digest([fleet, stations, links])[:20]
    alerts = [_request(seed, i, groups) for i in range(requests)]
    alerts.sort(key=lambda r: (r["release_ms"], r["id"]))
    scene = dict(
        schema=SCENARIO, run_id=f"{_VERSION}-{resource_id}",
        epoch_utc="2030-01-01T00:00:00Z", horizon_ms=_HORIZON * _MIN,
        acquisition_ms=5 * _MIN, continuation_ms=0, lookahead_ms=10 * _MIN,
        satellites=fleet, stations=stations, links=links, requests=alerts,
        metadata=dict(generator=_VERSION, seed=seed,
                      geometry="Synthetic windows only. No orbit propagation or sky catalog."),
    )
    validate(scene)
    return scene
