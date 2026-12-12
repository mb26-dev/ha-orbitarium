"""Camera overlay calibration and automatic satellite captures.

The card calibrates a camera against the stars and stores the result here.
For every calibrated camera with captures switched on, the visible passes of
the tracked satellites are checked against the camera field of view. When a
satellite crosses the picture, snapshots are saved to the media folder and
combined into one image that shows the satellite trail.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import math
from pathlib import Path
import re
import shutil
import time
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store

from .const import (
    CAPTURE_DIR,
    CAPTURE_INTERVAL_SECONDS,
    CAPTURE_KEEP_DAYS,
    CAPTURE_LOOKAHEAD_HOURS,
    CAPTURE_MARGIN_SECONDS,
    CAPTURE_MAX_IMAGES,
    EVENT_CAPTURE,
    SIGNAL_CAPTURE_UPDATED,
    STORAGE_KEY_CAMERAS,
    STORAGE_VERSION,
)
from .orbit import DEG, Observer, jd_from_unix

_LOGGER = logging.getLogger(__name__)

ENTITY_RE = re.compile(r"^camera\.[a-z0-9_]+$")
# allowed ranges of the calibration values
LIMITS = {
    "azimuth": (0.0, 360.0),
    "elevation": (-30.0, 90.0),
    "roll": (-180.0, 180.0),
    "fov": (5.0, 220.0),
    "k1": (-0.6, 0.6),
    "aspect": (0.3, 4.0),
}
DEFAULTS = {"azimuth": 180.0, "elevation": 30.0, "roll": 0.0, "fov": 90.0, "k1": 0.0, "aspect": 16 / 9}
LENSES = ("rectilinear", "fisheye")
# widest field of view per lens type
FOV_MAX = {"rectilinear": 175.0, "fisheye": 220.0}
# beyond this angle from the optical axis a fisheye picture has nothing
FISHEYE_MAX_ANGLE = 112.0


def valid_camera_entity(entity_id: Any) -> bool:
    return isinstance(entity_id, str) and bool(ENTITY_RE.match(entity_id))


def clean_calibration(raw: dict[str, Any]) -> dict[str, Any]:
    """Numbers in their allowed ranges; raises ValueError on bad input."""
    out: dict[str, Any] = {}
    for key, (lo, hi) in LIMITS.items():
        value = raw.get(key, DEFAULTS[key])
        value = float(value)
        if not math.isfinite(value):
            raise ValueError(f"{key} is not a number")
        if key == "azimuth":
            value %= 360.0
        if value < lo or value > hi:
            raise ValueError(f"{key} must be between {lo} and {hi}")
        out[key] = round(value, 4)
    lens = raw.get("lens", "rectilinear")
    if lens not in LENSES:
        raise ValueError("lens must be rectilinear or fisheye")
    if out["fov"] > FOV_MAX[lens]:
        raise ValueError(f"fov must not exceed {FOV_MAX[lens]} for this lens")
    out["lens"] = lens
    out["capture"] = bool(raw.get("capture", True))
    out["visible_only"] = bool(raw.get("visible_only", True))
    stars = raw.get("matched_stars")
    out["matched_stars"] = int(stars) if isinstance(stars, (int, float)) and math.isfinite(stars) else None
    rms = raw.get("rms_px")
    out["rms_px"] = round(float(rms), 2) if isinstance(rms, (int, float)) and math.isfinite(rms) else None
    out["updated"] = datetime.now(timezone.utc).isoformat()
    return out


def project(cal: dict[str, Any], e: float, n: float, u: float) -> tuple[float, float] | None:
    """Project an ENU direction into the picture.

    Returns normalised picture coordinates (0..1, origin top left) or None when
    the direction is outside the lens. The same model is used by the card:
    camera looking at azimuth/elevation, turned by roll, horizontal field of
    view fov and one radial distortion term k1. The lens is rectilinear
    (pinhole projection) or fisheye (equidistant projection).
    """
    az = cal["azimuth"] * DEG
    el = cal["elevation"] * DEG
    roll = cal["roll"] * DEG
    f = (math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el))
    r = (math.cos(az), -math.sin(az), 0.0)
    up = (r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2], r[0] * f[1] - r[1] * f[0])
    cr, sr = math.cos(roll), math.sin(roll)
    r2 = (r[0] * cr + up[0] * sr, r[1] * cr + up[1] * sr, r[2] * cr + up[2] * sr)
    u2 = (-r[0] * sr + up[0] * cr, -r[1] * sr + up[1] * cr, -r[2] * sr + up[2] * cr)
    x = e * r2[0] + n * r2[1] + u * r2[2]
    y = e * u2[0] + n * u2[1] + u * u2[2]
    z = e * f[0] + n * f[1] + u * f[2]
    if cal.get("lens") == "fisheye":
        s = math.hypot(x, y)
        theta = math.atan2(s, z)
        if theta > FISHEYE_MAX_ANGLE * DEG:
            return None
        t = theta / (cal["fov"] * DEG / 2.0)
        tt = t * t
        # same fold-back limit as the rectilinear barrel distortion
        if cal["k1"] < 0 and tt * 3.0 * -cal["k1"] >= 1.0:
            return None
        rho = t * (1.0 + cal["k1"] * tt)
        cx = x / s if s > 1e-12 else 0.0
        cy = y / s if s > 1e-12 else 0.0
        return 0.5 + rho * cx / 2.0, 0.5 - rho * cy * cal["aspect"] / 2.0
    if z <= 1e-6:
        return None
    X = x / z
    Y = y / z
    rr = X * X + Y * Y
    # barrel distortion (k1 < 0) folds back beyond this radius: outside the picture
    if cal["k1"] < 0 and rr * 3.0 * -cal["k1"] >= 1.0:
        return None
    k = 1.0 + cal["k1"] * rr
    F = 1.0 / math.tan(cal["fov"] * DEG / 2.0)
    nx = 0.5 + X * k * F / 2.0
    ny = 0.5 - Y * k * F * cal["aspect"] / 2.0
    return nx, ny


@dataclass
class PlannedCapture:
    """A satellite crossing the picture of a camera."""

    camera: str
    norad: int
    satellite: str
    start: float
    end: float


def plan_captures(cameras: dict[str, dict[str, Any]], passes: dict[int, list], names: dict[int, str],
                  satrecs: dict[int, Any], obs: Observer, now: float) -> list[PlannedCapture]:
    """Time windows in which a tracked satellite is inside a camera picture."""
    plans: list[PlannedCapture] = []
    horizon = now + CAPTURE_LOOKAHEAD_HOURS * 3600.0
    for entity_id, cal in cameras.items():
        if not cal.get("capture"):
            continue
        for norad, plist in passes.items():
            rec = satrecs.get(norad)
            if rec is None:
                continue
            for p in plist:
                if p.end < now or p.start > horizon:
                    continue
                if cal.get("visible_only", True):
                    if not p.visible or p.visible_start is None:
                        continue
                    t0, t1 = p.visible_start, p.visible_end or p.end
                else:
                    t0, t1 = p.start, p.end
                inside_from = None
                t = t0
                while t <= t1 + 0.01:
                    jd = jd_from_unix(t)
                    r = rec.position_at_jd(jd)
                    inside = False
                    if r is not None:
                        pos, east, north, up = obs.frame(jd)
                        dx, dy, dz = r[0] - pos[0], r[1] - pos[1], r[2] - pos[2]
                        e = dx * east[0] + dy * east[1] + dz * east[2]
                        n = dx * north[0] + dy * north[1] + dz * north[2]
                        u = dx * up[0] + dy * up[1] + dz * up[2]
                        if u > 0:
                            pt = project(cal, e, n, u)
                            inside = pt is not None and -0.02 <= pt[0] <= 1.02 and -0.02 <= pt[1] <= 1.02
                    if inside and inside_from is None:
                        inside_from = t
                    if (not inside or t + 2.0 > t1) and inside_from is not None:
                        end = t if not inside else t1
                        if end > now and end - inside_from >= 2.0:
                            plans.append(PlannedCapture(entity_id, norad, names.get(norad, str(norad)),
                                                        max(now, inside_from - CAPTURE_MARGIN_SECONDS),
                                                        end + CAPTURE_MARGIN_SECONDS))
                        inside_from = None
                    t += 2.0
    plans.sort(key=lambda c: c.start)
    return plans


def _media_root(hass: HomeAssistant) -> Path:
    dirs = getattr(hass.config, "media_dirs", None) or {}
    base = dirs.get("local") or (next(iter(dirs.values())) if dirs else None) or hass.config.path("media")
    return Path(base) / CAPTURE_DIR


def _safe_part(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")[:40] or "capture"


def _write_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def _composite(folder: Path) -> str | None:
    """Combine all frames with 'lighten' so the satellite trail shows in one image."""
    try:
        from PIL import Image, ImageChops  # noqa: PLC0415
    except ImportError:
        return None
    frames = sorted(folder.glob("frame_*.jpg"))
    if len(frames) < 2:
        return None
    result = None
    for path in frames:
        try:
            with Image.open(path) as img:
                img = img.convert("RGB")
                if result is None:
                    result = img.copy()
                elif img.size == result.size:
                    result = ImageChops.lighter(result, img)
        except OSError:
            continue
    if result is None:
        return None
    out = folder / "composite.jpg"
    result.save(out, quality=92)
    return out.name


def _cleanup(root: Path, keep_days: int) -> int:
    """Remove capture folders older than keep_days (only inside our own folder)."""
    if not root.is_dir():
        return 0
    limit = time.time() - keep_days * 86400
    removed = 0
    for child in root.iterdir():
        if child.is_dir() and child.stat().st_mtime < limit:
            shutil.rmtree(child, ignore_errors=True)
            removed += 1
    return removed


class CaptureManager:
    """Keeps camera calibrations and runs the automatic captures."""

    def __init__(self, hass: HomeAssistant, coordinator) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self._store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY_CAMERAS)
        self.cameras: dict[str, dict[str, Any]] = {}
        self.plans: list[PlannedCapture] = []
        self.last_capture: dict[str, Any] | None = None
        self._unsub_timer: CALLBACK_TYPE | None = None
        self._unsub_listener: CALLBACK_TYPE | None = None
        self._planned_for: float = -1.0
        self._running: set[tuple[str, int, float]] = set()
        self._tasks: set[asyncio.Task] = set()

    async def async_setup(self) -> None:
        stored = await self._store.async_load() or {}
        cams = stored.get("cameras", {}) if isinstance(stored, dict) else {}
        for entity_id, cal in cams.items():
            if not valid_camera_entity(entity_id):
                continue
            try:
                self.cameras[entity_id] = clean_calibration(cal) | {"updated": cal.get("updated")}
            except (TypeError, ValueError):
                continue
        self.last_capture = stored.get("last_capture") if isinstance(stored, dict) else None
        self._unsub_listener = self.coordinator.async_add_listener(self._on_update)
        self.hass.async_create_task(self.async_cleanup())
        await self.async_replan()

    async def async_unload(self) -> None:
        if self._unsub_listener:
            self._unsub_listener()
        if self._unsub_timer:
            self._unsub_timer()
        for task in list(self._tasks):
            task.cancel()

    async def _async_save(self) -> None:
        await self._store.async_save({"cameras": self.cameras, "last_capture": self.last_capture})

    async def async_set_camera(self, entity_id: str, raw: dict[str, Any]) -> dict[str, Any]:
        cal = clean_calibration(raw)
        self.cameras[entity_id] = cal
        await self._async_save()
        await self.async_replan()
        return cal

    async def async_remove_camera(self, entity_id: str) -> None:
        self.cameras.pop(entity_id, None)
        await self._async_save()
        await self.async_replan()

    @callback
    def _on_update(self) -> None:
        state = self.coordinator.data
        if state is not None and state.passes_computed_at != self._planned_for:
            self.hass.async_create_task(self.async_replan())

    async def async_replan(self) -> None:
        state = self.coordinator.data
        if state is None:
            return
        self._planned_for = state.passes_computed_at
        data = self.coordinator.sky_data
        names = {n: (data.name_of(n) or str(n)) for n in data.tracked}
        cams = {k: v for k, v in self.cameras.items() if v.get("capture")}
        if cams:
            self.plans = await self.hass.async_add_executor_job(
                plan_captures, cams, state.passes, names, dict(data.satrecs), self.coordinator.observer, time.time()
            )
        else:
            self.plans = []
        self._schedule_next()
        async_dispatcher_send(self.hass, SIGNAL_CAPTURE_UPDATED)

    @callback
    def _schedule_next(self) -> None:
        if self._unsub_timer:
            self._unsub_timer()
            self._unsub_timer = None
        now = time.time()
        for plan in self.plans:
            key = (plan.camera, plan.norad, plan.start)
            if plan.end <= now or key in self._running:
                continue
            when = datetime.fromtimestamp(max(plan.start, now + 0.5), tz=timezone.utc)
            self._unsub_timer = async_track_point_in_utc_time(self.hass, self._fire, when)
            return

    @callback
    def _fire(self, _now: datetime) -> None:
        self._unsub_timer = None
        now = time.time()
        for plan in self.plans:
            key = (plan.camera, plan.norad, plan.start)
            if plan.start <= now + 1 and plan.end > now and key not in self._running:
                self._running.add(key)
                task = self.hass.async_create_task(self._async_capture(plan, key))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
        self._schedule_next()

    async def _async_capture(self, plan: PlannedCapture, key) -> None:
        from homeassistant.components.camera import async_get_image  # noqa: PLC0415
        from homeassistant.exceptions import HomeAssistantError  # noqa: PLC0415

        stamp = datetime.fromtimestamp(plan.start, tz=timezone.utc).astimezone()
        name = f"{stamp:%Y-%m-%d_%H%M}_{_safe_part(plan.satellite)}_{_safe_part(plan.camera.split('.', 1)[1])}"
        root = _media_root(self.hass)
        folder = root / name
        count = 0
        failures = 0
        try:
            while time.time() < plan.end and count < CAPTURE_MAX_IMAGES:
                started = time.time()
                try:
                    image = await async_get_image(self.hass, plan.camera, timeout=10)
                except (HomeAssistantError, TimeoutError, OSError) as err:
                    failures += 1
                    if failures >= 5:
                        _LOGGER.warning("Capture of %s with %s stopped: %s", plan.satellite, plan.camera, err)
                        break
                else:
                    count += 1
                    await self.hass.async_add_executor_job(
                        _write_file, folder / f"frame_{count:03d}.jpg", image.content
                    )
                await asyncio.sleep(max(0.2, CAPTURE_INTERVAL_SECONDS - (time.time() - started)))
            composite = None
            if count >= 2:
                composite = await self.hass.async_add_executor_job(_composite, folder)
        finally:
            self._running.discard(key)
        if count == 0:
            return
        media_path = f"{CAPTURE_DIR}/{name}"
        self.last_capture = {
            "time": datetime.fromtimestamp(plan.start, tz=timezone.utc).isoformat(),
            "camera": plan.camera,
            "norad_id": plan.norad,
            "satellite": plan.satellite,
            "folder": str(folder),
            "images": count,
            "composite": f"media-source://media_source/local/{media_path}/{composite}" if composite else None,
            "media_path": media_path,
        }
        await self._async_save()
        self.hass.bus.async_fire(EVENT_CAPTURE, dict(self.last_capture))
        async_dispatcher_send(self.hass, SIGNAL_CAPTURE_UPDATED)

    async def async_cleanup(self) -> None:
        removed = await self.hass.async_add_executor_job(_cleanup, _media_root(self.hass), CAPTURE_KEEP_DAYS)
        if removed:
            _LOGGER.debug("Removed %s old capture folders", removed)

    def next_plan(self) -> PlannedCapture | None:
        now = time.time()
        for plan in self.plans:
            if plan.end > now:
                return plan
        return None
