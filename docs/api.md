# AstroFollow API and decision protocol

AstroFollow runs an observation and delivery simulation from a prepared
scenario. Your client chooses which offered activities to commit together.
The simulator advances the clock, checks resources and records the outcome.
The core runs with Python 3.11 and its standard library. Orbit preparation
has optional dependencies.

## Try a recorded run

Run these commands from the project root. They use the checked-in
[scenario](../examples/survey.json) and [replies](../examples/first.jsonl).

```sh
python -m astrofollow validate examples/survey.json
python -m astrofollow run examples/survey.json --replay examples/first.jsonl -o runs/first.json
python -m astrofollow verify examples/survey.json runs/first.json
python -m astrofollow metrics examples/survey.json runs/first.json
python -m astrofollow extract examples/survey.json runs/first.json -o runs/replies.jsonl
```

This run makes nine decisions and commits ten activities. Three visits
generate four products, including two from a joint exposure. Three products
arrive on time and one arrives late. Only two visits have every product
delivered on time.

## Connect a scheduler

### Python callback

`simulate(scenario, decide)` validates and copies its input. It passes a fresh
snapshot to `decide(view)` once per nonempty menu and returns a result
dictionary. The example below uses recorded replies as a test client.
Replace the body of `decide` with a call to your own implementation.

```python
from pathlib import Path
from astrofollow import metrics, simulate, verify
from astrofollow.exchange import parse, read

scene = read("examples/survey.json")
rows = Path("examples/first.jsonl").read_text(encoding="utf-8").splitlines()
replies = iter(rows)

def decide(view):
    reply = parse(next(replies))
    if reply["decision_id"] != view["decision_id"]:
        raise ValueError("out-of-sequence reply")
    return reply

trace = simulate(scene, decide)
if next(replies, None) is not None:
    raise ValueError("unused reply")
print(verify(scene, trace))
print(metrics(scene, trace)["on_time"])  # 3
```

For fixed inputs, `replay(scene, replies)` accepts any iterable of reply
dictionaries and checks for both missing and surplus replies.
`astrofollow.exchange.read(path)` reads one UTF-8 JSON object.
`parse(text)` parses an object and rejects duplicate keys and nonfinite
numbers. Use one complete object per line in a reply file. Blank lines fail.

### Separate process

Start AstroFollow as a child process and keep the scheduler in your own
runtime. For a manual session, run this command.

```sh
python -m astrofollow run examples/survey.json --interactive -o runs/live.json
```

1. Read one UTF-8 JSON line from the child's standard output. A line with
   `schema` equal to `astrofollow.view/v1` needs one reply. Write the reply
   to standard input followed by a newline and flush immediately.
2. Continue until a line carries `"type": "result"`. Its `result` field
   contains the complete trace. Send no reply to this line. An empty mission
   can produce this line immediately. With `-o`, the file contains the inner
   trace and the process still emits the final envelope.
3. Check the exit status. Treat a missing result or a nonzero exit as a
   failed run. Read diagnostics from standard error. Keep diagnostic output
   separate from protocol messages.

The exchange is blocking. The caller controls timeouts and termination.
The simulator waits for one response after each snapshot, so reading all
stdout before sending a response will deadlock. The
[subprocess test](../tests/test_exchange.py) demonstrates both ends.
The CLI writes a requested output file only after successful execution
and checks. Choose an output path distinct from all input paths.

## Prepared scenario

`validate(scene)` returns `None` on success and raises `ValueError` for
invalid input. The CLI also reports a scenario digest and advisory warnings.
An infeasible request can still be a valid input. Retain it when measuring
coverage. Time fields are integer milliseconds from the UTC epoch or durations.
Volumes use decimal kB. Transmission and processing durations round **up**
to the next whole millisecond when fractional. Calendars contain sorted,
nonoverlapping `[start, end)` intervals inside the horizon. Adjacent
intervals may touch. Merge adjacent records for a single continuous pass
before running the simulation.

