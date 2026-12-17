"""Binära sensorer för Smart Energy Manager."""
from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AUX_HEATING_ENERGY_ENTITY, CONF_COMPRESSOR_HEATING_ENERGY_ENTITY,
    CONF_HEAT_PUMP_ACTIVITY_ENTITY, DOMAIN,
)
from .coordinator import SmartEnergyCoordinator
from .heat_pump_alarm import ENERGY_WINDOW, REPEAT_WINDOW


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: SmartEnergyCoordinator = hass.data[DOMAIN][entry.entry_id]
    c = coordinator._config
    if c.get(CONF_HEAT_PUMP_ACTIVITY_ENTITY) or (
        c.get(CONF_COMPRESSOR_HEATING_ENERGY_ENTITY) and c.get(CONF_AUX_HEATING_ENERGY_ENTITY)
    ):
        async_add_entities([HeatPumpAlarmBinarySensor(coordinator, entry)])


class HeatPumpAlarmBinarySensor(CoordinatorEntity, BinarySensorEntity):
    """På när kompressorn står i larm eller patronen värmer ensam
    (heat_pump_alarm.py)."""
    _attr_has_entity_name = True
    _attr_unique_id = "sem_heat_pump_alarm"
    _attr_translation_key = "heat_pump_alarm"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_icon = "mdi:heat-pump-outline"

    def __init__(self, coordinator: SmartEnergyCoordinator, entry: ConfigEntry):
        super().__init__(coordinator)
        self._entry = entry

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self._entry.entry_id)},
            "name": "Smart Energy Manager",
            "manufacturer": "Custom",
            "model": "Smart Energy Manager",
        }

    @property
    def is_on(self):
        m = (self.coordinator.data or {}).get("heat_pump_alarm")
        return m.active if m else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        m = (self.coordinator.data or {}).get("heat_pump_alarm")
        if not m:
            return {}
        now = dt_util.now()
        return {
            "source": m.source,
            "since": m.since.isoformat() if m.since else None,
            "code": m.code,
            "active_code": m.active_code.code if m.active_code else None,
            "active_code_since": m.active_code.since.isoformat() if m.active_code else None,
            "trips_2h": len([t for t in m.trips if now - t < REPEAT_WINDOW]),
            "trip_codes": list(m.trip_codes),
            "aux_heating_6h_kwh": m.aux_heating_kwh(now, ENERGY_WINDOW),
            "compressor_heating_6h_kwh": m.compressor_kwh(now, ENERGY_WINDOW),
        }
