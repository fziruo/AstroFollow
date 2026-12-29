# AstroFollow

**A time-domain astronomy simulator for multi-spacecraft follow-up and data delivery.**

[简体中文](README.zh-CN.md) · [Controller API](docs/api.md) · [Benchmarks](benchmarks/v1/README.md) · [Model assumptions](docs/geometry.en.md) · [Changes](CHANGELOG.md)

What happens after a transient alert arrives? AstroFollow checks which spacecraft can point at the source together, when they can revisit, whether they can power and store the exposure, and when the resulting products reach a ground receiver. A controller supplies the decisions through a Python callback or a local JSON Lines stream. You can keep its code and weights in a separate process.

## Run the examples

Use Python 3.11 or later from the source directory. The simulator, benchmarks, replay and audit need only the standard library. These commands run offline. To install the library and CLI, run `python -m pip install .`.

~~~sh
python demo.py --lang en
python -m astrofollow benchmark benchmarks/v1
python -m astrofollow benchmark benchmarks/coverage-v1
~~~

In the short example, two spacecraft capture the same burst. At 10 seconds, one can resume the old transfer while compressing a new product, or send the new product first. The new product arrives at 15 seconds in one trace and at its 14-second deadline in the other. Both traces have the same exposures. Read the [scenario](examples/survey.json) and [two](examples/first.jsonl) [responses](examples/second.jsonl).

### Coverage 01

How much science can two images deliver? The [coverage benchmarks](benchmarks/coverage-v1/README.md) have four fixed, externally supplied decision records. Each produces two images and sends 8,000 kB.

| Optional model | Decision that changes | Outcome |
| --- | --- | --- |
| [Wide fields](docs/fields.md) | Delay the second exposure until a new alert arrives and a revisit is due | 3 of 5 targets complete in the early trace, all 5 in the later one |
| [Gravitational-wave localization](docs/gw.md) | Switch the second pointing after a map revision | Union coverage changes from 40% to 90%, on-time coverage from 5% to 75% |

Each pointing is a regular request. A controller sees potential target visits or marginal sky probability alongside each feasible exposure. Original point-source scenes need no changes. The [optional FITS reader](docs/skymap.md) converts local HEALPix maps to JSON for offline replay.

### Follow-up 01

The [public benchmark](benchmarks/v1/README.md) follows a synthetic sky for two hours with six spacecraft, four stations, twelve requests and sixteen requested visits. The open and limited fixtures hold exposures and processing jobs fixed and use case-specific transmission replies.

| Receiver condition | Visits completed | Products on time | Products still aboard |
| --- | ---: | ---: | ---: |
| 6,000 kB/s | 12/16 | 8/17 | 2 |
| 750 kB/s | 12/16 | 3/17 | 10 |
| All channels reserved | 11/16 | 0/15 | 15 |

When all receivers are unavailable, one spacecraft runs out of space for a new product and a joint exposure disappears from the menu. The numbers describe the included decision records. They are not performance targets for a scheduling method.

## Inspect a run

~~~sh
python -m astrofollow validate benchmarks/v1/open.json
python -m astrofollow run benchmarks/v1/open.json --replay benchmarks/v1/open.jsonl -o runs/result.json
python -m astrofollow verify benchmarks/v1/open.json runs/result.json
python -m astrofollow metrics benchmarks/v1/open.json runs/result.json -o runs/metrics.json
~~~

`audit` reconstructs physical commitments and accounting from the scenario and trace. `verify` also replays every response and checks the complete trace. `extract` exports the responses, including waits. Save the exact prepared input, replies, result and package version with an experiment.

## Bring a controller

Use `simulate(scene, decide)` or launch `python -m astrofollow run examples/survey.json --interactive` from your application. Each line contains a snapshot of released requests, available actions and conflicts. Answer with the current run and decision IDs and a list of compatible actions. An empty list waits. The first response in the short example is

~~~json
{"run_id":"paired-01","decision_id":"1@0","select":["obs/BURST/A+B"]}
~~~

See the [wire format and Python example](docs/api.md) and [working subprocess test](tests/test_exchange.py). The simulator has no built-in scheduler, scientific objective, plotting stack or remote service.

## Generate a new campaign

The optional orbit stack adds SGP4 propagation, celestial coordinates, solar roll and contact windows. Install it using `python -m pip install ".[orbit]"`. With Python 3.11, `python -m pip install --upgrade -r requirements-orbit.txt` installs the tested numerical stack and refreshes the Earth orientation and leap-second data. Propagation then runs offline. See [the reference environment](benchmarks/v1/README.md#rebuild-the-geometry-or-design-a-variant) for the historical table used by the frozen examples.

~~~sh
python -m astrofollow campaign benchmarks/v1/open.recipe.json -o runs/campaign.json
python -m astrofollow validate runs/campaign.json
~~~

| Stage | What you can specify |
| --- | --- |
| [Campaign](docs/campaign.md) | Equipment, stations, horizon and a self-contained recipe |
| [Constellation](docs/constellation.md) | Orbital planes, altitude, inclination, phase and repeating payload roles |
| [Alerts](docs/alerts.md) | Fixed counts or Poisson arrivals, fields or all-sky directions, exposure and revisit requirements |
| [Nominal roll](docs/roll.md) | Solar projection at release or epoch, reference spacecraft, offset or explicit per-target override |
| [Geometry](docs/geometry.en.md) | Earth, Sun and Moon constraints, illumination and ground contacts |
| [Resource physics](docs/physics.en.md) | Attitude motion, battery reserve, concurrent processing and data accounting |

Add `--template` to stop before propagation, edit the TLEs or requests, and pass the resulting template to `prepare`. You can also supply prepared calendars from another source. `generate` is a separate fast synthetic window generator for load testing. It does not propagate orbits.

## Scope and reproduction

This research simulator handles point sources, circular fields, localization updates, simultaneous exposure by an eligible group, revisits, onboard processing and segmented delivery. Visibility is evaluated at each pointing center. Probability coverage counts pixel centers within the union of exposures. Detection efficiency, detector images, continuous relay coverage and flight operations are outside the model. Short occultations can fall between samples.

Run `python -m unittest discover -v` to check the source tree. Tests requiring optional packages skip when those packages are absent. A wheel installs the CLI and library. Use the source distribution for examples, benchmark data, tests and guides.

[Contributing](CONTRIBUTING.md) · [Citation metadata](CITATION.cff) · [Third-party acknowledgments](THIRD_PARTY.md) · [MIT License](LICENSE) © 2026 fziruo
