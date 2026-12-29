# Synthetic Walker Delta constellations

Use `build_constellation` to specify a circular shell by plane count, slot count, altitude, inclination and phase. It returns two-line element sets (TLEs) and role labels. Each role can identify a payload or equipment profile in a campaign. The generator makes no observing or scheduling decisions.

The function loads `sgp4` only when called. The project’s `orbit` extra includes it and the dependencies needed for [geometry preparation](geometry.en.md). A simulation with prepared windows can still run with the Python standard library.

## Create six spacecraft

~~~python
from astrofollow.constellation import build_constellation

config = {
    "epoch_utc": "2024-01-01T00:00:00Z",
    "planes": 2,
    "satellites_per_plane": 3,
    "altitude_km": 550,
    "inclination_deg": 53,
    "raan_deg": 0,
    "phase_deg": 0,
    "phasing": 1,
    "roles": ["A", "B", "C"],
    "first_id": 90001,
}
fleet = build_constellation(config)
print(fleet["epoch_utc"])
for name, lines in fleet["orbits"].items():
    print(name, fleet["roles"][name], *lines, sep="\n")
~~~

The result contains exactly three fields. `epoch_utc` preserves the input timestamp. `orbits` maps each local ID to a list of two 69-character ASCII strings without newlines. `roles` maps the same IDs to role labels. Local IDs start at `S001`, advance in slot order within each plane and expand beyond three digits as needed. The five-digit synthetic catalog numbers in the TLEs start at `first_id`. They have no association with actual catalog objects.

| Plane | Local IDs | Roles | RAAN (degrees) | Mean anomalies (degrees) |
| --- | --- | --- | --- | --- |
| 0 | S001, S002, S003 | A, B, C | 0 | 0, 120, 240 |
| 1 | S004, S005, S006 | A, B, C | 180 | 60, 180, 300 |

## Input contract

Pass one dictionary. Unknown keys, booleans in numeric fields, out-of-range values and non-finite numbers raise `ValueError`.

| Field | Required or default | Meaning and range |
| --- | --- | --- |
| `epoch_utc` | Required | UTC in `YYYY-MM-DDTHH:MM:SS[.ffffff]Z` form, with 0 to 6 fractional digits. The input and rounded TLE epoch must fall in 1957–2056. Leap-second labels are excluded. |
| `planes` | Required | Positive integer plane count, P. |
| `satellites_per_plane` | Required | Positive integer slot count, S. The fleet size is T = P × S. |
| `altitude_km` | Required | Nominal height above the WGS72 equatorial radius, 150–50,000 km. |
| `inclination_deg` | Required | 0–180 degrees. At 0 or 180 degrees after TLE rounding, only one plane is allowed because the ascending node is undefined. |
| `raan_deg` | 0 | Right ascension of the ascending node for plane zero, 0–360 degrees. |
| `phase_deg` | 0 | Mean anomaly of slot zero in plane zero, 0–360 degrees. |
| `phasing` | 0 | Integer F, 0 ≤ F < P. One step shifts a neighboring plane by 360/T degrees. |
| `roles` | `["A"]` | Nonempty array. Each label contains 1–96 ASCII letters, digits, underscores or hyphens. Labels repeat by slot, restarting in each plane. Unused trailing labels are ignored. |
| `first_id` | 90001 | Positive integer. The last catalog number, first_id + T − 1, must be at most 99999. |

## Phase and orbit conventions

Plane index p and slot index s both start at zero. Angles wrap at 360 degrees. The right ascension of the ascending node increases over a full revolution. Positive F advances the phase in successively numbered planes.

~~~text
RAAN(p)      = raan_deg  + 360 p / P
anomaly(p,s) = phase_deg + 360 s / S + 360 F p / T
~~~

The generator sets eccentricity, argument of perigee, drag and mean-motion derivatives to zero. It takes the nominal radius a = 6378.135 km + altitude_km and computes the mean motion as 60 × √(398600.8 / a³) radians per minute, with the WGS72 gravitational parameter in km³/s². The TLE stores revolutions per day. SGP4 applies perturbations, so propagated altitude varies around the nominal value.

TLE angles are rounded to four decimal places. Epochs are rounded to the nearest 0.00000001 day (864 microseconds), with ties rounded forward and carry into the following day handled before export. The original scenario time and encoded epoch can differ by up to 432 microseconds. Site and sky calculations also require the scenario interval to fall within the selected local Earth orientation table.

After export the generator verifies checksums, parses the serialized TLEs again and propagates each spacecraft at its encoded epoch. It rejects SGP4 errors, non-finite vectors and repeated position–velocity pairs. This check does not screen close approaches, ensure collision avoidance, or establish operational orbit accuracy. These synthetic elements are intended for simulation experiments.

## Scaling a campaign

To keep a 12:1:1 payload mix per plane, set `roles` to `["A"] * 12 + ["B", "C"]` in Python or provide the expanded 14-element array in JSON. Include matching profiles and update the role requirements of the alerts. For the example benchmark’s role names, substitute VIS, NIR and UV.

| Spacecraft | Planes | Slots per plane | F | A / B / C |
| --- | --- | --- | --- | --- |
| 14 | 1 | 14 | 0 | 12 / 1 / 1 |
| 42 | 3 | 14 | 1 | 36 / 3 / 3 |
| 126 | 9 | 14 | 1 | 108 / 9 / 9 |

Changing P also changes plane spacing and the inter-plane phase shift. To compare scheduling methods on identical orbits and windows, save and reuse the same prepared scene.

The campaign command reads the `constellation` block of a recipe. From the project root, generate a geometry template to inspect the TLEs or run the full window preparation.

~~~sh
python -m astrofollow campaign benchmarks/v1/open.recipe.json --template -o runs/geometry-input.json
python -m astrofollow campaign benchmarks/v1/open.recipe.json -o runs/scene.json
~~~

## Verification

~~~sh
python -B -m unittest discover -s tests -p test_constellation.py -v
~~~

The tests independently read the fixed-width fields, compute checksums and recover altitude from mean motion. They also check epoch rollover, role cycling, angle wrapping and distinct propagated states at 0, 7 and 24 hours for all three fleet sizes. Without the optional package, validation and the missing-dependency diagnostic remain testable.

## Large fleets and team limits

For 126 spacecraft with 108 VIS, 9 NIR and 9 UV roles, the three-role population has 8,748 possible teams. The alert generator limits the number of teams per request to 4,096. Bound the eligible set before preparing a campaign. For example, after loading the open recipe as a dictionary named `recipe`, set

~~~python
recipe["run_id"] = "large-example"
recipe["constellation"].update(planes=9, satellites_per_plane=14, phasing=1,
                               roles=["VIS"] * 12 + ["NIR", "UV"])
for population in recipe["alerts"]["populations"]:
    population["max_teams"] = 16
~~~

This samples eligible teams before evaluating visibility and changes which spacecraft may participate. Freeze the recipe, seed and generated input for a fair comparison. Producing the orbit lines is much cheaper than computing a full set of geometric windows.
