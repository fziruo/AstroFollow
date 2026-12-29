"""Synthetic time-domain alerts, generated before any visibility calculation."""

from collections import Counter, defaultdict
from math import asin, atan2, comb, cos, degrees, hypot, radians, sin, sqrt, tau
from random import Random

from .schema import _id, _real, fields, integer, require


_MAX_REQUESTS = 100_000
_MAX_TEAMS = 4096
_MAX_MEMBERSHIPS = 1_000_000
_PROPERTIES = ("source_class", "visits", "gap_ms", "exposure_ms", "exposure_w",
               "volume_kb", "ttl_ms")


def _seed(value):
    require(type(value) is int and abs(value) < 2**53, "invalid integer seed")


def _validate(population, horizon):
    p = population
    fields(p, " ".join(_PROPERTIES) + " release_ms window_ms roles",
           "count expected_count sky seed priority max_teams", path="population")
    _id(p["source_class"])
    for key in ("visits", "window_ms", "exposure_ms", "volume_kb"):
        integer(p[key], key, 1)
    for key in ("gap_ms", "ttl_ms"):
        integer(p[key], key)
    require(horizon + p["ttl_ms"] < 2**53, "deadline out of range")
    _real(p["exposure_w"], "exposure_w")
    if "priority" in p:
        _real(p["priority"], "priority")
    if "seed" in p:
        _seed(p["seed"])
    require(type(p["roles"]) is list and p["roles"], "expected a nonempty list of roles")
    for role in p["roles"]:
        _id(role)
    if "max_teams" in p:
        integer(p["max_teams"], "max_teams", 1)
        require(p["max_teams"] <= _MAX_TEAMS, "max_teams exceeds 4096")

    interval = p["release_ms"]
    require(type(interval) is list and len(interval) == 2, "expected release_ms pair")
    left, right = interval
    integer(left, "first release")
    integer(right, "release limit")
    require(left <= right <= horizon and left < horizon, "invalid release interval")
    require(("count" in p) != ("expected_count" in p), "specify count or expected_count")
    if "count" in p:
        integer(p["count"], "count")
    else:
        _real(p["expected_count"], "expected_count", high=_MAX_REQUESTS)
        require(left < right, "Poisson arrivals need a nonempty release interval")

    if "sky" in p:
        sky = p["sky"]
        fields(sky, "ra_deg dec_deg", "radius_deg", path="sky")
        _real(sky["ra_deg"], "ra_deg", high=360)
        require(sky["ra_deg"] < 360, "RA must be less than 360 degrees")
        _real(sky["dec_deg"], "dec_deg", -90, 90)
        _real(sky.get("radius_deg", 0), "radius_deg", high=180)


def _arrivals(p, rng, remaining):
    left, right = p["release_ms"]
    if "count" in p:
        count = p["count"]
        require(count <= remaining, "more than 100000 requests")
        if left == right:
            return [left] * count
        return sorted(rng.randrange(left, right) for _ in range(count))
    # Unit-rate exponential interarrivals in integrated intensity. Converting
    # each event to an integer millisecond preserves coincident releases.
    mean = p["expected_count"]
    elapsed = rng.expovariate(1.0)
    arrivals = []
    while elapsed < mean:
        require(len(arrivals) < remaining, "more than 100000 requests")
        offset = int(elapsed / mean * (right - left))
        arrivals.append(min(right - 1, left + offset))
        elapsed += rng.expovariate(1.0)
    return arrivals


def _direction(sky, rng):
    if sky is None:
        return 360 * rng.random(), degrees(asin(2 * rng.random() - 1))
    radius = sky.get("radius_deg", 0)
    if not radius:
        return sky["ra_deg"], sky["dec_deg"]
    # Equal-area sampling in a spherical cap. Use the half-angle to retain
    # precision at small radii. Rotate from local east/north into the sky.
    half = sqrt(rng.random()) * sin(radians(radius) / 2)
    radial = 2 * half * sqrt(1 - half * half)
    axial = 1 - 2 * half * half
    angle = tau * rng.random()
    east, north = radial * cos(angle), radial * sin(angle)
    dec = radians(sky["dec_deg"])
    x = axial * cos(dec) - north * sin(dec)
    z = axial * sin(dec) + north * cos(dec)
    ra = (sky["ra_deg"] + degrees(atan2(east, x))) % 360
    return ra % 360, degrees(atan2(z, hypot(x, east)))