| Field | Meaning |
| --- | --- |
| `schema`, `run_id` | `astrofollow.scenario/v1` and a caller-defined run ID. Input identifiers have 1–96 ASCII letters, digits, underscores or hyphens. |
| `epoch_utc`, `horizon_ms` | A UTC timestamp such as `2030-01-01T00:00:00Z` and a positive duration. |
| `lookahead_ms` | Maximum time between commitment and the start of exposure or emission, including waiting and setup. |
| `acquisition_ms`, `continuation_ms` | Setup for a new radio session or a return from radio to observing, and the shorter or equal setup for a continuous session. |
| `satellites` | Nonempty map from satellite ID to a spacecraft description. |
| `stations` | Map from receiver ID to an object with a `reserved` calendar. Each station has one receiving channel. |
| `links` | Array of `sat`, `station`, positive integer `rate_kb_s` and contact `windows`. Each endpoint pair occurs at most once. |
| `requests` | Array of observation requests, possibly empty. |
| `metadata` | Optional JSON object. Included in the scenario digest and excluded from online views. |
| `extensions` | Optional nonempty object with `fields`, `gw` or both. Omit for original point sources. |

Each satellite has a `role` label, positive integer `capacity_kb`, a
`sunlit` calendar and the following three entries.

* `power` specifies `capacity_wh`, `initial_wh`, `base_w`, `solar_w`,
  `slew_w`, `radio_w` and `cpu_w`. The base draw runs continuously.
  Sunlight generates power only inside its calendar. Additional concurrent
  loads add together. The spacecraft must sustain standby through the horizon.
* `attitude` provides positive `rate_deg_s`, positive `accel_deg_s2` and
  nonnegative `settle_ms`. Initial pointing is aligned for the first exposure.
* `processor` is either `null` or an object with exactly one positive integer
  rate, `rate_kb_s` or `rate_kb_min`, plus `size_ratio` in [1e-12, 1] and
  `fidelity` in [0, 1]. For example, 50 MB/min is exactly 50000 kB/min.
  Compressed volume rounds up to whole kB.

### Requests

| Field | Meaning |
| --- | --- |
| `id`, `source_class` | Unique request ID and source label. Optional `event_id` can associate multiple requests. Optional nonnegative `priority` is available to the caller. |
| `ra_deg`, `dec_deg`, `roll_deg` | Fixed angles in degrees, respectively in [0,360), [-90,90] and [-360,360]. |
| `release_ms`, `close_ms` | First disclosure and latest permissible exposure end. Processing and transmission can continue after closing. |
| `visits`, `gap_ms` | Positive visit count and minimum time from the previous exposure end to the next start. |
| `exposure_ms`, `exposure_w`, `volume_kb` | Positive exposure duration, additional power per participating spacecraft and positive raw size per spacecraft. |
| `teams` | A nonempty list of alternative groups of distinct satellites. Each selected group observes simultaneously. Encode role requirements here. |
| `visibility` | One calendar per satellite in the union of eligible groups. The entire exposure must fit in one interval for every participant. |
| `ttl_ms` | Delivery budget from exposure completion. Delivery at the deadline is on time. Expiration leaves unsent data in storage. |

For synthetic windows, try `python -m astrofollow generate --seed 7 -o runs/scene.json`.
To build a scenario from orbits, see [geometry preparation](geometry.en.md),
[constellations](constellation.md), [synthetic alerts](alerts.md) and
[solar roll](roll.md). The `campaign` command combines these stages.
See the [benchmark guide](../benchmarks/v1/README.md) for the reference inputs
and the `benchmark` command.

### Optional coverage layers

Each layer maps physical request IDs to circular radii in degrees via
`pointings`. Every referenced ID must exist, belong to a single layer
and have a radius in (0, 90]. Requests outside the mappings use the
ordinary point-source model. Controllers supply the choices. A physical
exposure always creates one product per participating satellite.

* [Wide fields](fields.md) add independent target requirements. A single
  exposure can give several targets one visit each. The attribution stays
  fixed as products arrive.
* [GW searches](gw.md) add successive localizations for one event.
  Every map release reprojects completed exposures. The [FITS converter](skymap.md)
  is optional. The model accepts weighted pixel centers directly.

Attach the layer to a prepared input or to `scenario.extensions` before
`prepare`. Supply the pointing centers yourself. Visibility is that of
the center throughout the circular field. See [Coverage 01](../benchmarks/coverage-v1/README.md)
for both input files, command streams and worked summaries.

## Decision contract

