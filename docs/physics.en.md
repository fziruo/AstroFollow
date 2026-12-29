# Execution model

Every clock is integer elapsed milliseconds from the scenario's UTC epoch. All intervals are half-open. At a boundary the engine first completes all previously committed activities, then releases new requests, then takes one atomic batch of decisions from the same snapshot. The horizon only settles outstanding activities. A committed reservation cannot be interrupted or filled with another platform job during pre-wait.

## Attitude and cadence

Fixed target attitudes use the active right-handed rotation `Rz(ra) Ry(-dec) Rx(roll)`. The instrument looks along local +X. With zero roll, +Y follows increasing right ascension and +Z points north. The shortest relative rotation includes roll. If your upstream convention uses the opposite sign with the same axes and zero, negate the angle before importing.

For angle θ, maximum speed v and acceleration a, the symmetric rest-to-rest motion takes `2 sqrt(θ/a)` seconds when θ ≤ v²/a, and `θ/v + v/a` otherwise. Round up to milliseconds, then add the settling interval. The initial attitude is treated as aligned. Returning to the same request without intervening reorientation costs zero. Distinct requests with identical orientations still incur settling. Radio transitions use their own acquisition times.

A visit starts simultaneously for every member and must fit one window on each spacecraft. The revisit gap runs from the previous exposure end to the next start. At least one team member must be free to make a booking. Others may finish an existing job first if they can still arrive in time. A mission supplies the legal teams explicitly.

## Power and data

At every boundary, accumulate `(solar − base − sum(extra loads)) × elapsed_ms / 3,600,000` Wh. Solar power applies only in the light. Cap the battery at its usable capacity. A negative prefix below −1e−9 Wh fails even if later sunlight would recharge the battery. Tiny numerical deficits carry across clock events and are rounded only for display.

The admission check includes the remaining CPU load and energy needed to survive all remaining standby intervals. The engine precomputes this reserve backward from the horizon. When energy alone prevents a job, the next recovery check considers interior start times across illumination and fixed-load boundaries. It can find a short feasible interval even when both endpoints fail. This search does not recover geometric events absent from the input calendars.

A synchronized visit produces one product per participant. CPU work can overlap pointing or radio use on a different product. Only a complete, unprocessed raw product can be compressed. The recorder releases space on processing or transfer completion. Only prior irrevocable releases may count toward a new exposure. Expired data remain stored. Completion at the deadline counts as timely.

One transmitter occupies its spacecraft platform. Antenna preparation occupies the spacecraft, and only the actual transfer occupies the receiver. A continuous segment on the same station and pass can use the configured continuation cost. Waiting, station changes and new passes require reacquisition. Each offered segment transfers the largest integer kB amount that fits its gap, remaining product and energy constraints.

## Limits

The action menu is event-driven. It offers one exposure opportunity per eligible group and a maximal transfer per eligible gap within the lead time. It does not enumerate every possible start or packet length. A controller can ask for an additional wake-up. The model assumes a fixed slew axis, independent constant loads and prescribed contact rates. It omits intermediate attitude avoidance, reaction-wheel momentum, tracking error and link fading.

[API and metric definitions](api.md) · [Chinese formulas and validation](physics.md)
