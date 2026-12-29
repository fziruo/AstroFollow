"""Build an orbital campaign from a self-contained recipe, without scheduling."""
from copy import deepcopy

from .schema import digest, fields, require

SCHEMA = "astrofollow.campaign/v1"


def campaign_template(recipe: dict) -> dict:
    """Expand the recipe to a geometry input. Never read an external catalog."""
    from .alerts import generate_alerts
    from .constellation import build_constellation
    from .geometry import _template

    fields(recipe, "schema run_id horizon_ms acquisition_ms continuation_ms lookahead_ms "
           "constellation profiles stations geometry roll alerts", path="campaign")
    require(recipe["schema"] == SCHEMA, "unsupported campaign schema")
    fleet = build_constellation(recipe["constellation"])

    roles = fleet["roles"]
    profiles = recipe["profiles"]
    require(type(profiles) is dict and set(profiles) == set(roles.values()),
            "profiles must match the constellation roles")
    satellites = {}
    for sid, role in roles.items():
        profile = profiles[role]
        fields(profile, "power capacity_kb attitude processor", path=f"profile {role}")
        satellites[sid] = dict(deepcopy(profile), role=role)

    require(type(recipe["stations"]) is dict, "stations must be a map")
    sites, stations, links = {}, {}, []
    for name, spec in sorted(recipe["stations"].items()):
        fields(spec, "location reserved rate_kb_s", path=f"station {name}")
        sites[name] = deepcopy(spec["location"])
        stations[name] = {"reserved": deepcopy(spec["reserved"])}
        links.extend(dict(sat=sid, station=name, rate_kb_s=spec["rate_kb_s"]) for sid in roles)

    fields(recipe["alerts"], "seed populations", path="alerts")
    alerts = generate_alerts(dict(recipe["alerts"], horizon_ms=recipe["horizon_ms"]), roles)
    scene = {k: recipe[k] for k in ("run_id", "horizon_ms", "acquisition_ms",
                                    "continuation_ms", "lookahead_ms")}
    scene.update(schema="astrofollow.scenario/v1", epoch_utc=fleet["epoch_utc"],
                 requests=alerts, satellites=satellites, stations=stations, links=links,
                 metadata={"campaign": {"schema": SCHEMA, "recipe_sha256": digest(recipe)}})
    template = dict(scenario=scene, orbits=fleet["orbits"], sites=sites,
                    geometry=deepcopy(recipe["geometry"]), roll=deepcopy(recipe["roll"]))
    _template(template)  # Validate even if the caller stops before propagation.
    return template


def build_campaign(recipe: dict) -> dict:
    """Resolve orbital motion, tracking windows and roll to a portable scenario."""
    from .geometry import prepare
    return prepare(campaign_template(recipe))