At a common timestamp the engine settles all completed activities, releases
new requests and then builds a single menu. At the horizon it only settles
completions. Calendar edges, lookahead boundaries, arrivals, revisits,
commitment completions and explicit wakes can trigger checks. The engine
also rechecks unfinished work at intervals of at most 60 seconds. It sends
no message for empty menus. The offered activities sample feasible starts
and transmission sizes. They do not enumerate every continuous-time schedule.

### Snapshot fields

| Fields in `astrofollow.view/v1` | How to use them |
| --- | --- |
| `run_id`, `decision_id`, `now_ms` | Echo both IDs. The decision ID combines the one-based decision index and current time, for example `1@0`. |
| `epoch_utc`, `horizon_ms`, `acquisition_ms`, `continuation_ms`, `lookahead_ms` | Clock and setup parameters. |
| `satellites`, `stations`, `links` | Public equipment and calendars. Station reservations here describe external bookings. Check `running` for the simulation's commitments. |
| `requests` | Released requests with `completed` visits and `earliest_ms` for cadence. Other constraints may delay the next exposure. |
| `products`, `used_kb`, `charge_wh` | Generated products, current storage use and charge per satellite. |
| `running`, `last_platform` | All outstanding commitments, including future starts, and the latest platform commitment by satellite. |
| `options`, `conflicts` | Candidate activities sorted by ID and pairs of IDs that cannot be selected together. |
| `extensions` | Enabled layers only. Released targets and their credits, or the current localization and coverage. |

An exposure option may add `fields.targets` or `gw.marginal_probability`.
These previews use the completed exposures and published data at the
decision time. Pending actions, concurrent selections and future map
updates may change the final gain. Physical options with zero gain remain
available. Releases, target closing times, revisit times and preparation
for a revisit by a currently offered team can trigger new checks.
When a map update coincides with an exposure end, coverage uses the new
map. A map at the horizon affects the final report only.

Every option provides `id`, `kind`, `request`, `start_ms` and `end_ms`.
Copy IDs from the current menu. An ID may occur again in a later view.

* **expose** adds `team`, `visit` and a `setup_ms` map. At least one member
  must be free now. Other members may finish previous commitments before
  starting their own setup. You cannot insert another platform activity
  in a waiting gap after commitment. The previous visit must have finished.
* **process** adds `sat`, `product` and `output_kb`. The single onboard CPU
  starts immediately. Only intact raw products qualify. The CPU can run
  alongside observing or sending a different product. Storage savings apply
  on completion. A new exposure can rely on a prior committed release at or
  before exposure end, never a speculative release in its own batch.
* **transmit** adds `sat`, `product`, `station`, `send_kb` and scalar
  `setup_ms`. The platform must be free now. Setup occupies only the
  spacecraft. Emission occupies the receiver. Each segment frees its volume
  on completion. Later feasible gaps for one product and station may carry
  an `@start_ms` suffix. Immediate continuation requires an uninterrupted
  pass on the same satellite and station. Waiting or switching requires
  reacquisition.

### Reply

The first reply for the survey example is

```json
{"run_id":"paired-01","decision_id":"1@0","select":["obs/BURST/A+B"]}
```

Send distinct offered IDs in `select`. Order is immaterial. The engine
checks the entire batch for resource, request, product, station and combined
energy conflicts before committing anything. An invalid reply terminates
the run. Times, transfer sizes and team membership are fixed by the menu.

Use `"select": []` to wait. Optional `wake_ms` is an absolute offset from
the epoch with `now_ms < wake_ms <= horizon_ms`. It adds a check without
suppressing earlier events. This is a valid wait from the same example.

```json
{"run_id":"paired-01","decision_id":"6@15000","select":[],"wake_ms":17000}
```

## Trace, audit and replay

The `astrofollow.result/v1` object contains `run_id`, `scenario_sha256`
and five core collections. With coverage enabled, `extensions` adds the
final per-layer reports. The audit derives them from checked physical
actions and product ledgers using the same coverage models as the simulator.
`metrics` exposes their summaries in `extensions.fields` and `extensions.gw`.
The core visit and request counters always measure physical pointings.

* `decisions` logs all replies, including waits, with `at_ms`, `offered`,
  `select`, `wake_ms` and `decision_id`.
