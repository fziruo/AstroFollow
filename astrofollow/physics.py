"""Slew timing and piecewise-constant spacecraft energy accounting.

Angles are in degrees. Clock values are integer milliseconds. Powers are
watts, charges are Wh, and extra loads exclude the permanent bus draw.
"""

from bisect import bisect_right
from math import atan2, ceil, cos, degrees, fsum, hypot, inf, isfinite, radians, remainder, sin, sqrt


_MS_PER_HOUR = 3_600_000
_EPS_WH = 1e-9


def _number(x, name):
    if type(x) not in (int, float) or not isfinite(x):
        raise ValueError(f"{name} must be finite")
    return float(x)


def _nonnegative(x, name):
    x = _number(x, name)
    if x < 0:
        raise ValueError(f"{name} must be nonnegative")
    return x


def _ms(t, name):
    if type(t) is not int or t < 0:
        raise ValueError(f"{name} must be nonnegative integer milliseconds")
    return t


def _half_angle(value):
    wrapped = remainder(value, 360)
    return radians(180 if wrapped == -180 else wrapped) / 2


def _orientation(request):
    """Quaternion for Rz(RA) Ry(-Dec) Rx(roll), boresight along local +X."""
    ra = _number(request["ra_deg"], "ra_deg")
    dec = _number(request["dec_deg"], "dec_deg")
    roll = _number(request["roll_deg"], "roll_deg")
    if not -90 <= dec <= 90:
        raise ValueError("declination outside [-90, 90]")
    # At a pole, longitude is a rotation of the reference tangent frame.
    # Combine it with roll before taking trig functions so exact equivalent
    # frames coincide without discarding real motion at very small angles.
    if abs(dec) == 90:
        roll += ra if dec > 0 else -ra
        ra = 0
    z = _half_angle(ra)
    y = radians(-dec) / 2
    x = _half_angle(roll)
    cx, cy, cz = cos(x), cos(y), cos(z)
    sx, sy, sz = sin(x), sin(y), sin(z)
    return (cz*cy*cx + sz*sy*sx, cz*cy*sx - sz*sy*cx,
            cz*sy*cx + sz*cy*sx, sz*cy*cx - cz*sy*sx)


def _rotation_deg(previous, target):
    # q and -q describe the same attitude. The shorter chord gives half
    # the quaternion separation via atan2, without acos precision loss.
    a, b = _orientation(previous), _orientation(target)
    diff = hypot(*(u-v for u, v in zip(a, b)))
    total = hypot(*(u+v for u, v in zip(a, b)))
    return degrees(4 * atan2(min(diff, total), max(diff, total)))


def slew_ms(previous: dict | None, target: dict, attitude: dict) -> int:
    """Rest-to-rest shortest rotation with finite acceleration and settling.

    An initially aligned platform or a revisit without intervening pointing
    changes needs no rotation. Radio transitions are handled by the engine.
    """
    if previous is None or previous["id"] == target["id"]:
        return 0
    rate = _number(attitude["rate_deg_s"], "rate_deg_s")
    accel = _number(attitude["accel_deg_s2"], "accel_deg_s2")
    settle = _ms(attitude["settle_ms"], "settle_ms")
    if rate <= 0 or accel <= 0:
        raise ValueError("slew rate and acceleration must be positive")
    angle = _rotation_deg(previous, target)
    if angle == 0:
        return settle
    ramp_s = rate / accel
    if angle <= rate * ramp_s:
        elapsed_s = 2 * sqrt(angle / accel)
    else:
        elapsed_s = angle / rate + ramp_s
    # Avoid a phantom millisecond at an exact tick due to trig roundoff.
    duration = elapsed_s * 1000
    if not isfinite(duration):
        raise ValueError("slew duration is not finite")
    return settle + max(1, ceil(duration - 1e-9))


class _Depleted(ValueError):
    """A valid sequence of loads that requires more energy than available."""


