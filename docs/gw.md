# Gravitational-wave sky coverage

The optional `gw` extension measures the probability mass covered by a
sequence of telescope pointings. A revised localization can change how
much probability lies inside **already observed fields**. The report keeps
that change separate from the gain attributed to each new exposure.

Use one localization history per scenario. Each map describes the same
event, possibly on a different grid. The extension accepts discrete
probability masses at sky directions. It treats an exposure as a circular
field with a sharp boundary. This geometric measure does not estimate
detection efficiency, source brightness or counterpart identification.

## Add a localization history

This runnable example reuses two pointings and a reply stream from the
[survey fixture](../examples/survey.json). Its two-point maps are synthetic
and deliberately small enough to check by hand. Run it at the project root.

```python
from astrofollow import replay, verify
from astrofollow.exchange import parse, read

scene = read("examples/survey.json")
scene["extensions"] = {
    "gw": {
        "pointings": {"BURST": 1, "WATCH": 1},
        "maps": [
            {
                "id": "m",
                "release_ms": 0,
                "pixels": [
                    {"id": "p", "ra_deg": 15.5, "dec_deg": 40, "probability": 0.4},
                    {"id": "q", "ra_deg": 85, "dec_deg": -12, "probability": 0.6},
                ],
            },
            {
                "id": "n",
                "release_ms": 7000,
                "pixels": [
                    {"id": "p", "ra_deg": 15.5, "dec_deg": 40, "probability": 0.7},
                    {"id": "q", "ra_deg": 85, "dec_deg": -12, "probability": 0.3},
                ],
            },
        ],
    }
}
with open("examples/first.jsonl", encoding="utf-8") as replies:
    result = replay(scene, map(parse, replies))
verify(scene, result)
report = result["extensions"]["gw"]
print(report["summary"])
```

| Time | What changed | Probability covered |
| --- | --- | --- |
| 4 s | BURST finishes a joint exposure. The two spacecraft count as one pointing. | 0.4 |
| 7 s | Map n replaces m. The same field gains 0.3 under the new localization. | 0.7 |
| 10 s | WATCH finishes its first exposure and covers the remaining mass. | 1.0 |
| 20 s | WATCH finishes its second exposure. Repeating the field adds no new mass. | 1.0 |

The first WATCH product arrives late. Its second visit delivers on time,
so the final on-time coverage reaches 1.0 despite a zero marginal sky gain
for the second visit.

## Input rules

* `pointings` maps existing observation request IDs to angular **radii**
  in degrees, greater than zero and at most 90. The request supplies the
  field center. Each request must be released at or after the first map.
  A pointing may belong to only one coverage extension.
* `maps` is a nonempty array with unique IDs and strictly increasing
  integer `release_ms` values between zero and the simulation horizon,
  inclusive. Each update replaces the entire previous map.
* Each map contains a nonempty `pixels` array. A sample needs a unique
  ID within the map, right ascension in [0,360) degrees, declination in
  [-90,90] degrees and a probability mass in [0,1]. A pixel contributes
  its entire mass when its center lies inside or on the field boundary.
  Overlapping pointings count the same sample once.
* The masses must sum to one within absolute tolerance 1e-9. Calculations
  divide by the supplied total to remove small normalization errors.
  If an external map stores probability density per steradian, multiply
  each density by its pixel's solid angle in steradians before normalizing.
  The [optional HEALPix converter](skymap.md) prepares these explicit
  samples from supported local FITS files. Pixel size affects the
  accuracy of the center-in-field approximation.

## Online decision data

`view["extensions"]["gw"]` contains the latest released `map` or `null`,
released `pointings`, a `summary`, and the `exposures` and `updates`
histories. Before the first map, the summary is zero and both histories
are empty. The view excludes future maps and unreleased pointings.

Each eligible exposure option has a `gw` object with three fields.

| Field | Meaning |
| --- | --- |
| `map_id` | Localization available at decision time, including for an exposure booked to start later. |
| `coverage_probability` | Mass inside the entire proposed field under this map. |
| `marginal_probability` | Mass inside this field outside the union of completed exposures. |

Every candidate uses the same completed coverage. Pending reservations
and other candidates leave that baseline unchanged. Adding two candidate
marginals can double-count their common area. The simulator preserves
menu order and leaves the selection to the external client.

## Interpreting a report

The final `result["extensions"]["gw"]` has the same structure as the online
report. `metrics(scene, result)["extensions"]["gw"]` contains its summary.
Under the current map the summary counts `exposures` and evaluates three
unions, each relative to the full probability mass.

| Summary field | Fields included in the union |
| --- | --- |
| `covered_probability` | All completed GW exposures. |
| `delivered_probability` | Exposures for which every participating spacecraft's product has reached the ground. |
| `on_time_probability` | Exposures for which all participating products arrived by their individual deadlines. |

Delivery flags on an exposure reflect the report time. A later delivery
can raise the second or third measure without changing the first. One
qualifying exposure suffices for a pixel, even if earlier attempts failed.

**Exposure history.** Each entry stores the action `event`, `request`,
`end_ms`, `delivered`, `on_time` and the three probability annotation fields.
The historical probabilities use the map available **at completion**.
Exposures are attributed in ascending order of end time, start time and
event number. This determines ownership of any shared mass in a tie.

**Map history.** Each entry in `updates` records `map_id`, `release_ms`,
`previous_probability`, `reprojected_probability` and their signed difference
`delta_probability`. The simulator projects all previously completed
pointings onto the new pixel centers. Pixel IDs may change or be reused.
A simultaneous map update takes effect before crediting the exposures
that finish at that time. The first update starts from zero.

As a consistency check, the sum of historical exposure marginals plus
the sum of signed map deltas equals current covered probability up to
floating-point rounding. Summing only the exposure marginals across
different localizations omits the effect of map revisions.
