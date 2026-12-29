# Changelog

## 0.4.0

- Add two optional [sky coverage models](benchmarks/coverage-v1/README.md). Existing point-source scenarios retain the same decision and result structures.
- Track independent alert windows, exposure minima and revisit times for targets sharing one exposure. Attribute delivery to the original products of the observing team.
- Measure overlapping probability footprints, distinguish localization revisions from exposure gains and report observed, delivered and timely coverage for one event. Convert supported local FITS maps with the optional `skymap` extra.
- Expose coverage previews to external controllers, recompute final coverage in the audit and add four replayable fixtures. The caller still chooses every action.

## 0.3.0

- Generate multi-plane synthetic constellations, seeded point-source populations and nominal solar roll in a single campaign recipe.
- Replay Follow-up 01 from frozen windows with the standard library. The suite checks the input, recorded replies, physical execution, action digest and delivery metrics for each receiver condition.
- Add English and Chinese entry points, an API reference, physical assumptions, source attribution, MIT licensing and a cross-platform test workflow.
- Keep prepared `astrofollow.scenario/v1` inputs, the controller protocol and the manual examples. Existing templates with explicit roll values still work.

## 0.2.0

Added recovery checks inside short charging intervals, multiple receiving gaps, per-minute processor rates, optional IERS-A data and delivery metrics by team size. [Detailed changes in Chinese](docs/revisions.md).

## 0.1.0

Initial local simulator with event-driven commitments, power and recorder accounting, synchronized exposures, data delivery, external controllers and trace verification.
