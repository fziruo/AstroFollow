"""Right-handed rotation about the boresight in the ICRS tangent frame."""

from math import atan2, cos, degrees, hypot, radians, sin


def solar_roll(request, unit_sun, offset_deg):
    """Orient local +Z towards the projected Sun, then rotate about +X."""
    ra, dec = radians(request["ra_deg"]), radians(request["dec_deg"])
    x, y, z = unit_sun
    east = -sin(ra) * x + cos(ra) * y
    north = -sin(dec) * (cos(ra) * x + sin(ra) * y) + cos(dec) * z
    if not hypot(east, north) > 1e-10:
        raise ValueError(f"{request['id']}: degenerate solar projection, supply roll_deg")
    # R_x(rho) maps the third basis vector to (0, -sin(rho), cos(rho)).
    angle = degrees(atan2(-east, north)) + offset_deg
    return (angle + 180) % 360 - 180
