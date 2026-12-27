"""Local horizon: trees, houses and hills around the observer."""

from __future__ import annotations

import re


def parse_horizon(text: str | None) -> list[list[float]]:
    """Read the lines of a horizon file as used by N.I.N.A. and Cartes du Ciel.

    One "azimuth altitude" pair per line in degrees, 0 = north, 90 = east, "#"
    starts a comment. Returns [azimuth, altitude] points sorted by azimuth and
    raises ValueError for a line that is not such a pair.
    """
    points: list[list[float]] = []
    for line in str(text or "").splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        azimuth, altitude = (float(value) for value in re.split(r"[\s,;]+", line))
        if not (0 <= azimuth <= 360 and -90 <= altitude <= 90):
            raise ValueError(f"not a direction: {line}")
        points.append([azimuth, max(altitude, 0.0)])
    # equal azimuths keep their order (vertical edges)
    return sorted(points, key=lambda point: point[0])
