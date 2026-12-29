# Nominal roll from the Sun

An orbit template can set one nominal roll per request. At zero offset, the instrument's local +Z points toward the Sun's projection onto the plane perpendicular to the boresight. Every eligible spacecraft and every visit uses that same roll. A later slew uses the resulting attitude under the [simulator's rotation convention](physics.md).

## Try it

Use the Python environment for [orbit preparation](geometry.en.md). From the project root, run the following example.

```python
import json
from pathlib import Path
from astrofollow.geometry import prepare

source = json.loads(Path("examples/orbit.json").read_text(encoding="utf-8"))
source["roll"] = {
    "mode": "solar",
    "reference_sat": "A",
    "epoch": "release",
    "offset_deg": 0,
}
del source["scenario"]["requests"][0]["roll_deg"]
scene = prepare(source)
print(scene["requests"][0]["roll_deg"])
print(scene["metadata"]["geometry"]["roll"])
```

The synthetic PULSE request yields approximately −146.57° with the example's orbit and epoch. Its two observers share that angle. Save the modified template as JSON to run the same preparation with `python -m astrofollow prepare`.

## Inputs and output

Add `roll` beside `scenario`, `geometry`, `orbits` and `sites` at the top level of the orbit template.

| Field | Meaning |
| --- | --- |
| `mode` | Required. The supported value is `"solar"`. |
| `reference_sat` | Required spacecraft ID in the scene. Its orbit sets the observer position for all generated angles. It may be outside the eligible teams, and its visibility and resource state do not change team eligibility. |
| `epoch` | `"release"` by default. Evaluate at each request's exact `release_ms` after `epoch_utc`. Use `"scene"` to evaluate at elapsed time zero for the entire scene. |
| `offset_deg` | Finite number in [−360, 360], default 0. A positive angle adds a right-handed rotation about local +X. |

Only requests that omit `roll_deg` receive a generated angle. Explicit numbers, including zero, retain their supplied values even with a nonzero offset. A JSON `null` is invalid. Without the top-level `roll` object, every request must provide `roll_deg`. The prepared scene always contains a numeric angle for each request.

When configured, `metadata.geometry.roll` records the four resolved settings, the model description in `model` and the request IDs assigned an angle in `generated_ids`, in input order. The list is empty if all angles were explicit. The input template remains unchanged.

## Geometry and sign

The reference spacecraft is propagated with SGP4 at the selected instant, independently of the visibility sampling grid. The [offline coordinate backend](geometry.en.md) computes the spacecraft and Sun positions in GCRS. Subtract the spacecraft position from the Sun position, discard the range, and transform the resulting direction to ICRS. Retaining a finite distance during this final transformation would change the origin of the ray.

For target right ascension $a$ and declination $d$, the instrument's zero-roll +Y and +Z axes are the east and north tangent vectors

$$
E=(-\sin a,\cos a,0), \qquad
N=(-\sin d\cos a,-\sin d\sin a,\cos d).
$$

The supplied right ascension defines the tangent frame at either celestial pole. The local +X axis points at the target. Positive roll $r$ carries +Z to $N\cos r-E\sin r$. For unit solar direction $s$, compute

$$
r = \operatorname{atan2}(-s\cdot E, s\cdot N).
$$

Convert to degrees, add `offset_deg` and wrap the result to [−180°, 180°). A Sun due east gives −90° at zero offset. If the norm of the projected unit direction is at most $10^{-10}$, alignment is undefined to the model's tolerance. Preparation reports the request ID and asks for an explicit angle. This covers both solar and anti-solar alignment.

The angle stays fixed after preparation. The reference may be in eclipse because this model uses the geometric solar direction. It omits spacecraft-velocity aberration, tracking during exposures, panel articulation and thermal constraints. Solar avoidance and illumination calendars are evaluated independently. A generated angle alone gives no guarantee of exposure feasibility.

## Verification

Run `python -m unittest discover -s tests -p "test_roll.py" -v`. The tests reconstruct +Z from the simulator's attitude quaternion and compare it with a vector projection using scalar propagation, a direct TEME-to-GCRS transformation and an independent rotation about the boresight. Both computations use the installed SGP4 and Astropy libraries. The tests also cover explicit overrides, off-grid release times, a reference outside the team, polar coordinates and singular directions.
