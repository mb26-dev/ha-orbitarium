"""Transits of satellites across the Sun and the Moon.

A transit is visible from a narrow strip on the ground: the places where the
satellite lies on the line of sight to the Sun or Moon. For every moment the
centre of that strip is the point where the line from the body through the
satellite meets the Earth (the centreline). This module scans the coming days
for centreline points close to home and describes each event.

Moon positions follow Meeus, Astronomical Algorithms, chapter 47 (main terms,
accuracy a few arc seconds), which is far better than the strip width needs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math

from .orbit import (
    DEG,
    Observer,
    SatRec,
    compass,
    gmst,
    jd_from_unix,
    look_angles,
    sun_direction,
)

AU_KM = 149597870.7
SUN_RADIUS_KM = 696000.0
MOON_RADIUS_KM = 1737.4
WGS84_A = 6378.137
WGS84_F = 1 / 298.257223563
WGS84_B = WGS84_A * (1 - WGS84_F)
WGS84_E2 = WGS84_F * (2 - WGS84_F)
EARTH_MEAN_RADIUS = 6371.0
# terrestrial time runs about 69 s ahead of UTC; the Moon moves 0.5" per second
DELTA_T_SECONDS = 69.0

# (D, M, M', F, sum_l in 1e-6 deg, sum_r in 1e-3 km), Meeus table 47.A
_MOON_LR = (
    (0, 0, 1, 0, 6288774, -20905355),
    (2, 0, -1, 0, 1274027, -3699111),
    (2, 0, 0, 0, 658314, -2955968),
    (0, 0, 2, 0, 213618, -569925),
    (0, 1, 0, 0, -185116, 48888),
    (0, 0, 0, 2, -114332, -3149),
    (2, 0, -2, 0, 58793, 246158),
    (2, -1, -1, 0, 57066, -152138),
    (2, 0, 1, 0, 53322, -170733),
    (2, -1, 0, 0, 45758, -204586),
    (0, 1, -1, 0, -40923, -129620),
    (1, 0, 0, 0, -34720, 108743),
    (0, 1, 1, 0, -30383, 104755),
    (2, 0, 0, -2, 15327, 10321),
    (0, 0, 1, 2, -12528, 0),
    (0, 0, 1, -2, 10980, 79661),
    (4, 0, -1, 0, 10675, -34782),
    (0, 0, 3, 0, 10034, -23210),
    (4, 0, -2, 0, 8548, -21636),
    (2, 1, -1, 0, -7888, 24208),
    (2, 1, 0, 0, -6766, 30824),
    (1, 0, -1, 0, -5163, -8379),
    (1, 1, 0, 0, 4987, -16675),
    (2, -1, 1, 0, 4036, -12831),
    (2, 0, 2, 0, 3994, -10445),
    (4, 0, 0, 0, 3861, -11650),
    (2, 0, -3, 0, 3665, 14403),
    (0, 1, -2, 0, -2689, -7003),
    (2, 0, -1, 2, -2602, 0),
    (2, -1, -2, 0, 2390, 10056),
    (1, 0, 1, 0, -2348, 6322),
    (2, -2, 0, 0, 2236, -9884),
)
# (D, M, M', F, sum_b in 1e-6 deg), Meeus table 47.B
_MOON_B = (
    (0, 0, 0, 1, 5128122),
    (0, 0, 1, 1, 280602),
    (0, 0, 1, -1, 277693),
    (2, 0, 0, -1, 173237),
    (2, 0, -1, 1, 55413),
    (2, 0, -1, -1, 46271),
    (2, 0, 0, 1, 32573),
    (0, 0, 2, 1, 17198),
    (2, 0, 1, -1, 9266),
    (0, 0, 2, -1, 8822),
    (2, -1, 0, -1, 8216),
    (2, 0, -2, -1, 4324),
    (2, 0, 1, 1, 4200),
    (2, 1, 0, -1, -3359),
    (2, -1, -1, 1, 2463),
    (2, -1, 0, 1, 2211),
    (2, -1, -1, -1, 2065),
    (0, 1, -1, -1, -1870),
    (4, 0, -1, -1, 1828),
    (0, 1, 0, 1, -1794),
)


def moon_position(jd: float) -> tuple[float, float, float]:
    """Geocentric position of the Moon in km, equatorial of date."""
    t = (jd + DELTA_T_SECONDS / 86400.0 - 2451545.0) / 36525.0
    lp = 218.3164477 + 481267.88123421 * t - 0.0015786 * t * t + t ** 3 / 538841.0
    d = 297.8501921 + 445267.1114034 * t - 0.0018819 * t * t + t ** 3 / 545868.0
    m = 357.5291092 + 35999.0502909 * t - 0.0001536 * t * t
    mp = 134.9633964 + 477198.8675055 * t + 0.0087414 * t * t + t ** 3 / 69699.0
    f = 93.2720950 + 483202.0175233 * t - 0.0036539 * t * t
    a1 = 119.75 + 131.849 * t
    a2 = 53.09 + 479264.290 * t
    a3 = 313.45 + 481266.484 * t
    e = 1.0 - 0.002516 * t - 0.0000074 * t * t
    D, M, MP, F = d * DEG, m * DEG, mp * DEG, f * DEG
    sl = 0.0
    sr = 0.0
    for cd, cm, cmp_, cf, kl, kr in _MOON_LR:
        arg = cd * D + cm * M + cmp_ * MP + cf * F
        corr = e ** abs(cm)
        sl += kl * corr * math.sin(arg)
        sr += kr * corr * math.cos(arg)
    sb = 0.0
    for cd, cm, cmp_, cf, kb in _MOON_B:
        arg = cd * D + cm * M + cmp_ * MP + cf * F
        sb += kb * (e ** abs(cm)) * math.sin(arg)
    sl += 3958 * math.sin(a1 * DEG) + 1962 * math.sin((lp - f) * DEG) + 318 * math.sin(a2 * DEG)
    sb += (-2235 * math.sin(lp * DEG) + 382 * math.sin(a3 * DEG) + 175 * math.sin((a1 - f) * DEG)
           + 175 * math.sin((a1 + f) * DEG) + 127 * math.sin((lp - mp) * DEG) - 115 * math.sin((lp + mp) * DEG))
    lam = (lp + sl / 1e6) * DEG
    beta = (sb / 1e6) * DEG
    dist = 385000.56 + sr / 1000.0
    eps = (23.439291 - 0.0130042 * t) * DEG
    x = math.cos(beta) * math.cos(lam)
    y = math.cos(beta) * math.sin(lam)
    z = math.sin(beta)
    return (
        dist * x,
        dist * (y * math.cos(eps) - z * math.sin(eps)),
        dist * (y * math.sin(eps) + z * math.cos(eps)),
    )


def sun_position(jd: float) -> tuple[float, float, float]:
    """Geocentric position of the Sun in km, equatorial of date."""
    u = sun_direction(jd + DELTA_T_SECONDS / 86400.0)
    return (u[0] * AU_KM, u[1] * AU_KM, u[2] * AU_KM)


def moon_illumination(jd: float) -> float:
    """Illuminated fraction of the Moon (0..1)."""
    m = moon_position(jd)
    s = sun_direction(jd)
    r = math.sqrt(m[0] ** 2 + m[1] ** 2 + m[2] ** 2)
    cos_e = (m[0] * s[0] + m[1] * s[1] + m[2] * s[2]) / r
    return (1.0 - cos_e) / 2.0


BODIES = {
    "sun": (sun_position, SUN_RADIUS_KM),
    "moon": (moon_position, MOON_RADIUS_KM),
}


def _norm(v):
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def centreline_point(sat: tuple[float, float, float], body: tuple[float, float, float]):
    """Where the line from the body through the satellite meets the WGS84 ellipsoid.

    Returns the inertial point (km) or None when the line misses the Earth.
    """
    dx = sat[0] - body[0]
    dy = sat[1] - body[1]
    dz = sat[2] - body[2]
    n = math.sqrt(dx * dx + dy * dy + dz * dz)
    dx, dy, dz = dx / n, dy / n, dz / n
    # scale z so the ellipsoid becomes a sphere of radius a
    k = WGS84_A / WGS84_B
    px, py, pz = sat[0], sat[1], sat[2] * k
    qx, qy, qz = dx, dy, dz * k
    a = qx * qx + qy * qy + qz * qz
    b = 2 * (px * qx + py * qy + pz * qz)
    c = px * px + py * py + pz * pz - WGS84_A * WGS84_A
    disc = b * b - 4 * a * c
    if disc < 0:
        return None
    s = (-b - math.sqrt(disc)) / (2 * a)
    if s < 0:
        return None
    return (sat[0] + s * dx, sat[1] + s * dy, sat[2] + s * dz)


def geodetic(point, jd: float) -> tuple[float, float]:
    """Latitude and longitude (deg) of an inertial point on the surface."""
    th = gmst(jd)
    x = math.cos(th) * point[0] + math.sin(th) * point[1]
    y = -math.sin(th) * point[0] + math.cos(th) * point[1]
    p = math.hypot(x, y)
    lat = math.atan2(point[2], p * (1 - WGS84_E2))
    lon = math.atan2(y, x)
    return lat / DEG, ((lon / DEG + 540.0) % 360.0) - 180.0


def ground_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great circle distance in km."""
    p1 = lat1 * DEG
    p2 = lat2 * DEG
    dp = p2 - p1
    dl = (lon2 - lon1) * DEG
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_MEAN_RADIUS * math.asin(min(1.0, math.sqrt(h)))


def bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial bearing from point 1 to point 2 in degrees."""
    p1 = lat1 * DEG
    p2 = lat2 * DEG
    dl = (lon2 - lon1) * DEG
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.atan2(y, x) / DEG + 360.0) % 360.0


@dataclass
class Transit:
    """A transit of a satellite across the Sun or the Moon near home."""

    norad: int
    body: str
    time: float
    latitude: float
    longitude: float
    distance_km: float
    direction: str
    bearing: float
    half_width_km: float
    duration_s: float
    satellite_elevation: float
    satellite_azimuth: float
    body_elevation: float
    range_km: float
    body_illumination: float | None
    track: list[list[float]] = field(default_factory=list)

    @property
    def in_path(self) -> bool:
        return self.distance_km <= self.half_width_km


class _Scanner:
    """Shared state for one satellite and one body."""

    def __init__(self, sat: SatRec, body: str, home: Observer) -> None:
        self.sat = sat
        self.body = body
        self.body_fn, self.body_radius = BODIES[body]
        self.home = home

    def at(self, ts: float):
        """Satellite, body, centreline point and its distance from home at ts."""
        jd = jd_from_unix(ts)
        r = self.sat.position_at_jd(jd)
        if r is None:
            return None
        b = self.body_fn(jd)
        g = centreline_point(r, b)
        if g is None:
            return None
        lat, lon = geodetic(g, jd)
        dist = ground_distance(self.home.lat, self.home.lon, lat, lon)
        return jd, r, b, g, lat, lon, dist


def _body_elevation(frame, body) -> float:
    el, _, _ = look_angles(frame, body)
    return el


def _separation(frame, sat, body) -> float:
    """Angle (rad) between satellite and body centre seen from frame."""
    pos = frame[0]
    a = (sat[0] - pos[0], sat[1] - pos[1], sat[2] - pos[2])
    b = (body[0] - pos[0], body[1] - pos[1], body[2] - pos[2])
    cos = (a[0] * b[0] + a[1] * b[1] + a[2] * b[2]) / (_norm(a) * _norm(b))
    return math.acos(max(-1.0, min(1.0, cos)))


def _describe(sc: _Scanner, ts: float, norad: int) -> Transit | None:
    s = sc.at(ts)
    if s is None:
        return None
    jd, r, b, g, lat, lon, dist = s
    obs = Observer(lat, lon, 0.0)
    frame = obs.frame(jd)
    sat_el, sat_az, rng = look_angles(frame, r)
    body_el = _body_elevation(frame, b)
    body_dist = _norm((b[0] - frame[0][0], b[1] - frame[0][1], b[2] - frame[0][2]))
    alpha = math.asin(min(1.0, sc.body_radius / body_dist))
    # angular speed of the satellite against the body, seen from the centreline
    jd2 = jd + 0.5 / 86400.0
    r2 = sc.sat.position_at_jd(jd2)
    b2 = sc.body_fn(jd2)
    frame2 = obs.frame(jd2)
    duration = 0.0
    if r2 is not None:
        p0 = frame[0]
        p1 = frame2[0]
        u0 = _unit((r[0] - p0[0], r[1] - p0[1], r[2] - p0[2]))
        u1 = _unit((r2[0] - p1[0], r2[1] - p1[1], r2[2] - p1[2]))
        v0 = _unit((b[0] - p0[0], b[1] - p0[1], b[2] - p0[2]))
        v1 = _unit((b2[0] - p1[0], b2[1] - p1[1], b2[2] - p1[2]))
        rel = _norm(_sub(_sub(u1, v1), _sub(u0, v0)))
        omega = rel / 0.5
        if omega > 0:
            duration = 2 * alpha / omega
    half_width = _half_width(sc, ts, lat, lon, alpha, rng)
    track = _track(sc, ts)
    illum = moon_illumination(jd) if sc.body == "moon" else None
    brg = bearing(sc.home.lat, sc.home.lon, lat, lon)
    return Transit(
        norad=norad,
        body=sc.body,
        time=ts,
        latitude=round(lat, 5),
        longitude=round(lon, 5),
        distance_km=round(dist, 2),
        direction=compass(brg),
        bearing=round(brg, 1),
        half_width_km=round(half_width, 2),
        duration_s=round(duration, 2),
        satellite_elevation=round(sat_el, 1),
        satellite_azimuth=round(sat_az, 1),
        body_elevation=round(body_el, 1),
        range_km=round(rng, 1),
        body_illumination=round(illum, 3) if illum is not None else None,
        track=track,
    )


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _unit(a):
    n = _norm(a)
    return (a[0] / n, a[1] / n, a[2] / n)


def _min_separation(sc: _Scanner, lat: float, lon: float, t0: float) -> float:
    """Smallest separation (rad) of satellite and body seen from lat/lon around t0."""
    obs = Observer(lat, lon, 0.0)
    best = math.pi
    lo, hi = t0 - 4.0, t0 + 4.0
    # golden section search on a smooth, single-minimum function
    gr = (math.sqrt(5) - 1) / 2

    def sep(ts: float) -> float:
        jd = jd_from_unix(ts)
        r = sc.sat.position_at_jd(jd)
        if r is None:
            return math.pi
        return _separation(obs.frame(jd), r, sc.body_fn(jd))

    c = hi - gr * (hi - lo)
    d = lo + gr * (hi - lo)
    fc = sep(c)
    fd = sep(d)
    for _ in range(30):
        if fc < fd:
            hi, d, fd = d, c, fc
            c = hi - gr * (hi - lo)
            fc = sep(c)
        else:
            lo, c, fc = c, d, fd
            d = lo + gr * (hi - lo)
            fd = sep(d)
        best = min(best, fc, fd)
    return best


def _half_width(sc: _Scanner, ts: float, lat: float, lon: float, alpha: float, rng: float) -> float:
    """Half width (km) of the strip in which the satellite touches the body disc."""
    s0 = sc.at(ts - 1.0)
    s1 = sc.at(ts + 1.0)
    if s0 is None or s1 is None:
        return rng * alpha
    # direction across the track on the ground (local east/north plane)
    de = (s1[5] - s0[5]) * math.cos(lat * DEG)
    dn = s1[4] - s0[4]
    n = math.hypot(de, dn) or 1.0
    pe, pn = -dn / n, de / n
    km_per_deg = 111.32
    lo, hi = 0.0, max(1.0, rng * alpha * 4)
    for _ in range(18):
        mid = (lo + hi) / 2
        dlat = pn * mid / km_per_deg
        dlon = pe * mid / (km_per_deg * max(0.01, math.cos(lat * DEG)))
        if _min_separation(sc, lat + dlat, lon + dlon, ts) <= alpha:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _track(sc: _Scanner, ts: float, span_km: float = 400.0, max_points: int = 41) -> list[list[float]]:
    """Centreline points around ts while they stay within span_km of the closest point."""
    centre = sc.at(ts)
    if centre is None:
        return []
    clat, clon = centre[4], centre[5]
    pts: list[tuple[float, float, float]] = []
    for direction in (-1, 1):
        step = 0.25
        k = 1
        while k < 400:
            s = sc.at(ts + direction * step * k)
            if s is None or ground_distance(clat, clon, s[4], s[5]) > span_km:
                break
            pts.append((direction * step * k, s[4], s[5]))
            k += 1 if k < 8 else 2
    pts.append((0.0, clat, clon))
    pts.sort()
    # keep the list small for the state attributes: at most max_points, always with the centre
    if len(pts) > max_points:
        centre_idx = next(i for i, p in enumerate(pts) if p[0] == 0.0)
        step = (len(pts) - 1) / (max_points - 1)
        keep = {round(i * step) for i in range(max_points)} | {centre_idx}
        pts = [p for i, p in enumerate(pts) if i in keep]
    return [[round(dt, 2), round(la, 5), round(lo, 5)] for dt, la, lo in pts]


def find_transits(
    norad: int,
    sat: SatRec,
    home: Observer,
    start_ts: float,
    days: float,
    radius_km: float,
    min_body_elevation: float = 5.0,
) -> list[Transit]:
    """Transits across Sun and Moon with a centreline within radius_km of home."""
    events: list[Transit] = []
    end_ts = start_ts + days * 86400.0
    coarse = 20.0
    for body in ("sun", "moon"):
        sc = _Scanner(sat, body, home)
        t = start_ts
        while t < end_ts:
            jd = jd_from_unix(t)
            r = sat.position_at_jd(jd)
            if r is None:
                t += coarse
                continue
            frame = home.frame(jd)
            el, _, _ = look_angles(frame, r)
            body_vec = sc.body_fn(jd)
            if el < 0.0 or _body_elevation(frame, body_vec) < min_body_elevation - 2.0:
                t += coarse
                continue
            # satellite above home and body up: fine scan of this window
            t_end = t
            while t_end < end_ts:
                jd_e = jd_from_unix(t_end)
                r_e = sat.position_at_jd(jd_e)
                if r_e is None or look_angles(home.frame(jd_e), r_e)[0] < 0.0:
                    break
                t_end += coarse
            events.extend(_scan_window(sc, norad, t - coarse, t_end, radius_km, min_body_elevation))
            t = t_end + coarse
    events.sort(key=lambda e: e.time)
    return events


def _scan_window(sc: _Scanner, norad: int, t0: float, t1: float, radius_km: float, min_body_el: float) -> list[Transit]:
    """Find centreline minima within radius_km of home between t0 and t1."""
    found: list[Transit] = []
    step = 1.0
    prev = None
    prev2 = None
    t = t0
    while t <= t1:
        s = sc.at(t)
        d = s[6] if s is not None else None
        if prev is not None and prev2 is not None and d is not None:
            if prev[1] <= prev2[1] and prev[1] <= d and prev[1] < radius_km * 1.5:
                tm = _refine_minimum(sc, prev[0] - step, prev[0] + step)
                sm = sc.at(tm)
                if sm is not None and sm[6] <= radius_km:
                    ev = _describe(sc, tm, norad)
                    if ev is not None and ev.body_elevation >= min_body_el:
                        found.append(ev)
        prev2 = prev
        prev = (t, d) if d is not None else None
        t += step
    return found


def _refine_minimum(sc: _Scanner, lo: float, hi: float) -> float:
    gr = (math.sqrt(5) - 1) / 2

    def f(ts: float) -> float:
        s = sc.at(ts)
        return s[6] if s is not None else 1e9

    c = hi - gr * (hi - lo)
    d = lo + gr * (hi - lo)
    fc = f(c)
    fd = f(d)
    for _ in range(40):
        if fc < fd:
            hi, d, fd = d, c, fc
            c = hi - gr * (hi - lo)
            fc = f(c)
        else:
            lo, c, fc = c, d, fd
            d = lo + gr * (hi - lo)
            fd = f(d)
    return (lo + hi) / 2
