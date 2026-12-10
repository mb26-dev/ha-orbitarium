"""Sensors for Orbitarium."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, SIGNAL_CAPTURE_UPDATED, SIGNAL_CATALOG_UPDATED
from .coordinator import OrbitariumCoordinator
from .entity import OrbitariumEntity, satellite_name
from .orbit import Pass, compass
from .transit import Transit


def _dt(ts: float | None) -> datetime | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def _iso(ts: float | None) -> str | None:
    dt = _dt(ts)
    return dt.isoformat() if dt else None


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator: OrbitariumCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[SensorEntity] = [
        CatalogSensor(coordinator, entry),
        OverheadSensor(coordinator, entry),
        VisibleNowSensor(coordinator, entry),
    ]
    for norad in coordinator.sky_data.tracked:
        entities.append(PassSensor(coordinator, entry, norad))
        entities.append(TransitSensor(coordinator, entry, norad))
    entities.append(CaptureSensor(coordinator, entry))
    async_add_entities(entities)


class CatalogSensor(OrbitariumEntity, SensorEntity):
    """Number of satellites in the local catalogue."""

    _attr_translation_key = "catalog"
    _attr_icon = "mdi:satellite-variant"
    _attr_native_unit_of_measurement = "satellites"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: OrbitariumCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "catalog")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_CATALOG_UPDATED, self._on_catalog))

    @callback
    def _on_catalog(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> int:
        return len(self.coordinator.sky_data.rows)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.sky_data
        return {
            "groups": data.group_counts(),
            "data_updated": _iso(data.catalog_updated or None),
            "last_attempt": _iso(data.last_attempt or None),
            "last_error": data.last_error,
            "next_download_attempt": _iso(data.retry_after) if data.in_backoff() else None,
            "stars_loaded": len(data.sky["stars"]) if data.sky else 0,
            "earth_imagery": data.earth_status(),
            "source": "CelesTrak",
        }


class OverheadSensor(OrbitariumEntity, SensorEntity):
    """Satellites currently above the horizon."""

    _attr_translation_key = "above_horizon"
    _attr_icon = "mdi:satellite-uplink"
    _attr_native_unit_of_measurement = "satellites"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: OrbitariumCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "above_horizon")

    @property
    def native_value(self) -> int:
        return self.coordinator.data.above_horizon

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        state = self.coordinator.data
        return {
            "sun_elevation": round(state.sun_elevation, 1),
            "computed_at": _iso(state.overhead_computed_at or None),
        }


class VisibleNowSensor(OrbitariumEntity, SensorEntity):
    """Sunlit satellites above 10 degrees while the sky is dark."""

    _attr_translation_key = "visible_now"
    _attr_icon = "mdi:star-shooting"
    _attr_native_unit_of_measurement = "satellites"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: OrbitariumCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "visible_now")

    @property
    def native_value(self) -> int:
        return self.coordinator.data.visible_now

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        state = self.coordinator.data
        return {
            "dark_sky": state.sun_elevation <= -6.0,
            "satellites": state.visible,
        }


class PassSensor(OrbitariumEntity, SensorEntity):
    """Start of the next naked-eye visible pass of a tracked satellite."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:space-station"
    _attr_translation_key = "next_visible_pass"

    def __init__(self, coordinator: OrbitariumCoordinator, entry: ConfigEntry, norad: int) -> None:
        super().__init__(coordinator, entry, f"pass_{norad}")
        self._norad = norad
        self._attr_translation_placeholders = {"satellite": satellite_name(coordinator, norad)}

    def _next_visible(self) -> Pass | None:
        for p in self.coordinator.data.passes.get(self._norad, []):
            if p.visible and (p.visible_end or p.end) > self.coordinator.data.computed_at:
                return p
        return None

    def _next_any(self) -> Pass | None:
        passes = self.coordinator.data.passes.get(self._norad, [])
        for p in passes:
            if p.end > self.coordinator.data.computed_at:
                return p
        return None

    @property
    def native_value(self) -> datetime | None:
        p = self._next_visible()
        return _dt(p.visible_start) if p else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        p = self._next_visible()
        attrs: dict[str, Any] = {
            "norad_id": self._norad,
            "satellite": self.coordinator.sky_data.name_of(self._norad),
        }
        if p is not None:
            attrs.update({
                "visible_start": _iso(p.visible_start),
                "visible_end": _iso(p.visible_end),
                "duration_seconds": round((p.visible_end or p.end) - (p.visible_start or p.start)),
                "max_elevation": round(p.max_elevation, 1),
                "max_time": _iso(p.max_time),
                "start_direction": compass(p.start_azimuth),
                "max_direction": compass(p.max_azimuth),
                "end_direction": compass(p.end_azimuth),
                "pass_start": _iso(p.start),
                "pass_end": _iso(p.end),
            })
        nxt = self._next_any()
        if nxt is not None:
            attrs["next_pass_any"] = _iso(nxt.start)
            attrs["next_pass_any_max_elevation"] = round(nxt.max_elevation, 1)
        attrs["upcoming_visible"] = [
            {
                "start": _iso(x.visible_start),
                "max_elevation": round(x.max_elevation, 1),
                "from": compass(x.start_azimuth),
                "to": compass(x.end_azimuth),
            }
            for x in self.coordinator.data.passes.get(self._norad, [])
            if x.visible
        ][:5]
        return attrs


