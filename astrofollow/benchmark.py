"""Verify published scenarios and fixed external answers without an orbit stack."""
from pathlib import Path

from .exchange import parse, read, replay, verify
from .metrics import metrics
from .schema import _id, digest, fields, require

FACTS = ("requests", "requested_visits", "observed_requests", "completed_visits",
         "complete_on_time_visits", "generated", "on_time", "delivered", "late",
         "pending", "pending_kb", "sent_kb", "processed")


def check_suite(folder) -> dict:
    """Check frozen inputs, answer identity, actions, coverage and physical outcomes."""
    folder = Path(folder).resolve()

    def local(name):
        path = (folder / name).resolve()
        require(path.parent == folder, "benchmark files must stay within the suite")
        return path

    manifest = read(local("manifest.json"))
    fields(manifest, "schema id cases", path="benchmark")
    _id(manifest["id"])
    coverage = manifest["schema"] == "astrofollow.coverage-benchmark/v1"
    require(coverage or manifest["schema"] == "astrofollow.benchmark/v1", "unknown benchmark format")
    cases = manifest["cases"]
    require(type(cases) is list and cases, "expected at least one case")
    reports = {}
    for case in cases:
        provenance = "scenario extensions_sha256" if coverage else "recipe_sha256"
        fields(case, "id scenario_sha256 replies_sha256 actions_sha256 expected " + provenance,
               path="benchmark case")
        name = case["id"]
        _id(name)
        require(name not in reports, "duplicate case ID")
        source = case["scenario"] if coverage else name
        _id(source)
        scene = read(local(source + ".json"))
        replies = [parse(line) for line in local(name + ".jsonl").read_text(
            encoding="utf-8-sig").splitlines()]
        for key, obj in (("scenario", scene), ("replies", replies)):
            require(digest(obj) == case[key+"_sha256"], f"{name}: changed {key}")
        if coverage:
            require("extensions" in scene, f"{name}: missing extensions")
        else:
            recipe = read(local(name + ".recipe.json"))
            require(digest(recipe) == case["recipe_sha256"], f"{name}: changed recipe")
            meta = scene.get("metadata")
            campaign = meta.get("campaign") if type(meta) is dict else None
            require(type(campaign) is dict and campaign.get("recipe_sha256") == digest(recipe)
                    and recipe.get("run_id") == scene.get("run_id"), f"{name}: recipe mismatch")
        result = replay(scene, replies)
        verify(scene, result)
        require(digest(result["actions"]) == case["actions_sha256"],
                f"{name}: changed execution")
        stats = metrics(scene, result)
        facts = {key: stats[key] for key in FACTS}
        if coverage:
            require(digest(result["extensions"]) == case["extensions_sha256"],
                    f"{name}: changed coverage")
            facts["extensions"] = stats["extensions"]
        require(digest(facts) == digest(case["expected"]), f"{name}: unexpected outcomes")
        reports[name] = dict(**facts, decisions=len(replies), actions=len(result["actions"]),
                             station_utilization=stats["station_totals"]["utilization"])
    return dict(ok=True, suite=manifest["id"], cases=reports)
