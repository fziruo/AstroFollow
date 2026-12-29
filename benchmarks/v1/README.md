# Follow-up 01

**Six spacecraft, four receiving sites, twelve alerts and two hours of simulated time.** This synthetic point-source campaign compares two link rates with matched exposures and CPU jobs. The same sky is used in all three cases. The benchmark also tests whether a receiver outage can eventually prevent an exposure.

## Reproduce the fixtures

From the project root, with Python 3.11+ and no installed dependencies, run

~~~sh
python -m astrofollow benchmark benchmarks/v1
~~~

The command reads the local [manifest](manifest.json), checks every recipe, prepared scenario and reply stream, runs the independent physical audit, replays the decisions, and compares the actions and integer outcomes. It returns a nonzero exit status on a mismatch. Fingerprints use SHA-256 of sorted, compact JSON objects. Replies are hashed as a list of objects. The manifest is an integrity check, not proof of who supplied a file.

| Case | Change relative to open | Visits / requested | Products generated | On time | Late | Still aboard | All products on time, visits |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Open](open.json) | 6,000 kB/s per link | 12/16 | 17 | 8 | 7 | 2 | 4 |
| [Limited](limited.json) | 750 kB/s per link | 12/16 | 17 | 3 | 4 | 10 | 1 |
| [Blackout](blackout.json) | All receivers externally reserved | 11/16 | 15 | 0 | 0 | 15 | 0 |

These are **fixed integration fixtures**. They exercise explicit actions and waits. The 15 open and 11 limited transmission actions are case-specific. The outcomes do not measure the effect of changing rates under one fixed policy. They are neither a performance target nor an upper bound. The [open](open.jsonl) and [limited](limited.jsonl) records have identical exposure groups, exposure times and CPU jobs. Four products are partially sent in the limited case. The [blackout](blackout.jsonl) record has no transmissions. On S004 the queued data total 1,170,000 kB, leaving just 30,000 kB for a 180,000 kB product. In that state the next S002 + S004 observation cannot be offered. The blackout changes the set of feasible observations. Treat it as a separate control.

## Science and engineering assumptions

- Reference epoch is 2024-01-01 00:00 UTC. Two orbital planes at nominal 550 km and 53° inclination carry visible (VIS), near-infrared (NIR) and ultraviolet (UV) roles. These labels designate synthetic capabilities. All spacecraft have individual constrained batteries, recorders, processors and radios. The sites are virtual receivers, not named observatories.
- The configuration creates an early gamma-ray burst, two active galactic nucleus requests with three visits each, three dual-band supernova requests, four short UV alerts and two three-band flare requests. Revisit gaps are measured from the previous exposure end. Product deadlines start at the end of each exposure. The selected classes, field centers, response budgets and data volumes are illustrative engineering inputs, without astrophysical rate or sensitivity calibration.
- S001 provides the nominal solar roll at each release. All participants in the request use the resulting fixed angle. Pointing constraints include the Earth limb, Sun and Moon. Stored windows use a 20 s coarse grid with detected boundaries refined to 250 ms. A sub-grid event can be missed. These are not operational contact predictions.
- Alert `P005-000001` lacks a simultaneous three-role window. It stays in the denominator. A joint exposure counts once as a visit, and produces one product per member. The sample deliberately includes missed visits, partial transfers, deadlines and idle decisions.

## Compare a scheduler

Use the prepared JSON files as immutable inputs. Keep the recipe, reference logs and future alerts away from the online decision process. A public single seed is suitable for regression and demonstrations. For statistical comparisons use independent held-out seeds and report each paired case. Give every method the same frozen inputs, clock, information and resource constraints.

~~~sh
python -m astrofollow run benchmarks/v1/open.json --interactive -o runs/trial.json
python -m astrofollow verify benchmarks/v1/open.json runs/trial.json
python -m astrofollow metrics benchmarks/v1/open.json runs/trial.json -o runs/stats.json
~~~

The first command waits for an external controller on stdin. To practice with prerecorded responses, replace `--interactive` with `--replay benchmarks/v1/open.jsonl`. Report requested and completed visits, visits with all products on time, timely products per generated product, outstanding volume, and first-response times together. A run with no generated products has an undefined on-time fraction. The station utilization denominator is the union of contacts per station minus external reservations, summed over stations. It is zero during blackout, so the ratio is null.

## Rebuild the geometry or design a variant

[Open recipe](open.recipe.json) · [Limited recipe](limited.recipe.json) · [Blackout recipe](blackout.recipe.json)

~~~sh
python -m astrofollow campaign benchmarks/v1/open.recipe.json --template -o runs/template.json
python -m astrofollow prepare runs/template.json -o runs/rebuilt.json
python -m astrofollow campaign benchmarks/v1/limited.recipe.json -o runs/limited.json
~~~

For new computations, use Python 3.11 with `python -m pip install --upgrade -r requirements-orbit.txt`. This refreshes the local time tables at installation. Simulation itself runs offline.

The frozen 2024 examples used the [reference numerical stack](../../requirements-orbit.txt) with `astropy-iers-data==0.2026.5.4.1.4.54`. To reconstruct that historical environment in isolation, append this exact dependency to the installation command. Its leap-second table has expired for current use, so a fresh cache can produce a stale-table warning. Use the prepared JSON files directly for exact benchmark comparisons.

Preserve the originals. Orbit metadata, calendar edges and floating-point roll may vary across library versions and systems. A regenerated input with a different fingerprint is a distinct scenario. Give modified recipes a new run ID and keep the original per-case manifests with any published results.

[Campaign fields](../../docs/campaign.md) · [Controller and metrics](../../docs/api.md) · [Assumptions behind the geometry](../../docs/geometry.en.md)
