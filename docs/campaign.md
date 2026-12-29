# Build a follow-up campaign

Start from [open.recipe.json](../benchmarks/v1/open.recipe.json). The recipe is self-contained. It produces an editable geometry input, or a fully prepared scenario. Only the second form is accepted by the execution engine.

~~~python
from copy import deepcopy
from astrofollow.campaign import build_campaign, campaign_template
from astrofollow.exchange import read
from astrofollow.geometry import prepare
from astrofollow.schema import advisories, validate

recipe = read("benchmarks/v1/open.recipe.json")
template = campaign_template(recipe)
scene = prepare(template)
validate(scene)
print(advisories(scene))

variant = deepcopy(recipe)
variant["run_id"] = "another-sky"
variant["alerts"]["seed"] = 60218
other = build_campaign(variant)
print(len(other["requests"]))
~~~

## Recipe contract

| Field | Meaning |
| --- | --- |
| `schema` | `astrofollow.campaign/v1` |
| `run_id` | Public handle visible to the controller. Use opaque IDs for blind evaluations. |
| `horizon_ms` | Positive integer duration from the constellation epoch. All relative times use milliseconds. |
| `acquisition_ms`, `continuation_ms`, `lookahead_ms` | Antenna acquisition, uninterrupted reuse cost and booking lead time. See the [execution rules](api.md). |
| `constellation` | Epoch, orbital elements, plane and slot counts, phase and ordered role pattern. See [constellations](constellation.md). |
| `profiles` | Map with exactly the roles in the generated fleet. Each profile includes `power`, `attitude`, `capacity_kb` and `processor`. Every spacecraft receives its own copy. |
| `stations` | Map from ID to `location`, `reserved` and `rate_kb_s`. Location includes east longitude, latitude, height and minimum elevation. One single-channel receiver per ID, one link from every satellite. An empty map models a mission without stations. |
| `alerts` | Integer `seed` and a `populations` list. Horizon comes from the recipe. See [synthetic populations](alerts.md). |
| `geometry` | Sampling interval, boundary tolerance, Earth radius, limb margin, Sun and Moon exclusions, optional IERS table. See [geometry](geometry.en.md). |
| `roll` | Solar reference spacecraft, evaluation time and optional offset. See [solar roll](roll.md). |

`campaign_template` requires sgp4. It generates TLEs, expands profiles, combines roles into eligible teams and draws the sky independently of visibility. `build_campaign` then uses the [orbit dependencies](../requirements-orbit.txt) to propagate the fleet, fill missing roll angles, compute calendars and validate the prepared scene. The prepared scene includes a recipe fingerprint under `metadata.campaign`. No algorithm runs at either step.

## Edit between steps

Use `--template` to inspect the orbit lines, remove individual links, configure per-link rates, supply explicit angles or change eligibility before `prepare`. A supplied `roll_deg` overrides the computed angle for that request. When editing the template, update `scenario.run_id` and remove or relabel `scenario.metadata.campaign` so the inherited recipe fingerprint is not mistaken for the edited input. The geometry backend records the full template hash.

The light, visibility and link calendars are ordinary data. A different propagation service can supply compatible calendars without installing the orbit extra in the simulation environment. Neither recipes nor frozen windows depend on a remote service.
