"""Reference checks for attitude kinematics and the battery event calendar."""

from math import acos, ceil, cos, degrees, radians, sin, sqrt
from random import Random
import unittest

from astrofollow.physics import PowerModel, slew_ms


H = 3_600_000
ATTITUDE = {"rate_deg_s": 6, "accel_deg_s2": 4, "settle_ms": 170}


def target(name, ra=0, dec=0, roll=0):
    return dict(id=name, ra_deg=ra, dec_deg=dec, roll_deg=roll)


def axes(request):
    """Independent tangent-frame construction for the SO(3) trace formula."""
    ra, dec, roll = (radians(request[key]) for key in ("ra_deg", "dec_deg", "roll_deg"))
    direction = (cos(ra)*cos(dec), sin(ra)*cos(dec), sin(dec))
    east = (-sin(ra), cos(ra), 0)
    north = (-cos(ra)*sin(dec), -sin(ra)*sin(dec), cos(dec))
    y = tuple(cos(roll)*e + sin(roll)*n for e, n in zip(east, north))
    z = tuple(cos(roll)*n - sin(roll)*e for e, n in zip(east, north))
    return direction + y + z


class AttitudeTests(unittest.TestCase):
    def test_aligned_and_distinct_ids(self):
        a = target("a", 11, 20, 43)
        self.assertEqual(slew_ms(None, a, ATTITUDE), 0)
        self.assertEqual(slew_ms(a, a.copy(), ATTITUDE), 0)
        self.assertEqual(slew_ms(a, dict(a, id="b"), ATTITUDE), 170)

    def test_acceleration_limit_cruise_limit_and_boundary(self):
        # At 4 deg/s² it takes 1.5 s to reach 6 deg/s. Two ramps cover 9°.
        for angle, ms in [(4, 2000), (9, 3000), (21, 5000), (180, 31500)]:
            with self.subTest(angle=angle):
                self.assertEqual(slew_ms(target("a"), target("b", angle), ATTITUDE), ms + 170)

    def test_wrap_roll_pole_and_small_angles(self):
        self.assertEqual(slew_ms(target("a", 359), target("b", 3), ATTITUDE), 2170)
        self.assertEqual(slew_ms(target("a", roll=179), target("b", roll=-177), ATTITUDE), 2170)
        north = target("a", 0, 90)
        self.assertEqual(slew_ms(north, target("b", 30, 90, -30), ATTITUDE), 170)
        self.assertEqual(slew_ms(north, target("b", 30, 90, 30), ATTITUDE), 11670)
        self.assertEqual(slew_ms(target("a"), target("b", 1e-8), ATTITUDE), 171)
        self.assertEqual(slew_ms(target("a"), target("b", 1.000001), ATTITUDE), 1171)

    def test_arbitrary_attitudes_use_frame_rotation(self):
        rng = Random(51)
        for _ in range(100):
            a, b = (target(name, rng.random()*360, rng.uniform(-90, 90),
                           rng.uniform(-180, 180)) for name in ("a", "b"))
            trace = sum(x*y for x, y in zip(axes(a), axes(b)))
            angle = degrees(acos((trace - 1)/2))
            duration = sqrt(angle) if angle <= 9 else angle/6 + 1.5
            self.assertEqual(slew_ms(a, b, ATTITUDE), ceil(duration*1000) + 170)
            self.assertEqual(slew_ms(a, b, ATTITUDE), slew_ms(b, a, ATTITUDE))

    def test_finite_time_at_small_angle_and_low_acceleration(self):
        slow = dict(rate_deg_s=1e-12, accel_deg_s2=1e-12, settle_ms=0)
        self.assertEqual(slew_ms(target("a"), target("b", 5e-13), slow), 1415)
        self.assertEqual(slew_ms(target("a", roll=180), target("b", roll=-180), slow), 0)
        south = target("s", dec=-90)
        self.assertEqual(slew_ms(south, target("t", 30, -90, 30), slow), 0)

    def test_reject_invalid_motion(self):
        for key, value in [("rate_deg_s", 0), ("accel_deg_s2", -1),
                           ("rate_deg_s", float("nan")), ("settle_ms", 1.2)]:
            with self.subTest(field=key), self.assertRaises(ValueError):
                slew_ms(target("a"), target("b"), {**ATTITUDE, key: value})
        with self.assertRaises(ValueError):
            slew_ms(target("a"), target("b", dec=-91), ATTITUDE)


