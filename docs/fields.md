# Multiple targets in one field of view

A single exposure can cover several targets. The optional `fields` extension records which targets received a visit and whether the corresponding data reached the ground on time. A pointing is an ordinary observation request with its own physical constraints. Each target has independent timing and revisit requirements.

## Try a joint exposure

Run this example from the project root with Python 3.11 or later. The sample uses the existing two-spacecraft BURST exposure and its recorded replies. Both targets lie inside the three-degree field.

~~~python
from pathlib import Path
from astrofollow import replay, verify
from astrofollow.exchange import parse, read

scene = read("examples/survey.json")
need = dict(release_ms=0, close_ms=9000, min_exposure_ms=4000, visits=1, gap_ms=0)
scene["extensions"] = {
    "fields": {
        "pointings": {"BURST": 3.0},
        "targets": [
            dict(need, id="core", ra_deg=15.5, dec_deg=40),
            dict(need, id="neighbor", ra_deg=16.5, dec_deg=41),
        ],
    },
}
replies = Path("examples/first.jsonl").read_text(encoding="utf-8").splitlines()
trace = replay(scene, map(parse, replies))
verify(scene, trace)
print(trace["extensions"]["fields"]["summary"])
~~~

The single BURST exposure credits two target visits. Both are delivered on time. The spacecraft produce one physical product each, regardless of the number of covered targets. The separate WATCH exposures in the same trace have no configured field.

This example uses target window boundaries already present in the sample. New release times, closing times or revisit opportunities can change the decision sequence. Record new replies when the offered menus or decision IDs change.

## Configure a field

Add `extensions.fields` to a prepared scenario. This object has two required entries.

- `pointings` maps an existing request ID to a circular angular radius in degrees, greater than zero and at most 90. Include at least one pointing. A request can belong to only one coverage extension.
- `targets` is a nonempty array. Every row requires all eight fields below. A target can be covered by any configured pointing.

| Target field | Meaning |
| --- | --- |
| `id` | Unique target ID of 1–96 ASCII letters, digits, underscores or hyphens. Target IDs have their own namespace. |
| `ra_deg` | Right ascension in [0, 360) degrees in the same frame as the pointing. |
| `dec_deg` | Declination in [−90, 90] degrees. |
| `release_ms` | First allowed exposure start, in nonnegative integer milliseconds from the scenario epoch. |
| `close_ms` | Latest allowed exposure end, after release and at or before the horizon. |
| `visits` | Positive integer number of required visits. |
| `gap_ms` | Minimum nonnegative integer milliseconds from the end of the last credited visit to the next start. |
| `min_exposure_ms` | Minimum uninterrupted duration of a single exposure in positive integer milliseconds. |

The field center comes from the pointing request. The angular test uses spherical distance, handles the poles and the wrap at zero right ascension, and includes the circular boundary. All team members share the field. Observation windows, sky avoidance and resource use are evaluated for the physical pointing. The extension assumes uniform sensitivity across that circle. It does not compute per-target occultation, chip gaps, vignetting or roll-dependent detector geometry.

## How visits are counted

1. Consider finished exposures in increasing order of end time, start time and recorded event number. A joint exposure is one event.
2. For each target inside the field, require the whole exposure to fit its window. The start may equal release and the end may equal close. Two short exposures cannot be combined to reach the duration threshold.
3. Count the visit if the target still needs one and its gap is satisfied. Even with a zero gap, overlapping exposures cannot both count. Adjacent exposures may count. A skipped exposure leaves the clock for that target unchanged.
4. Keep this attribution fixed as products arrive. Delivery requires every member’s product. Timely delivery requires every product to reach the ground by its own deadline, including equality. Deadlines follow the pointing’s product lifetime. The target closing time constrains exposure only.

For example, suppose a target requires one visit. Fields A and B overlap and exposures finish at 40 s and 45 s. If A meets all requirements, A receives the credit. A late product from A and a timely product from B still yield one observed visit and zero timely visits. The report measures delivery of the credited visit. It does not replace that visit with a later duplicate based on hindsight.

## Online interface

For an outstanding revisit, the engine checks the cadence boundary and
can also wake earlier for the rotation of a currently offered team.
The new menu rechecks visibility, energy and competing commitments.
Use `wake_ms` for other decision times. The simulator sends a snapshot
only when a physical action is available.

`view["extensions"]["fields"]` shows released targets and released pointing radii. Each configured exposure option also carries `option["fields"]` with a `radius_deg` and a list of eligible target IDs in lexical order. An empty list leaves the physical option available. The extension supplies no scores or ranking.

Each option is evaluated separately against completed exposures. Two simultaneous candidates can both list the same target. Pending exposures and other choices may change which event ultimately receives credit. Do not add the lengths of all candidate lists to estimate distinct coverage.

## Reading a result

The final snapshot is in `trace["extensions"]["fields"]`. Its four entries have the same structure as the online snapshot.

| Entry | Contents |
| --- | --- |
| `pointings` | Mapping from released request IDs to radii in degrees. The request records supply the centers. |
| `targets` | Released target rows ordered by ID. Each adds visit counts `observed`, `delivered`, `on_time` and the earliest remaining start `next_eligible_ms`. |
| `credits` | One row per credited target visit. It identifies the `target`, `pointing`, physical `event`, `start_ms`, `end_ms` and two booleans, `delivered` and `on_time`. Use the event number to find the original action. |
| `summary` | Counts for the released population. The same summary appears in `metrics(scene, trace)["extensions"]["fields"]`. |

`next_eligible_ms` gives the earliest start at or after the current time that satisfies the target’s cadence and minimum duration. It becomes null once the visit quota is full or the remaining window is too short. A physical opportunity still depends on the pointing, satellite visibility, resources and any other commitments.

The summary reports `targets` and `requested_visits` even when some demands are unreachable. `observed_visits`, `delivered_visits` and `on_time_visits` count individual credited visits at each stage. `completed_targets`, `delivered_targets` and `on_time_targets` count targets that meet their entire quota at the corresponding stage. These counts describe targets and visits. For radio throughput or storage use, consult the physical product and resource records.

## Verification

~~~sh
python -B -m unittest discover -s tests -p test_fields.py -v
~~~

The tests compare spherical coverage with an independent Cartesian dot-product calculation. They also cover the release boundary, hidden future inputs, overlapping fields, event ties, revisit gaps, exact duration and deadline boundaries, and incomplete joint delivery.
