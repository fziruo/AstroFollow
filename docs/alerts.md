# Generating synthetic alerts

`astrofollow.alerts.generate_alerts(config, roles)` builds a list of observation
requests using the Python standard library. It reads no orbit, alert catalog,
or scheduling policy. Use it to vary the arrival process, sky distribution
or required instruments independently of the orbital model.

## Example

This example creates eight requests in a circular sky field. Each observation
requires one optical instrument and one infrared instrument.

```python
from astrofollow.alerts import generate_alerts

roles = {"O1": "optical", "O2": "optical", "I1": "infrared"}
population = {
    "source_class": "transient",
    "count": 8,
    "release_ms": [0, 1_800_000],
    "window_ms": 600_000,
    "visits": 2,
    "gap_ms": 60_000,
    "exposure_ms": 20_000,
    "exposure_w": 30,
    "volume_kb": 40_000,
    "ttl_ms": 900_000,
    "roles": ["optical", "infrared"],
    "sky": {"ra_deg": 359, "dec_deg": 20, "radius_deg": 4},
}
config = {"seed": 42, "horizon_ms": 3_600_000, "populations": [population]}
requests = generate_alerts(config, roles)
print(requests[0]["teams"])
```

The result includes both eligible pairs. Place the list in
`template["scenario"]["requests"]` for a matching geometry template. Requests
omit `visibility` and `roll_deg`. Set the template's top-level `roll` to
`{"mode": "solar", "reference_sat": "O1"}` for automatic orientation, then
call `astrofollow.geometry.prepare(template)`. Alternatively, provide a
`roll_deg` for each request before preparation.

In a campaign recipe the top-level horizon and constellation supply
`horizon_ms` and `roles`. The `alerts` section contains just `seed` and
`populations`. To examine the generated requests before orbit calculations,
run this command at the project root.

```sh
python -m astrofollow campaign benchmarks/v1/open.recipe.json --template -o runs/geometry-input.json
```

Omit `--template` to compute a complete window scenario. Orbit preparation
requires the optional geometry dependencies.

## Population assumptions

Each population uses one of two arrival models.

* `count` fixes the number of events. Each event draws an independent uniform
  integer millisecond in the half-open interval `release_ms = [lo, hi]`.
  Equal endpoints specify a fixed arrival at `lo`. For a single scheduled
  test alert, set `count` to one and use equal endpoints.
* Replace `count` with `expected_count` for a homogeneous Poisson process over
  a nonempty interval. This parameter is the mean **over the entire interval**.
  For example, an average of three events per hour over two hours gives
  `expected_count = 6`. The generator draws exponential gaps and rounds
  arrival times down to milliseconds. Zero events and multiple arrivals at
  the same millisecond are both possible.

The release interval lies inside the simulation horizon. The observing
window ends at the earlier of `release_ms + window_ms` and `horizon_ms`.
Even a window too short for one exposure remains in the sample. Orbit
preparation can subsequently produce empty visibility windows. Keeping
these requests preserves the original population for response statistics.

| Parameter | Meaning |
| --- | --- |
| `source_class` | A label supplied by the caller. It carries no default rate or scientific score. |
| `visits`, `gap_ms` | Number of visits and minimum time from the end of one exposure to the next start. |
| `exposure_ms`, `exposure_w` | Duration and additional power drawn by each participating spacecraft. |
| `volume_kb`, `ttl_ms` | Product size per spacecraft and delivery budget measured from exposure completion. |
| `roles` | One required role per participating spacecraft. Repeated role names require distinct vehicles. |
| `priority` | Optional nonnegative metadata copied to each request. |

Durations and volumes are integer milliseconds and kB. Fixed properties are
shared within a population. Use multiple populations to model different
classes, time intervals or exposure settings. These choices describe a
synthetic workload and carry no empirical calibration.

## Sky directions

Omit `sky` for uniform solid angle on the full sphere. Right ascension
is uniform in [0, 360) degrees and the sine of declination is uniform
in [-1, 1]. For a fixed target provide `ra_deg` and `dec_deg` in `sky`.
The optional `radius_deg` defaults to zero and ranges up to 180 degrees.
A positive radius samples a circular cap uniformly in solid angle. At
angular separation θ and cap radius R, the ratio
`sin²(θ/2) / sin²(R/2)` is uniform on [0, 1]. This works at either
celestial pole and across the zero of right ascension.

## Eligibility and reproducibility

The `roles` argument maps spacecraft IDs to role names. For a requirement
of two optical and one infrared instrument, a fleet of three optical and
two infrared spacecraft gives six distinct teams. Each member appears at
most once per team. A missing role or insufficient spacecraft raises
`ValueError`.

By default every eligible team is included, up to 4,096 teams per request.
For larger sets, explicitly choose `max_teams` between 1 and 4,096. This
samples teams uniformly without replacement for each request, without
expanding the full combination space. **Sampling changes the eligible set.**
Keep the same generated inputs across scheduling experiments. The generator
rejects workloads above 100,000 realized requests or 1,000,000 spacecraft
memberships summed over all requests and their eligible teams.

The integer seed and one-based population position select independent random
streams for release times, sky directions and eligible teams. A population's
optional `seed` replaces both inputs. Reusing the same explicit seed shares
streams, useful for paired comparisons. Output IDs such as `P001-000001`
number arrivals within each population. Results are sorted by arrival time
and ID. Preserve the recipe, software versions and prepared scenario for an
exact experiment. For online evaluation pass only released requests through
the decision interface. Keep the full recipe and generated catalog offline.
