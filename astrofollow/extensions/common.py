"""Spherical footprints shared by the two optional coverage models."""
from math import cos, isclose, radians, remainder, sin


def inside(pointing, direction, radius_deg):
    """Closed circular field. Use half angles for small fields and across RA zero."""
    a, b = pointing["dec_deg"], direction["dec_deg"]
    delta = remainder(direction["ra_deg"] - pointing["ra_deg"], 360.0)
    h = sin(radians(b - a) / 2)**2
    if abs(a) != 90 and abs(b) != 90:
        h += cos(radians(a)) * cos(radians(b)) * sin(radians(delta) / 2)**2
    edge = sin(radians(radius_deg) / 2)**2
    return h <= edge or isclose(h, edge, rel_tol=1e-13)