class TransitSensor(OrbitariumEntity, SensorEntity):
    """Next transit of a tracked satellite across the Sun or the Moon near home."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:moon-waning-crescent"
    _attr_translation_key = "next_transit"

    def __init__(self, coordinator: OrbitariumCoordinator, entry: ConfigEntry, norad: int) -> None:
        super().__init__(coordinator, entry, f"transit_{norad}")
        self._norad = norad
        self._attr_translation_placeholders = {"satellite": satellite_name(coordinator, norad)}

    def _upcoming(self) -> list[Transit]:
        now = self.coordinator.data.computed_at
        return [t for t in self.coordinator.data.transits.get(self._norad, []) if t.time > now - 30]

    @property
    def native_value(self) -> datetime | None:
        events = self._upcoming()
        return _dt(events[0].time) if events else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        events = self._upcoming()
        attrs: dict[str, Any] = {
            "norad_id": self._norad,
            "satellite": self.coordinator.sky_data.name_of(self._norad),
            "transit_radius_km": round(self.coordinator.transit_radius),
            "computed_at": _iso(self.coordinator.data.transits_computed_at or None),
        }
        if events:
            t = events[0]
            attrs.update({
                "body": t.body,
                "transit_time": _iso(t.time),
                "distance_km": t.distance_km,
                "direction": t.direction,
                "bearing": t.bearing,
                "latitude": t.latitude,
                "longitude": t.longitude,
                "path_width_km": round(2 * t.half_width_km, 2),
                "in_path": t.in_path,
                "duration_seconds": t.duration_s,
                "satellite_elevation": t.satellite_elevation,
                "satellite_azimuth": t.satellite_azimuth,
                "body_elevation": t.body_elevation,
                "range_km": t.range_km,
                "moon_illumination": t.body_illumination,
                "track": t.track,
            })
        attrs["upcoming"] = [
            {
                "time": _iso(t.time),
                "body": t.body,
                "distance_km": t.distance_km,
                "direction": t.direction,
                "in_path": t.in_path,
            }
            for t in events[:6]
        ]
        return attrs


class CaptureSensor(OrbitariumEntity, SensorEntity):
    """Last automatic capture of a satellite crossing a calibrated camera."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:camera-iris"
    _attr_translation_key = "last_capture"

    def __init__(self, coordinator: OrbitariumCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "last_capture")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_CAPTURE_UPDATED, self._on_capture))

    @callback
    def _on_capture(self) -> None:
        self.async_write_ha_state()

    def _captures(self):
        return self.hass.data.get(DOMAIN, {}).get("captures") if self.hass else None

    @property
    def native_value(self) -> datetime | None:
        cap = self._captures()
        if cap is None or not cap.last_capture:
            return None
        try:
            return datetime.fromisoformat(cap.last_capture["time"])
        except (KeyError, TypeError, ValueError):
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        cap = self._captures()
        if cap is None:
            return {}
        attrs: dict[str, Any] = dict(cap.last_capture or {})
        attrs["cameras"] = sorted(cap.cameras)
        nxt = cap.next_plan()
        attrs["next_capture"] = _iso(nxt.start) if nxt else None
        attrs["next_capture_satellite"] = nxt.satellite if nxt else None
        attrs["next_capture_camera"] = nxt.camera if nxt else None
        return attrs
