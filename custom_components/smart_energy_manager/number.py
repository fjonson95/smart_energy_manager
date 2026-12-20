"""Number entities for runtime-tunable parameters."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    DEFAULT_BATTERY_MIN_SOC, DEFAULT_BATTERY_MAX_SOC,
    CONF_BATTERY_MIN_SOC, CONF_BATTERY_MAX_SOC,
)
from .coordinator import SmartEnergyCoordinator
from .floor_zones import MAX_SETBACK_K


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: SmartEnergyCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        BatteryMinSocNumber(coordinator, entry),
        BatteryMaxSocNumber(coordinator, entry),
        *(FloorZoneSetbackNumber(coordinator, entry, zone)
          for zone, rooms in coordinator.floor_zones.rooms_by_zone.items() if rooms),
    ])


class _BaseSEMNumber(CoordinatorEntity, NumberEntity, RestoreEntity):
    _attr_has_entity_name = True
    _attr_mode = NumberMode.BOX
    _config_key: str = ""  # entry.options-nyckel att skriva tillbaka till; "" = ingen persistens

    def __init__(self, coordinator: SmartEnergyCoordinator, entry: ConfigEntry):
        super().__init__(coordinator)
        self._entry = entry
        self._config: dict = {**entry.data, **entry.options}
        self._value: float = self._attr_native_min_value

    async def async_added_to_hass(self) -> None:
        """Återställ senaste värdet bara när det inte finns i entry.options.

        Värdet läses redan ur options i __init__; att alltid återställa senaste
        state skrev över en nyss ändrad inställning med det gamla värdet efter
        reload (2026-10-25: options 8 %, kontrollern fick tillbaka 5 %)."""
        await super().async_added_to_hass()
        if self._config_key and self._config_key in self._config:
            return
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state not in ("unknown", "unavailable"):
            try:
                self._value = float(last_state.state)
                self._update_controller()
            except (ValueError, TypeError):
                pass

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self._entry.entry_id)},
            "name": "Smart Energy Manager",
            "manufacturer": "Custom",
            "model": "Smart Energy Manager",
        }

    @property
    def native_value(self) -> float:
        return self._value

    async def async_set_native_value(self, value: float) -> None:
        self._value = value
        self._update_controller()
        self._persist_to_options()
        self.async_write_ha_state()

    def _update_controller(self) -> None:
        pass

    def _config_value(self):
        """Värdet som ska sparas i entry.options – override vid enhetskonvertering."""
        return self._value

    def _persist_to_options(self) -> None:
        """Skriv tillbaka till entry.options så värdet överlever en omkonfiguration/omstart."""
        if not self._config_key:
            return
        new_options = {**self._entry.options, self._config_key: self._config_value()}
        self.hass.config_entries.async_update_entry(self._entry, options=new_options)


class BatteryMinSocNumber(_BaseSEMNumber):
    _attr_unique_id = "sem_battery_min_soc"
    _attr_translation_key = "battery_min_soc"
    _attr_native_unit_of_measurement = "%"
    _attr_native_min_value = 5.0
    _attr_native_max_value = 50.0
    _attr_native_step = 1.0
    _attr_icon = "mdi:battery-low"
    _config_key = CONF_BATTERY_MIN_SOC

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry)
        self._value = float(self._config.get(CONF_BATTERY_MIN_SOC, DEFAULT_BATTERY_MIN_SOC))

    def _update_controller(self):
        self.coordinator._controller.battery_min_soc = self._value


class BatteryMaxSocNumber(_BaseSEMNumber):
    _attr_unique_id = "sem_battery_max_soc"
    _attr_translation_key = "battery_max_soc"
    _attr_native_unit_of_measurement = "%"
    _attr_native_min_value = 50.0
    _attr_native_max_value = 100.0
    _attr_native_step = 1.0
    _attr_icon = "mdi:battery-high"
    _config_key = CONF_BATTERY_MAX_SOC

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry)
        self._value = float(self._config.get(CONF_BATTERY_MAX_SOC, DEFAULT_BATTERY_MAX_SOC))

    def _update_controller(self):
        self.coordinator._controller.battery_max_soc = self._value


class FloorZoneSetbackNumber(CoordinatorEntity, NumberEntity):
    """Sänkning per golvvärmezon. Värdet sparas i zonernas Store, inte i options –
    en ändring i options laddar om integrationen och återställer rummen i onödan."""
    _attr_has_entity_name = True
    _attr_mode = NumberMode.SLIDER
    _attr_native_unit_of_measurement = "K"
    _attr_native_min_value = 0.0
    _attr_native_max_value = MAX_SETBACK_K
    _attr_native_step = 0.5
    _attr_icon = "mdi:thermometer-minus"

    def __init__(self, coordinator: SmartEnergyCoordinator, entry: ConfigEntry, zone: str):
        super().__init__(coordinator)
        self._entry = entry
        self._zone = zone
        self._attr_unique_id = f"sem_floor_zone_{zone}_setback"
        self._attr_translation_key = f"floor_zone_{zone}_setback"

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self._entry.entry_id)},
            "name": "Smart Energy Manager",
            "manufacturer": "Custom",
            "model": "Smart Energy Manager",
        }

    @property
    def native_value(self) -> float:
        return self.coordinator.floor_zones.setbacks[self._zone]

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_floor_zones(zone=self._zone, setback=float(value))
        self.async_write_ha_state()