def model(light=(), *, hours=5, initial=4, capacity=4, base=1, solar=4):
    power = dict(capacity_wh=capacity, initial_wh=initial, base_w=base, solar_w=solar)
    return PowerModel(power, light, hours*H)


class PowerTests(unittest.TestCase):
    def test_saturation_zero_power_and_adjacent_light_boundaries(self):
        p = model([[H, 2*H], [0, H]], initial=1)
        loads = [(4*H, 5*H, 0), (3*H, 4*H, 1), (0, H, 1), (9, 9, 30)]
        expected = [[0, 1], [H, 3], [2*H, 4], [3*H, 3], [4*H, 1], [5*H, 0]]
        self.assertEqual(p.trace(loads), expected)
        self.assertEqual(p.trace(reversed(loads)), expected)
        self.assertTrue(p.feasible(loads))

    def test_cpu_overlap_and_unfinished_tail_are_both_charged(self):
        p = model(hours=3, base=0)
        cpu = (0, 3*H, 1)
        exposure = (H, 2*H, 2)
        self.assertTrue(p.feasible([cpu]))
        self.assertTrue(p.feasible([exposure]))
        self.assertFalse(p.can_commit(H, 3, [exposure, cpu]))
        self.assertEqual(p.advance(H, 2*H, 3, [exposure, cpu]), 0)
        with self.assertRaisesRegex(ValueError, "battery"):
            p.trace([cpu, exposure])

    def test_unrecoverable_negative_prefix_before_sunrise(self):
        p = model([[H, 5*H]], initial=1)
        self.assertTrue(p.feasible([]))
        self.assertFalse(p.feasible([(0, H, 1)]))
        with self.assertRaises(ValueError):
            p.advance(0, 5*H, 1, [(0, H, 1)])

    def test_insufficient_tail_reserve(self):
        p = model(hours=4)
        self.assertTrue(p.feasible([]))
        self.assertEqual(p.advance(0, H, 4, [(0, H, 1)]), 2)
        self.assertFalse(p.feasible([(0, H, 1)]))
        self.assertTrue(p.can_commit(H, 3, []))
        self.assertFalse(p.can_commit(H, 2.99, []))

    def test_prior_full_sun_cannot_cover_eclipse_longer_than_capacity(self):
        p = model([[0, 2*H]], capacity=2, initial=2, solar=20)
        self.assertFalse(p.feasible([]))
        self.assertFalse(p.can_commit(2*H, 2, []))
        self.assertTrue(p.can_commit(3*H, 2, []))
        self.assertTrue(p.can_commit(5*H, 0, []))
        with self.assertRaises(ValueError):
            p.trace([])

    def test_advance_clips_active_intervals_and_preserves_boundaries(self):
        p = model([[2*H, 3*H]])
        loads = [(0, H, 3), (3*H, 5*H, 8), (0, 4*H, 1)]
        self.assertEqual(p.advance(H, 3*H, 3, loads), 3)
        self.assertEqual(p.advance(H, H, 2, loads), 2)
        self.assertEqual(p.advance(0, H, 4, [(H, 2*H, 1000)]), 3)

    def test_millisecond_resolution_and_tolerance(self):
        p = PowerModel(dict(base_w=3600, solar_w=0, initial_wh=1, capacity_wh=1), [], 1000)
        self.assertEqual(p.trace([]), [[0, 1], [1000, 0]])
        self.assertEqual(p.advance(999, 1000, 0.001, []), 0)
        self.assertTrue(p.can_commit(999, 0.001 - 5e-10, []))
        self.assertFalse(p.can_commit(999, 0.001 - 2e-9, []))

    def test_finished_pulses_leave_no_draw_in_idle_tail(self):
        # Stress the difference in scale. Both loads end after just 2 ms.
        p = model(hours=7, base=0, initial=(10_000_000 + 0.8) / H)
        loads = [(0, 1, 10_000_000), (0, 2, 0.4)]
        self.assertTrue(p.feasible(loads))
        rows = p.trace(loads)
        self.assertAlmostEqual(rows[2][1], 0, delta=1e-12)
        self.assertEqual(rows[2][1], rows[-1][1])
        self.assertEqual(p.advance(0, 7*H, p.initial_wh, loads), rows[-1][1])

    def test_zero_watt_boundary_does_not_renew_tolerance(self):
        p = model([[0, H]], hours=2, initial=0, base=0.75e-9, solar=0)
        self.assertFalse(p.feasible([]))
        self.assertFalse(p.feasible([(0, H, 0)]))
        self.assertFalse(p.feasible([(0, 2*H, 0)]))
        with self.assertRaises(ValueError):
            p.trace([])
        self.assertAlmostEqual(p.minimum_charge(0, 0, []), -1.5e-9, delta=1e-18)

    def test_signed_minimum_tracks_overdraft_saturation_and_idle_tail(self):
        p = model([[H, 2*H]], hours=5, initial=1, capacity=2, solar=10)
        # An early -1 Wh deficit is followed by saturation and ends at -2 Wh.
        loads = [(0, H, 1), (2*H, 3*H, 1)]
        self.assertEqual(p.minimum_charge(0, 1, loads), -2)
        self.assertEqual(p.minimum_charge(H//2, 0, loads), -2)
        self.assertEqual(p.minimum_charge(H, -3, loads), -3)
        self.assertEqual(p.minimum_charge(5*H, 0.25, loads), 0.25)
        self.assertFalse(p.feasible(loads))
        with self.assertRaises(ValueError):
            p.trace(loads)
        with self.assertRaises(ValueError):
            p.minimum_charge(0, 2.5, loads)

    def test_signed_minimum_includes_initial_and_interior_states(self):
        p = model([[H, 5*H]], hours=5, initial=1)
        self.assertEqual(p.minimum_charge(0, 1, [(0, H, 2)]), -2)
        self.assertEqual(p.minimum_charge(H, 0.5, [(0, H, 2)]), 0.5)
        self.assertEqual(p.minimum_charge(H, 3, [(0, 2*H, 5)]), 1)

    def test_invalid_inputs(self):
        p = model()
        for load in [(-1, 10, 3), (0, 5*H+1, 3), (0, 5, float("nan")),
                     (3, 2, 1), (0, True, 1), (0, 1, -1), (0.1, 4, 1)]:
            with self.subTest(load=load), self.assertRaises(ValueError):
                p.feasible([load])
        for intervals in [[(0, 1), (0, 2)], [(H, H)], [(1, 10*H)]]:
            with self.subTest(intervals=intervals), self.assertRaises(ValueError):
                model(intervals)
        with self.assertRaises(ValueError):
            model(initial=5)
        with self.assertRaises(ValueError):
            model(base=-1)
        with self.assertRaises(ValueError):
            model(solar=float("inf"))

    def test_precheck_matches_independent_per_second_integration(self):
        rng = Random(27)
        for _ in range(160):
            seconds = 25
            power = dict(base_w=2, solar_w=7, initial_wh=0.01, capacity_wh=0.015)
            light = [(1000*t, 1000*(t+1)) for t in range(seconds) if rng.random() < 0.5]
            loads = []
            for _ in range(5):
                left, right = sorted(rng.sample(range(seconds+1), 2))
                loads.append((1000*left, 1000*right, rng.randrange(5)))
            p = PowerModel(power, light, seconds*1000)
            start = rng.randrange(seconds)
            initial = rng.randint(0, 54)
            joules = minimum = initial
            for t in range(start, seconds):
                sun = 7 if (1000*t, 1000*(t+1)) in light else 0
                extra = sum(w for a, b, w in loads if a <= 1000*t < b)
                joules = min(joules + sun - 2 - extra, 54)
                minimum = min(joules, minimum)
            reported = p.minimum_charge(start*1000, initial/3600, loads)
            self.assertAlmostEqual(reported, minimum/3600, places=12)
            self.assertEqual(p.can_commit(start*1000, initial/3600, loads), minimum >= 0)
            if minimum >= 0:
                end = p.advance(start*1000, seconds*1000, initial/3600, loads)
                self.assertAlmostEqual(end, joules/3600, places=12)
            else:
                with self.assertRaises(ValueError):
                    p.advance(start*1000, seconds*1000, initial/3600, loads)


if __name__ == "__main__":
    unittest.main()