def _combination(pool, width, rank):
    """Decode one lexicographic combination without listing preceding tuples."""
    if width == 1:
        return [pool[rank]]
    result = []
    for i, sid in enumerate(pool):
        # Number of remaining combinations that use this member.
        block = comb(len(pool) - i - 1, width - 1)
        if rank < block:
            result.append(sid)
            width -= 1
            if not width:
                break
        else:
            rank -= block
    return result


def _teams(groups, total, limit, rng):
    # Floyd sampling works even when the number of combinations exceeds
    # sys.maxsize, where taking len(range(total)) would overflow.
    if total > limit:
        chosen = set()
        for j in range(total - limit, total):
            candidate = rng.randrange(j + 1)
            chosen.add(j if candidate in chosen else candidate)
        ranks = sorted(chosen)
    else:
        ranks = range(total)
    teams = []
    for rank in ranks:
        team = []
        for pool, width, count in groups:
            rank, index = divmod(rank, count)
            team.extend(_combination(pool, width, index))
        teams.append(sorted(team))
    return sorted(teams)


def generate_alerts(config: dict, roles: dict[str, str]) -> list[dict]:
    """Return synthetic requests for geometry preparation, without roll or windows.

    Roles map satellite IDs to role names. Generation never inspects orbits,
    station availability or downstream scheduling decisions. See docs/alerts.md.
    """
    fields(config, "seed horizon_ms populations", path="alerts")
    _seed(config["seed"])
    horizon = config["horizon_ms"]
    integer(horizon, "horizon_ms", 1)
    require(type(config["populations"]) is list, "populations must be an array")
    require(type(roles) is dict and roles, "expected satellite-to-role mapping")
    pools = defaultdict(list)
    for sid, role in roles.items():
        _id(sid)
        _id(role)
        pools[role].append(sid)
    for pool in pools.values():
        pool.sort()

    rows = []
    memberships = 0
    for index, p in enumerate(config["populations"], 1):
        _validate(p, horizon)
        groups, total = [], 1
        for role, width in sorted(Counter(p["roles"]).items()):
            pool = pools[role]
            require(len(pool) >= width, f"population {index}: insufficient satellites for {role}")
            count = comb(len(pool), width)
            groups.append((pool, width, count))
            total *= count
        limit = min(total, p.get("max_teams", total))
        require(limit <= _MAX_TEAMS, f"population {index}: specify max_teams (1..4096)")
        key = f"population/{index}/{config['seed']}" if "seed" not in p else f"seed/{p['seed']}"
        stream = f"astrofollow-alerts-v1/{key}"
        arrivals = _arrivals(p, Random(stream + "/time"), _MAX_REQUESTS - len(rows))
        memberships += len(arrivals) * limit * len(p["roles"])
        require(memberships <= _MAX_MEMBERSHIPS, "more than 1000000 team memberships")
        sky_rng, team_rng = Random(stream + "/sky"), Random(stream + "/team")
        properties = {k: p[k] for k in _PROPERTIES}
        if "priority" in p:
            properties["priority"] = p["priority"]
        for i, release in enumerate(arrivals, 1):
            ra, dec = _direction(p.get("sky"), sky_rng)
            rows.append(dict(
                id=f"P{index:03d}-{i:06d}", release_ms=release,
                close_ms=min(horizon, release + p["window_ms"]),
                ra_deg=ra, dec_deg=dec, teams=_teams(groups, total, limit, team_rng),
                **properties))
    return sorted(rows, key=lambda r: (r["release_ms"], r["id"]))
