# Coverage 01

Can two traces deliver the same number of files and achieve different sky coverage? These two synthetic scenarios hold data volume and ground contact fixed. Each includes two manually recorded command streams. Replay requires only Python 3.11+ and the standard library.

[中文说明与实验步骤](../../docs/coverage.zh-CN.md) · [Point-source suite](../v1/README.md) · [Controller API](../../docs/api.md)

~~~sh
python -m astrofollow benchmark benchmarks/coverage-v1
python -m astrofollow run benchmarks/coverage-v1/fields.json --replay benchmarks/coverage-v1/revisit.jsonl -o runs/revisit.json
python -m astrofollow verify benchmarks/coverage-v1/fields.json runs/revisit.json
python -m astrofollow run benchmarks/coverage-v1/gw.json --replay benchmarks/coverage-v1/east.jsonl -o runs/east.json
python -m astrofollow metrics benchmarks/coverage-v1/gw.json runs/east.json
~~~

The [manifest](manifest.json) ties each reply file to one scene. The checker validates normalized JSON digests of the scene, replies, actions and extension reports. It also runs a physical audit, replays the complete trace and checks the listed outcomes. The scenarios contain hand-specified windows, so reproducing these tests requires no propagation or downloads.

## Wide field 01

[Scene](fields.json) · [Early](early.jsonl) · [Revisit](revisit.jsonl) · [Field model](../../docs/fields.md)

A single spacecraft has two circular pointings of radius 2° at RA 359° and 2°, both on the equator. Each exposure lasts 4 s. The first exposure of WEST (0–4 s) credits FLASH, VARIABLE and REPEAT. The latter is in both fields, requires two visits, and can be observed again from 10 s. A new target, ALERT, enters the eastern field's target list at 8.5 s. TRANSIENT is visible in EAST throughout.

| Trace | EAST exposure | Targets credited to EAST | Complete targets | Credited visits |
| --- | --- | --- | ---: | ---: |
| early | 6.5–10.5 s | TRANSIENT | 3/5 | 4/6 |
| revisit | 12.5–16.5 s | ALERT, REPEAT, TRANSIENT | 5/5 | 6/6 |

The first eastern exposure begins too soon for REPEAT and is already running when ALERT arrives. Both traces send WEST at 18–22 s and EAST at 22–26 s. Both products arrive on time, including WEST at its exact deadline. The two traces therefore have the same physical visit count, storage requirement and delivered volume of 8,000 kB. Use `extensions.fields.credits` to identify the exposure responsible for each target visit.

## Localization 01

[Scene](gw.json) · [Side](side.jsonl) · [East](east.jsonl) · [GW model](../../docs/gw.md) · [Local FITS conversion](../../docs/skymap.md)

The five weighted directions on the initial map become six on a revised map. Both traces observe WEST at 0–4 s. Its footprint has probability mass 0.60 at completion. At 8 s, the revised map assigns 0.35 to exactly the same footprint. This change of −0.25 belongs to the localization update. The next exposure runs at 10.5–14.5 s.

| Trace | Second field mass | Overlap with WEST | New mass | Final covered and delivered | Delivered on time |
| --- | ---: | ---: | ---: | ---: | ---: |
| side | 0.05 | 0.00 | 0.05 | 0.40 | 0.05 |
| east | 0.75 | 0.20 | 0.55 | 0.90 | 0.75 |

WEST arrives at 22 s, two seconds late. The second exposure arrives on time at 26 s. In the east trace the on-time union includes 0.20 of overlap because the eastern product covers it too. Inspect `extensions.gw.updates` for changes from localization revisions and `extensions.gw.exposures` for marginal gains. Adding the original 0.60 to 0.55 would mix two different maps.

## Scope

The cases isolate time windows, cadence, overlap, map revision and ground delivery. They use tiny discrete distributions so each outcome can be checked by hand. They measure neither detection efficiency nor algorithm quality. Each field uses the visibility calendar of its pointing center. Changing exposure times, visibility or release times can change decision IDs. Supply new replies through the [external interface](../../docs/api.md) after such changes.
