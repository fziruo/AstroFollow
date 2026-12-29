# Preparing observation, sunlight and contact windows

`astrofollow.geometry.prepare(template)` converts a JSON-compatible orbit template into a validated `astrofollow.scenario/v1` dictionary. It leaves the input unchanged. The output contains calendars and fixed attitudes. An external scheduler or a recorded sequence supplies the decisions.

## Run the two-spacecraft example

From the source directory, use Python 3.11 or later and install the orbit extra. It requires NumPy ≥1.26, Astropy ≥7 and sgp4 ≥2.24. Astropy supplies local Earth orientation data through `astropy-iers-data`. See the [reference versions](../requirements-orbit.txt) for the Python 3.11 example.

```sh
python -m pip install ".[orbit]"
python -m astrofollow prepare examples/orbit.json -o runs/prepared.json
python -m astrofollow run runs/prepared.json --replay examples/orbit.jsonl -o runs/result.json
python -m astrofollow verify runs/prepared.json runs/result.json
```

Preparation runs offline after installation. The simulator can also replay the [prepared example](../examples/orbit-prepared.json) using only the standard library.

```python
import json
from pathlib import Path
from astrofollow.geometry import prepare

source = json.loads(Path("examples/orbit.json").read_text(encoding="utf-8"))
scene = prepare(source)
print(scene["requests"][0]["visibility"]["A"])
print(scene["satellites"]["A"]["sunlit"])
print(scene["links"][0]["windows"])
```

## Template contract

Use the [complete template](../examples/orbit.json) or expand a [synthetic constellation](constellation.md) with `python -m astrofollow campaign CONFIG --template`. Supply the following top-level fields. Only `roll` is optional.

| Field | Input |
| --- | --- |
| `scenario` | A [scenario](protocol.md) with UTC `epoch_utc` ending in `Z`, a positive `horizon_ms`, spacecraft, stations, links and observation requests. Omit each satellite's `sunlit`, each link's `windows` and each request's `visibility`. Keep station reservations. Leave `metadata.geometry` free. |
| `orbits` | Map each spacecraft ID to two 69-column printable ASCII TLE strings in order, with matching catalog numbers and checksums. Use elements close to the simulation interval. The backend does not refresh them or assess their age. |
| `sites` | Map each station ID to WGS84 geodetic `lon_deg` (east positive, −180 to 180), `lat_deg` (−90 to 90), ellipsoidal `height_m` (−1,000 to 100,000) and `min_elevation_deg` (0 to 90). |
| `geometry` | Shared sampling and angular constraints, listed below. |
| `roll` | Optional [nominal solar roll](roll.md). `{"mode":"solar","reference_sat":"A"}` fills missing `roll_deg` at each release. Optional `epoch` accepts `"release"` (default) or `"scene"`. Optional `offset_deg` defaults to zero. The reference may be outside the team. Explicit angles take precedence and are required without this object. |

### Geometry fields

| Field | Rule |
| --- | --- |
| `step_ms` | Positive integer spacing of the coarse samples. |
| `refine_ms` | Positive integer width of the final transition bracket, at most `step_ms`. |
| `earth_radius_km` | Spherical radius for occultation and shadow, 1 to 100,000 km. Sampled spacecraft must be outside it. |
| `earth_margin_deg` | Extra clearance above Earth's apparent limb, 0 to 180 degrees. |
| `sun_avoid_deg`, `moon_avoid_deg` | Minimum spacecraft-view angular separations from the body centers, each 0 to 180 degrees. |
| `iers_table` | Optional. Use `"B"` (default) for final Earth orientation data or explicitly choose `"A"` to allow local forecasts. |

## Calendar semantics

All windows are sorted, half-open `[start, end)` intervals in integer milliseconds elapsed from the scene epoch. Empty lists mean no interval was detected. The calendars span the full horizon. The engine applies release times, deadlines, exposure length, team overlap, resource limits and station reservations separately.

SGP4 propagates each orbit using WGS72. Astropy converts TEME positions to ITRS and GCRS at each sampled instant. Subtracting the GCRS spacecraft position from the built-in solar and lunar positions gives the corresponding sight lines.

- **Observation.** Each eligible spacecraft gets a visibility list. The fixed ICRS target's apparent GCRS direction must clear the solar and lunar cutoffs and lie farther from nadir than `asin(earth_radius_km / geocentric_distance_km) + earth_margin_deg`, with both terms in degrees.
- **Sunlight.** The Sun's center must be strictly above the geometric limb. Pointing margins do not affect this test. The model omits penumbra, panel attitude and spacecraft-velocity aberration.
- **Contact.** The ITRS station-to-spacecraft ray must reach the minimum elevation above the local WGS84 horizon. The model omits refraction, weather, terrain and link-budget variation.

## Precision and reproducibility

Astropy adds elapsed SI time to UTC. The grid includes both zero and the exact horizon. Samples with opposite states bracket a transition. Bisection narrows each bracket to at most `refine_ms`, then takes the confirmed visible side. Multiple transitions within one step can go undetected. Reduce `step_ms` and compare calendars to check for missed gaps or short passes. Refinement alone cannot recover an unseen event or bound orbit error.

The epoch must be at or after the selected local IERS table's first entry and the horizon must end strictly before its last entry. Preparation temporarily disables automatic downloads, uses the built-in ephemeris and restores Astropy settings on exit. Use separate processes for concurrent preparations because the settings are process-wide.

`metadata.geometry` records the input digest, sampling settings, package versions and selected IERS data version. `iers_predictions` reports whether UT1 or polar motion at the horizon endpoint uses a forecast. Archive the template and prepared scene together for reproducible runs.

With the reference dependencies, the synthetic example's 20 s grid and 100 ms refinement give A a first visibility interval of `[0, 1739140)` ms and contact of `[0, 272578)` ms. The joint exposure lasts 30 s. The [example replies](../examples/orbit.jsonl) deliver the two products through one station at 65 s and 100 s. [Geometry tests](../tests/test_geometry.py) check sampled classifications and edges using scalar propagation and independent terrestrial-frame calculations.