class PowerModel:
    """Reusable sunlight calendar. No spacecraft state is mutated by checks.

    A load (start_ms, end_ms, watts) is active on [start_ms, end_ms).
    Loads can be unordered and concurrent. Invalid intervals raise ValueError.
    """

    def __init__(self, power: dict, sunlit: list, horizon_ms: int):
        self.horizon_ms = _ms(horizon_ms, "horizon_ms")
        self.capacity_wh = _nonnegative(power["capacity_wh"], "capacity_wh")
        self.initial_wh = _nonnegative(power["initial_wh"], "initial_wh")
        if not horizon_ms or not self.capacity_wh or self.initial_wh > self.capacity_wh:
            raise ValueError("invalid horizon, capacity or initial charge")
        base = _nonnegative(power["base_w"], "base_w")
        supply = _nonnegative(power["solar_w"], "solar_w")
        for key in ("slew_w", "radio_w", "cpu_w"):
            if key in power:
                _nonnegative(power[key], key)

        # Keep endpoints of adjacent sunlight intervals for the public trace.
        changes = {0: 0, horizon_ms: 0}
        for left, right in sunlit:
            self._window(left, right)
            if left == right:
                raise ValueError("sunlight interval must be nonempty")
            changes[left] = changes.get(left, 0) + 1
            changes[right] = changes.get(right, 0) - 1
        self._cuts = sorted(changes)
        self._net = []
        lit = 0
        for t in self._cuts[:-1]:
            lit += changes[t]
            if lit > 1:
                raise ValueError("overlapping sunlight intervals")
            self._net.append(lit * supply - base)

        # Backward minimum safe charge at each edge. If an eclipse requires
        # more than a full battery, earlier sunlight can never repair it.
        self._reserve = [0.0] * len(self._cuts)
        for i in range(len(self._net)-1, -1, -1):
            need = self._minimum(i, self._cuts[i])
            self._reserve[i] = inf if need > self.capacity_wh + _EPS_WH else need

    def _minimum(self, i, t):
        dt = self._cuts[i+1] - t
        return max(0.0, self._reserve[i+1] - self._net[i] * dt / _MS_PER_HOUR)

    def _window(self, left, right):
        _ms(left, "start_ms")
        _ms(right, "end_ms")
        if not left <= right <= self.horizon_ms:
            raise ValueError("backwards interval or end after horizon")

    def _sweep(self, start, stop, charge, loads, trace=None, *, allow_overdraft=False):
        """Integrate to stop, or just to the last outstanding load if None."""
        bound = self.horizon_ms if stop is None else stop
        self._window(start, bound)
        charge = _number(charge, "charge_wh")
        if charge > self.capacity_wh + _EPS_WH or (not allow_overdraft and charge < -_EPS_WH):
            raise ValueError("charge outside battery capacity")
        charge = min(charge, self.capacity_wh)
        minimum = charge
        events = {}
        for index, (left, right, watts) in enumerate(loads):
            self._window(left, right)
            watts = _nonnegative(watts, "extra load")
            left, right = max(start, left), min(bound, right)
            if left < right:
                events.setdefault(left, []).append((index, watts))
                events.setdefault(right, []).append((index, None))
        if stop is None:
            stop = max(events, default=start)
        i = bisect_right(self._cuts, start) - 1
        j = bisect_right(self._cuts, stop)
        for boundary in self._cuts[i+1:j]:
            events.setdefault(boundary, [])
        events.setdefault(stop, [])
        previous = start
        active = {}
        if trace is not None:
            trace.append([start, max(0.0, charge)])
        for t in sorted(events):
            if t > previous:
                # Rebuild the small set of concurrent draws. Subtracting a
                # finished pulse from a rounded sum can leave a phantom load.
                power = self._net[i] - fsum(active.values())
                charge += power * (t - previous) / _MS_PER_HOUR
                if charge < -_EPS_WH and not allow_overdraft:
                    raise _Depleted(f"battery depleted by {t} ms")
                # Keep roundoff debt within a sweep. Resetting it at every
                # boundary would grant extra energy for zero-watt loads.
                charge = min(charge, self.capacity_wh)
                minimum = min(minimum, charge)
                if trace is not None:
                    trace.append([t, max(0.0, charge)])
                previous = t
                if t == self._cuts[i+1]:
                    i += 1
            for index, watts in events[t]:
                if watts is None:
                    del active[index]
                else:
                    active[index] = watts
        return charge, stop, minimum

    def minimum_charge(self, now_ms, charge_wh, loads) -> float:
        """Lowest signed Wh from now through the horizon, including now.

        This diagnostic continues after an overdraft and clips only at capacity.
        Negative values quantify a deficit, not an executable battery state.
        """
        return self._sweep(
            now_ms, self.horizon_ms, charge_wh, loads, allow_overdraft=True
        )[2]

    def advance_balance(self, start_ms, end_ms, initial_wh, loads) -> float:
        """Carry numerical debt between events instead of rounding at each wake-up."""
        return self._sweep(start_ms, end_ms, initial_wh, loads)[0]

    def advance(self, start_ms, end_ms, initial_wh, loads) -> float:
        """Integrate the interval only, clipping all loads to its boundaries."""
        return max(0.0, self._sweep(start_ms, end_ms, initial_wh, loads)[0])

    def can_commit(self, now_ms, charge_wh, loads) -> bool:
        """Check remaining commitments and enough energy to idle thereafter."""
        try:
            charge, end, _ = self._sweep(now_ms, None, charge_wh, loads)
        except _Depleted:
            return False
        if end == self.horizon_ms:
            return True
        i = bisect_right(self._cuts, end) - 1
        return charge + _EPS_WH >= self._minimum(i, end)

    def feasible(self, loads) -> bool:
        return self.can_commit(0, self.initial_wh, loads)

    def trace(self, loads) -> list[list[int | float]]:
        """Full forward sweep; include every load and sunlight boundary once."""
        rows = []
        self._sweep(0, self.horizon_ms, self.initial_wh, loads, rows)
        return rows
