"""Switches for Smart Energy Manager."""
from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MODE_AUTO, MODE_FORCE_CHARGE_EV, MODE_FORCE_CHARGE_BATTERY
from .coordinator import SmartEnergyCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: SmartEnergyCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        ForceEVChargeSwitch(coordinator, entry),
        ForceChargeBatterySwitch(coordinator, entry),
        FloorZonesSwitch(coordinator, entry),
    ])


class _BaseSEMSwitch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True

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


class ForceEVChargeSwitch(_BaseSEMSwitch):
    """Force EV charging from grid regardless of solar."""
    _attr_unique_id = "sem_force_ev_charge"
    _attr_translation_key = "force_ev_charge"
    _attr_icon = "mdi:car-electric"

    @property
    def is_on(self) -> bool:
        return self.coordinator.operating_mode == MODE_FORCE_CHARGE_EV

    async def async_turn_on(self, **kwargs) -> None:
        self.coordinator.operating_mode = MODE_FORCE_CHARGE_EV
        await self.coordinator.async_request_refresh()
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        self.coordinator.operating_mode = MODE_AUTO
        await self.coordinator.async_request_refresh()
        self.async_write_ha_state()


class ForceChargeBatterySwitch(_BaseSEMSwitch):
    """Force charge battery from grid."""
    _attr_unique_id = "sem_force_battery_charge"
    _attr_translation_key = "force_charge_battery"
    _attr_icon = "mdi:battery-charging"

    @property
    def is_on(self) -> bool:
        return self.coordinator.operating_mode == MODE_FORCE_CHARGE_BATTERY

    async def async_turn_on(self, **kwargs) -> None:
        self.coordinator.operating_mode = MODE_FORCE_CHARGE_BATTERY
        await self.coordinator.async_request_refresh()
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        self.coordinator.operating_mode = MODE_AUTO
        await self.coordinator.async_request_refresh()
        self.async_write_ha_state()


class FloorZonesSwitch(_BaseSEMSwitch):
    """Golvvärmezonerna: sänkningarna gäller bara när den här är på."""
    _attr_unique_id = "sem_floor_zones"
    _attr_translation_key = "floor_zones"
    _attr_icon = "mdi:heating-coil"

    @property
    def is_on(self) -> bool:
        return self.coordinator.floor_zones.enabled

    @property
    def extra_state_attributes(self) -> dict:
        fz = self.coordinator.floor_zones
        return {
            "rooms": {e: {"normal": r.normal, "written": r.written} for e, r in fz.rooms.items()},
            "setbacks": dict(fz.setbacks),
            "floors": dict(fz.floors),
        }

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_floor_zones(enabled=True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_floor_zones(enabled=False)
        self.async_write_ha_state()