* `actions` adds `decision_id`, commitment time `at_ms` and one-based
  commitment order `event` to the selected options. Activity start and end
  order can differ from commitment order.
* `products` records `id`, `request`, `visit`, `sat`, `created_ms`,
  `deadline_ms`, `processed`, `fidelity`, `sent_kb`, `remaining_kb` and
  `delivered_ms`. Delivery time remains `null` until the last segment arrives.
* `summary` includes every request, even unobserved ones. Rows count requested
  and completed visits, generated products, deliveries, on-time products and
  pending kB.
* `energy` maps each satellite to `[time_ms, charge_wh]` samples at the epoch,
  sunlight and load boundaries, and horizon.

| Python call | Guarantee |
| --- | --- |
| `audit(scene, trace)` | Reconstructs commitments, geometry-window membership, transfers, volumes, storage, energy and summaries independently of the option generator. It shares the scenario validator and slew calculations. Charge comparison uses absolute tolerance 1e-9 Wh. |
| `recorded(trace)` | Yields the reply dictionaries in order. This function assumes an already checked trace. The CLI `extract` runs verification first. |
| `verify(scene, trace)` | Audits, replays the extracted replies and compares the complete normalized JSON digest. This also checks unselected offers, decision opportunities and exact action construction. |
| `metrics(scene, trace)` | Computes statistics on trusted data and checks volume balance. The CLI `metrics` first runs an audit. Use `verify` before analyzing a trace from another party. |

Use the same engine version and prepared scenario for exact replay. The
digest identifies the inputs but cannot authenticate their origin. After
changing a selection, regenerate subsequent replies against the new menus.
The original suffix may refer to decisions or products that no longer exist.

## Reading metrics

Undefined ratios and empty timing samples return JSON `null`. Timing summaries
contain `min_ms`, `median_ms` and `max_ms`.

| Metric | Population or denominator |
| --- | --- |
| `observed_requests`, `completed_requests` | Requests with at least one exposure, and requests completing every requested visit. Delivery is counted separately. |
| `first_response` | Release to first exposure start, once per observed request. Consult `unobserved` for excluded request IDs. |
| `visit_completion` | Completed visits divided by all requested visits. Joint exposures count once. |
| `complete_on_time_visits` | Visits whose entire group delivered on time. `by_team_size["2"].on_time_histogram[k]` counts two-member visits with exactly k on-time products. The group completion rate divides fully on-time visits by executed visits of that size. |
| `on_time_per_generated` | On-time products divided by all generated products, including pending ones. `on_time_raw` and `on_time_processed` split the numerator. |
| `delivery_age` | Exposure end to final receipt for all delivered products, including late deliveries. |
| `pending_expired`, `pending_expired_kb` | Undelivered products with deadlines at or before the horizon and their unsent volume. A late but complete delivery contributes to `late`. |
| `generated_kb` | Raw volume. Equals `compression_saved_kb + sent_kb + pending_kb`. Partial transfers count toward `sent_kb`. |
| `stations[id].utilization` | Actual emission time divided by the union of all contacts at that receiver after removing external bookings. |
| `station_totals.utilization` | Sum of used station times divided by sum of available station times. Parallel receivers each contribute their own time. |
| `spacecraft[id]` | `platform_utilization` divides setup, exposure and radio time by the horizon. Waiting gaps are excluded. `cpu_utilization` divides compute time by the horizon. Overlap is possible. `min_wh` and `end_wh` describe battery charge. |

## Common pitfalls

* **No radio options.** Check product readiness, contact gaps, energy and
  `lookahead_ms`. When lookahead is shorter than acquisition, a new session
  cannot start. Lookahead zero also excludes exposures needing positive setup.
* **Apparent missing decisions.** Empty menus advance time silently.
  A wake requests a recheck, with a callback only if options exist.
* **Online comparisons.** Keep unreleased requests, scenario seeds and final
  summaries outside the scheduler. Deep copies protect state against accidental
  mutation. Use independent processes and control file access for isolation.
  Shared traces can reveal decision preferences even when code stays private.
* **Scientific interpretation.** Report both coverage and product delivery.
  A high on-time fraction can coexist with many unobserved requests. Compute
  any scientific utility externally and record its version separately.
