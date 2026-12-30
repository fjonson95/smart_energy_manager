"""Data coordinator for Smart Energy Manager."""
from __future__ import annotations

import csv
import functools
import logging
import os
import re
import statistics
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    MAX_EV_CURRENT, MIN_EV_CURRENT,
    CONF_HOT_WATER_TEMP_ENTITY, CONF_LEGIONELLA_SWITCH,
    CONF_EXTRA_HOT_WATER_MAX_TEMP, CONF_EXTRA_HOT_WATER_MIN_TEMP, CONF_LEGIONELLA_TARGET_TEMP,
    CONF_AUXHEATER_STATUS_ENTITY, CONF_AUXHEATER_LEVEL_ENTITY, CONF_AUXHEATER_RATED_KW, DEFAULT_AUXHEATER_RATED_KW,
    CONF_HEAT_PUMP_ACTIVITY_ENTITY, CONF_HEAT_PUMP_ERROR_CODE_ENTITY,
    CONF_COMPRESSOR_HEATING_ENERGY_ENTITY, CONF_AUX_HEATING_ENERGY_ENTITY, CONF_HEAT_PUMP_ALARM_NOTIFY,
    CONF_FLOOR_ZONE_ROOMS, CONF_FLOOR_ZONE_FLOOR, CONF_FLOOR_ROOM_AREAS,
    CONF_EXTRA_HOT_WATER_MIN_RUNTIME_MINUTES,
    DEFAULT_EXTRA_HOT_WATER_MAX_TEMP, DEFAULT_EXTRA_HOT_WATER_MIN_TEMP, DEFAULT_LEGIONELLA_TARGET_TEMP,
    DEFAULT_EXTRA_HOT_WATER_MIN_RUNTIME_MINUTES,
    DOMAIN, UPDATE_INTERVAL,
    CONF_BATTERY_SOC, CONF_BATTERY_INVERTER_CHARGE, CONF_BATTERY_INVERTER_DISCHARGE,
    CONF_BATTERY_OPERATING_MODE_ENTITY,
    CONF_BATTERY_INVERTER_POWER, CONF_BATTERY_CAPACITY_KWH, CONF_BATTERY_MAX_POWER_KW,
    CONF_SOLAR_INVERTER_TOTAL,
    CONF_SOLAR_CURTAILMENT_ENTITY, CONF_SOLAR_INVERTER_RATED_KW, DEFAULT_SOLAR_INVERTER_RATED_KW,
    CONF_EV_CHARGERS, CONF_EV_CARS,
    CONF_HEAT_PUMP_POWER, CONF_HEAT_PUMP_EXTRA_HOT_WATER,
    CONF_HEAT_PUMP_PHASE, CONF_HEAT_PUMP_PATRON_PHASES, CONF_HEAT_PUMP_PATRON_POWER_KW,
    CONF_HEAT_PUMP_CURRENT_L1, CONF_HEAT_PUMP_CURRENT_L2, CONF_HEAT_PUMP_CURRENT_L3,
    CONF_BOILER_PVMAXCOMP_ENTITY, CONF_BOILER_PVMAXCOMP_MAX_KW, DEFAULT_BOILER_PVMAXCOMP_MAX_KW,
    CONF_GRID_POWER_L1, CONF_GRID_POWER_L2, CONF_GRID_POWER_L3,
    CONF_GRID_CURRENT_L1, CONF_GRID_CURRENT_L2, CONF_GRID_CURRENT_L3,
    CONF_NORDPOOL_ENTITY, CONF_NORDPOOL_TYPE, NORDPOOL_TYPE_HACS, NORDPOOL_TYPE_OFFICIAL,
    CONF_NORDPOOL_AREA, DEFAULT_NORDPOOL_AREA,
    CONF_SOLCAST_TODAY, CONF_SOLCAST_TODAY_DETAILED, CONF_SOLCAST_TOMORROW, CONF_ACTUAL_SOLAR_DAILY_ENTITY,
    CONF_GRID_FEES, CONF_ENERGY_TAX, CONF_VAT_RATE, CONF_SELL_EXTRA_REVENUE,
    CONF_MAX_CURRENT_PER_PHASE, CONF_GRID_VOLTAGE, CONF_MAX_EXPORT_W, DEFAULT_MAX_EXPORT_W,
    CONF_BATTERY_MIN_SOC, CONF_BATTERY_MAX_SOC, CONF_BATTERY_CARE_ENTITY,
    CONF_BATTERY_AC_DISCHARGE_ENERGY_ENTITY, CONF_BATTERY_AC_CHARGE_ENERGY_ENTITY,
    CONF_HOUSE_LOAD_ENTITY, CONF_GRID_POWER_UNIT, CONF_EV_POWER_UNIT,
    UNIT_W, UNIT_KW,
    DEFAULT_MAX_CURRENT, DEFAULT_GRID_VOLTAGE, DEFAULT_VAT_RATE,
    DEFAULT_GRID_FEES, DEFAULT_ENERGY_TAX, DEFAULT_SELL_EXTRA_REVENUE,
    DEFAULT_BATTERY_MIN_SOC, DEFAULT_BATTERY_MAX_SOC,
    DEFAULT_HEAT_PUMP_PHASE, DEFAULT_HEAT_PUMP_PATRON_PHASES, DEFAULT_HEAT_PUMP_PATRON_POWER_KW,
    CHARGER_CONNECTED_STATES, NO_CAR_SELECTED,
    CONF_YESTERDAY_CONSUMPTION_ENTITY,
    CONF_OUTDOOR_TEMP_ENTITY, CONF_DAMPED_OUTDOOR_TEMP_ENTITY, CONF_WEATHER_ENTITY,
    CONF_HEAT_BALANCE_TEMP, CONF_HEAT_FACTOR_KWH_DD, CONF_BASE_DHW_KWH,
    CONF_DISINFECTING_EXTRA_KWH,
    DEFAULT_HEAT_BALANCE_TEMP, DEFAULT_HEAT_FACTOR_KWH_DD, DEFAULT_BASE_DHW_KWH,
    DEFAULT_DISINFECTING_EXTRA_KWH,
    CONF_BATTERY_POWER_INVERTED,
    CONF_ETA_ROUNDTRIP, DEFAULT_ETA_ROUNDTRIP,
    MODE_AUTO, MODE_MANUAL,
    DEFAULT_CHEAP_CHARGE_MAX_SOLAR_KWH,
)
from .price_scheduler import PriceScheduler
from .energy_controller import (
    EnergyController, EnergyState, ControlDecision,
    ChargerConfig, CarConfig, ChargerState,
)
from .energy_planner import DayPlan
from .dp_planner import DPPlanner, calibrated_daily_levels, plan_if_fresh
from .battery_care import FullChargeScheduler
from .legionella import LegionellaManager
from .savings_tracker import DailySavingsTracker
from .solar_snow import SnowState, solar_factors, update_snow_state
from .floor_zones import (
    DEFAULT_ZONE_FLOOR_C, ZONES, FloorZoneManager, HeatShareTracker, SetbackValueTracker, parse_areas,
)
from .heat_pump_alarm import (
    ENERGY_WINDOW, REPEAT_WINDOW, SOURCE_ALARM, SOURCE_REPEAT, HeatPumpAlarmMonitor,
)

_LOGGER = logging.getLogger(__name__)

# P6-1: dödband på tjänsteanrop – skriv bara vid förändring, men aldrig glesare
# än HEARTBEAT_INTERVAL (självläkning om en skrivning tappas bort, P0-2).
_HEARTBEAT_INTERVAL = timedelta(minutes=5)
_POWER_DEADBAND_W = 50.0

# Kvällsmålets huslast-term (_compute_loads) projicerar en momentan avläsning över
# hela mörkerperioden (timmar) - ett par minuters kokplatta/dusch/ugn räknas
# annars som "detta är den nya normala nattförbrukningen" och skjuter
# kvällsmålets SOC över batteriets faktiska nivå, vilket stänger av
# egenförbrukningsurladdningen tills toppen klingar av. Ett glidande medel
# över EVENING_LOAD_AVG_WINDOW dämpar just den tillfälliga toppen utan att
# göra huslasten trögare någon annanstans (cover_load m.fl. använder
# fortfarande den snabba, ofiltrerade house_load_w).
_EVENING_LOAD_AVG_WINDOW = timedelta(minutes=15)
# Andra integrationer (Sonnen, SMHI) laddas ibland efter SEM vid HA-start;
# en entitet som saknas eller är unavailable så här tidigt är inte ett fel.
_STARTUP_GRACE = timedelta(minutes=5)


def _migrate_ev_cars_to_chargers(ev_cars: list[dict]) -> list[dict]:
    """
    Bakåtkompatibilitet: konvertera gamla ev_cars-strukturen till nya ev_chargers.
    Varje gammal bil blir en laddare med en bil i sin car-lista.
    """
    chargers = []
    for car in ev_cars:
        chargers.append({
            "name": car.get("name", "Laddare"),
            "connected_sensor": None,
            "charger_switch": car.get("charger_switch", ""),
            "charger_current": car.get("charger_current", ""),
            "charger_power": car.get("charger_power"),
            "phases": car.get("phases", 1),
            "phase": car.get("phase"),
            "cars": [{
                "name": car.get("name", "Bil"),
                "ev_soc": car.get("ev_soc"),
                "ev_soc_target": car.get("ev_soc_target", 80.0),
                "car_phases": car.get("phases", 1),  # migration: gammal bil-fas → car_phases
                "phase": car.get("phase"),
            }],
            # Vid migration: sätt bilen som automatiskt vald (bara 1 bil per laddare)
            "_auto_select_car": car.get("name", "Bil"),
        })
    return chargers


class SmartEnergyCoordinator(DataUpdateCoordinator):
    """Koordinator som läser tillstånd och utför styrningsbeslut."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry):
        super().__init__(
            hass, _LOGGER, name=DOMAIN,
            update_interval=timedelta(seconds=UPDATE_INTERVAL),
        )
        self.entry = entry
        self._config = {**entry.data, **entry.options}
        self.operating_mode: str = MODE_AUTO
        self._plan_stale = False
        self._last_decision: Optional[ControlDecision] = None
        self._state: Optional[EnergyState] = None
        self._controller = self._build_controller()
        self._legionella = LegionellaManager(hass, self._config)
        self._full_charge = FullChargeScheduler()
        self._battery_care_active = False
        self._plan_full_charge_by: Optional[datetime] = None
        self._price_scheduler = PriceScheduler(
            grid_fees_sek=float(self._config.get(CONF_GRID_FEES, DEFAULT_GRID_FEES)),
            energy_tax_sek=float(self._config.get(CONF_ENERGY_TAX, DEFAULT_ENERGY_TAX)),
            vat_rate=float(self._config.get(CONF_VAT_RATE, DEFAULT_VAT_RATE)),
            extra_revenue_sek=float(self._config.get(CONF_SELL_EXTRA_REVENUE, DEFAULT_SELL_EXTRA_REVENUE)),
        )

        self._grid_scale = 1000.0 if self._config.get(CONF_GRID_POWER_UNIT, UNIT_W) == UNIT_KW else 1.0
        self._ev_scale   = 1000.0 if self._config.get(CONF_EV_POWER_UNIT,   UNIT_W) == UNIT_KW else 1.0

        # Reserv och cykelkostnad (0,10 kr/kWh) är DP:s egna (B3-beslut).
        self._dp_planner = DPPlanner(
            battery_min_soc=float(self._config.get(CONF_BATTERY_MIN_SOC, DEFAULT_BATTERY_MIN_SOC)),
            battery_max_soc=float(self._config.get(CONF_BATTERY_MAX_SOC, DEFAULT_BATTERY_MAX_SOC)),
            eta_roundtrip=float(self._config.get(CONF_ETA_ROUNDTRIP, DEFAULT_ETA_ROUNDTRIP)),
        )
        self._day_plan: Optional[DayPlan] = None
        self._day_plan_levels: dict = {}
        self._plan_legionella_window: Optional[tuple] = None
        # Dygnsmedel av momentan utetemp för dygnshistoriken (DP:s lastnivå).
        # Egen ackumulator: _temp_samples fylls bara när ingen dämpad sensor finns.
        self._outdoor_temp_day_sum = 0.0
        self._outdoor_temp_day_n = 0
        # Laddaren vars nätladdning planen schemalagt (fas B5.2).
        self._plan_ev_charger_name: Optional[str] = None
        self._last_plan_ps_sig: tuple = (0, None, None)

        # active_car[charger_name] = car_name eller NO_CAR_SELECTED
        # Styrs av select-entiteten i select.py
        self._active_cars: dict[str, str] = {}
        self._init_active_cars()

        # Vakthund: när laddning beordrades (bil vald) men ingen effekt syns ännu
        # charger_name → tidpunkt då laddning startades utan ström
        self._charge_command_times: dict[str, datetime] = {}

        # Rullande median (3-5 sampel) av house_load_entity – dämpar mätarglapp
        # när batteriet byter laddningsriktning.
        self._house_load_samples: list[float] = []

        # Separat, längre glidande medel (se _EVENING_LOAD_AVG_WINDOW) – bara för
        # kvällsmålets huslast-projektion i _compute_loads(), inte för house_load_w
        # i övrigt.
        self._house_load_long_samples: list[tuple[datetime, float]] = []

        # Rullande temperaturmedelvärde för förbrukningsprognos
        # Modellen är kalibrerad mot dygnsmedeltemperatur, inte ögonblicksvärde
        self._temp_samples: list[float] = []
        self._temp_sample_date: str = ""
        self._yesterday_avg_temp: Optional[float] = None

        # Sparad solar_takeover_dt: beräknas live men sparas undan så att
        # inaktuell Solcast-data inte nollställer värdet mitt i natten.
        # Nollställs när sol producerar igen (solar_w > 200 W).
        self._saved_solar_takeover_dt: Optional[datetime] = None

        # Minimitid-spärr för extra varmvatten (förhindrar flimmer på/av)
        self._extra_hot_water_started_at: Optional[datetime] = None
        self._extra_hot_water_actual_state: bool = False

        # Registreras av BatteryAccumulatedCostSensor för att möjliggöra reset via service
        self._battery_cost_reset_cb = None
        self._battery_avg_cost_sek_kwh: float = 0.0
        # Skrivs av BatteryAccumulatedCostSensor; None tills sensorn har återställt
        # sitt värde, så att "Besparing idag" inte bokför en falsk lagerökning.
        self._battery_stock_cost_sek: Optional[float] = None

        # Cache för officiell Nordpool-integration (uppdateras max en gång per dag)
        self._official_nordpool_cache: dict = {}

        # Varning om batteriets egna driftläge inte står på "manual" – då är
        # alla börvärden SEM skriver verkningslösa utan att något syns.
        self._battery_mode_warning_active: bool = False
        self._started_at: datetime = dt_util.now()
        # Väderprognosens dygnsmedeltemperatur per lokalt datum (sätts av
        # _update_forecast_temps) – ger lastnivån per dygn i planen.
        self._forecast_mean_temp_by_date: dict = {}
        # SMHI:s dygnsprognos {datum: (condition, tmax, tmin)} – snötäckningen framåt.
        self._forecast_days_by_date: dict = {}
        # Snötäckta paneler (solar_snow): tillståndet överlever omstart så att en
        # täckning som upptäcktes under dagen gäller även för nattens planering.
        self._snow = SnowState()
        self._snow_store = Store(hass, 1, f"{DOMAIN}_snow")
        self._snow_samples: list[tuple[datetime, float]] = []
        self._solar_factors: dict = {}
        self._plan_snow_sig: tuple = (False, 1.0)

        # Värmepumpens larmbevakning: räknarproverna och ett pågående larm
        # överlever omstart, så att samma larm inte aviseras igen.
        self._hp_alarm = HeatPumpAlarmMonitor()
        self._hp_alarm_store = Store(hass, 1, f"{DOMAIN}_heat_pump_alarm")
        self._hp_alarm_samples_saved: int = 0

        # Golvvärmezoner (H1) och H0-sensorn: rummens vanliga börvärden måste
        # överleva omstart, annars blir ett sänkt värde det nya normalvärdet.
        c = self._config
        self.floor_zones = FloorZoneManager(
            {z: list(c.get(CONF_FLOOR_ZONE_ROOMS[z]) or []) for z in ZONES},
            {z: float(c.get(CONF_FLOOR_ZONE_FLOOR[z]) or DEFAULT_ZONE_FLOOR_C[z]) for z in ZONES},
        )
        self.floor_room_areas = parse_areas(c.get(CONF_FLOOR_ROOM_AREAS))
        self.heat_share = HeatShareTracker()
        self.setback_value = SetbackValueTracker()
        self._floor_store = Store(hass, 1, f"{DOMAIN}_floor_zones")
        self._floor_saved_at: Optional[datetime] = None

        # Produktionskvot (P3-2): rullande 3-dygns kvot faktisk/prognos
        # solproduktion – upptäcker snötäckta/nedsmutsade paneler som
        # Solcast-prognosen inte känner till. Sparas i HA Store.
        self._pv_ratio_store = Store(hass, 1, f"{DOMAIN}_pv_ratio")
        self._pv_ratio_history: list[dict] = []   # senaste 3 dygn: [{date, actual_kwh, forecast_kwh}]
        self._pv_ratio_date: str = ""
        self._pv_today_forecast_kwh: Optional[float] = None
        self._pv_last_actual_reading: float = 0.0
        # Skild från _pv_last_actual_reading > 0: en genuin nolldag (snötäckta
        # paneler) och "sensorn har aldrig svarat" ger BÅDA 0.0 via
        # _get_state_float() – utan den här flaggan hoppas en verklig
        # nollproduktionsdag över helt istället för att räknas som kvot 0,
        # vilket gjorde P3-2 blind under precis det scenario den ska upptäcka.
        self._pv_last_actual_available: bool = False

        # P6-1: senaste skrivningstidpunkt per entitet, för dödband + heartbeat.
        self._last_write_times: dict[str, datetime] = {}

        # 7-dygns rullande snitt av dygnsförbrukning, netto exkl. "dump" –
        # elpatronenergi UTANFÖR ett legionella-desinficeringsfönster (v1.0
        # steg 1B, docs/v1_implementation_plan.md). Poängen: subtraktionen
        # finns för att bryta en självförstärkande slinga – dumpas 5 kWh
        # idag blir morgondagens budget 5 kWh högre, reserven större,
        # nattladdningen större, och mer dumpas. Grindar direkt på
        # legionella-switchen (+ 45 minuters eftersläng för EMS-ESP-lagg),
        # INTE på SEM:s egen extra-varmvatten-switch eller en antagen
        # veckodag – fångar då även pannans egen PV-logik och manuella
        # körningar, inte bara det SEM själv kommenderat. Vid tveksamhet
        # (oläsbar legionella-status) klassas energin som obligatorisk –
        # fel åt det hållet är ofarligare än att exkludera verklig
        # nödvändig förbrukning.
        self._daily_consumption_store = Store(hass, 1, f"{DOMAIN}_daily_consumption")
        self._daily_consumption_history: list[dict] = []  # senaste 7 dygn: [{date, total_kwh, dump_kwh, net_kwh}]
        self._daily_consumption_date: str = ""
        self._dump_energy_today_kwh: float = 0.0
        self._dump_last_update: Optional[datetime] = None
        self._legionella_last_on_time: Optional[datetime] = None

        # Lastprofilens FORM (v1.0 steg 1A, docs/v1_implementation_plan.md):
        # 24 timhinkar, rullande <=21-dygnsfönster, varje dygn normaliserat mot
        # sin egen dygnssumma (en fraktion, inte ett absolutvärde). NIVÅN kommer
        # separat från gradtimmodellen (predicted_daily_kwh) – fönstret får
        # ALDRIG bära nivån, bara formen. Löser årstidsproblemet utan ett
        # vinterläge: ett fönster långt nog för stabila hinkar hinner aldrig
        # med en köldknäpp, men nivån reagerar på morgondagens temperaturprognos
        # direkt eftersom den kommer från en helt annan källa än formen.
        # Kvartshinkar avfärdade – på den nivån är variationen termostatcykling.
        self._hourly_shape_store = Store(hass, 1, f"{DOMAIN}_hourly_shape")
        self._hourly_shape_history: list[dict] = []  # senaste 21 dygn: [{date, hours: [24 fraktioner/None]}]
        self._shape_current_date: str = ""
        self._shape_current_hours: list[Optional[float]] = [None] * 24  # kWh per timme, byggs upp under dygnet
        self._shape_current_hour: int = -1
        self._shape_hour_samples: list[float] = []  # house_load_w-avläsningar inom pågående timme
        # Planlogg: fyra ögonblicksbilder per dygn (00/06/14/20) av hela planen
        # inkl. motivering per slot, så att veckogranskningar kan verifiera
        # VARFÖR något beslutades istället för att gissa. Läsbar som
        # .storage/smart_energy_manager_plan_log.
        self._plan_log_store = Store(hass, 1, f"{DOMAIN}_plan_log")
        self._plan_log: list[dict] = []
        self._plan_log_last_key: str = ""
        # Solcast p10/p50/p90 per 30-minutersslot, två gånger per dygn (första
        # uppdateringen efter 06 och 13). Backtesten saknar verklig prognos-
        # spridning (dess p10 = 0,7 × utfall), så allt som hänger på p10/p50
        # kan bara utvärderas mot det här arkivet.
        self._solcast_archive_store = Store(hass, 1, f"{DOMAIN}_solcast_archive")
        self._solcast_archive: list[dict] = []
        self._solcast_archive_last_key: str = ""
        self._savings = DailySavingsTracker()
        self._savings_store = Store(hass, 1, f"{DOMAIN}_daily_savings")
        self._savings_last_save: Optional[datetime] = None

        # Baslinje för steg 7 punkt 2-trimning ("håll elpatronerna utanför"):
        # hur mycket och hur länge elpatronen/eltillskottet faktiskt kör,
        # oberoende av dygnsförbruknings-spårningens legionella-undantag ovan
        # (den mäter opportunistisk sol-dump, inte kallväders-eltillskott -
        # olika syften, ska inte blandas ihop). Samlas in redan nu (mild
        # höstväderlek, sannolikt mest nollor) så en baslinje finns klar när
        # första kylan kräver eltillskott i vinter.
        self._heating_backup_store = Store(hass, 1, f"{DOMAIN}_heating_backup")
        self._heating_backup_history: list[dict] = []  # senaste 60 dygn: [{date, aux_heat_on_hours, aux_heat_energy_kwh}]
        self._heating_backup_date: str = ""
        self._aux_heat_on_seconds_today: float = 0.0
        self._aux_heat_energy_today_kwh: float = 0.0
        self._heating_backup_last_update: Optional[datetime] = None

    def _init_active_cars(self) -> None:
        """Initiera bilval för alla laddare."""
        chargers = self._get_charger_configs()
        for ch_data in chargers:
            name = ch_data.get("name", "")
            # Vid migration med _auto_select_car: välj bilen direkt
            auto = ch_data.get("_auto_select_car")
            if name not in self._active_cars:
                self._active_cars[name] = auto if auto else NO_CAR_SELECTED

    def _get_charger_configs(self) -> list[dict]:
        """Hämta laddarkonfiguration, med fallback till gamla ev_cars."""
        if CONF_EV_CHARGERS in self._config:
            return self._config[CONF_EV_CHARGERS]
        # Bakåtkompatibilitet
        ev_cars = self._config.get(CONF_EV_CARS, [])
        return _migrate_ev_cars_to_chargers(ev_cars)

    async def async_config_entry_first_refresh(self):
        await self._legionella.async_load()
        await self._remove_retired_stores()
        await self._load_pv_ratio_store()
        await self._load_daily_consumption_store()
        await self._load_hourly_shape_store()
        await self._load_plan_log_store()
        await self._load_solcast_archive_store()
        await self._load_savings_store()
        await self._load_heating_backup_store()
        await self._load_snow_store()
        await self._load_hp_alarm_store()
        await self._load_floor_store()
        await super().async_config_entry_first_refresh()

    async def _remove_retired_stores(self) -> None:
        # Soltidsobservationen och pretakeover-marginalen togs bort i 0.9.88;
        # planen läste aldrig dem. Filerna i .storage städas bort här.
        for key in ("solar_takeover", "export_margin_weekly"):
            try:
                await Store(self.hass, 1, f"{DOMAIN}_{key}").async_remove()
            except Exception as err:
                _LOGGER.debug("Kunde inte ta bort gammal store %s: %s", key, err)

    async def _load_snow_store(self) -> None:
        data = await self._snow_store.async_load()
        if isinstance(data, dict):
            self._snow = SnowState(
                covered=bool(data.get("covered", False)),
                ratio=float(data.get("ratio", 1.0)),
                since=data.get("since"),
                cleared_on=data.get("cleared_on"),
            )

    async def _load_hp_alarm_store(self) -> None:
        data = await self._hp_alarm_store.async_load()
        if isinstance(data, dict):
            self._hp_alarm = HeatPumpAlarmMonitor.from_dict(data)
            self._hp_alarm_samples_saved = len(self._hp_alarm.samples)

    async def _load_floor_store(self) -> None:
        data = await self._floor_store.async_load()
        if isinstance(data, dict):
            self.floor_zones.load(data.get("zones") or {})
            self.heat_share.load(data.get("heat_share") or {})
            self.setback_value.load(data.get("setback_value") or {})

    def _save_floor_store(self, now: datetime, force: bool = False) -> None:
        if not force and self._floor_saved_at and now - self._floor_saved_at < timedelta(minutes=5):
            return
        self._floor_saved_at = now
        self.hass.async_create_task(self._floor_store.async_save({
            "zones": self.floor_zones.to_dict(),
            "heat_share": self.heat_share.to_dict(),
            "setback_value": self.setback_value.to_dict(),
        }))

    def _room_readings(self) -> tuple[dict, dict]:
        """(börvärde, värmer) per konfigurerat rum; None när termostaten är otillgänglig."""
        setpoints: dict = {}
        heating: dict = {}
        for ents in self.floor_zones.rooms_by_zone.values():
            for ent in ents:
                st = self.hass.states.get(ent)
                temp = st.attributes.get("temperature") if st and st.state not in ("unavailable", "unknown") else None
                try:
                    setpoints[ent] = float(temp) if temp is not None else None
                except (TypeError, ValueError):
                    setpoints[ent] = None
                heating[ent] = (st.attributes.get("hvac_action") == "heating") if setpoints[ent] is not None else None
        return setpoints, heating

    async def _write_room_setpoints(self, writes: list[tuple[str, float]], blocking: bool = False) -> None:
        for ent, temp in writes:
            _LOGGER.info("Golvvärmezon: %s → %.1f °C", ent, temp)
            try:
                await self.hass.services.async_call(
                    "climate", "set_temperature", {"entity_id": ent, "temperature": temp}, blocking=blocking,
                )
            except Exception as err:
                _LOGGER.warning("Kunde inte sätta börvärde på %s: %s", ent, err)

    async def _update_floor_zones(self, now: datetime, state: EnergyState) -> None:
        setpoints, heating = self._room_readings()
        self.heat_share.update(now, heating)
        import_w = max(0.0, state.grid_power_l1 + state.grid_power_l2 + state.grid_power_l3)
        self.setback_value.add_sample(now, state.buy_price_sek_kwh, import_w, state.heat_pump_power_w,
                                      state.battery_soc_pct)
        evaluated = self.setback_value.evaluate(now, self._controller.battery_min_soc)
        writes = self.floor_zones.update(now, setpoints, active=self.operating_mode != MODE_MANUAL)
        await self._write_room_setpoints(writes)
        self._save_floor_store(now, force=bool(writes or evaluated))

    async def async_set_floor_zones(self, enabled: Optional[bool] = None, zone: Optional[str] = None,
                                    setback: Optional[float] = None) -> None:
        """Från switchen och sänkningsnumren – skriver direkt i stället för att vänta en cykel."""
        if enabled is not None:
            self.floor_zones.enabled = enabled
        if zone is not None and setback is not None:
            self.floor_zones.setbacks[zone] = setback
        now = dt_util.now()
        setpoints, _ = self._room_readings()
        await self._write_room_setpoints(
            self.floor_zones.update(now, setpoints, active=self.operating_mode != MODE_MANUAL))
        self._save_floor_store(now, force=True)

    async def async_restore_floor_zones(self) -> None:
        """Vid urladdning av integrationen: rummen tillbaka till sina vanliga börvärden."""
        now = dt_util.now()
        setpoints, _ = self._room_readings()
        await self._write_room_setpoints(self.floor_zones.restore_all(now, setpoints), blocking=True)
        await self._floor_store.async_save({
            "zones": self.floor_zones.to_dict(),
            "heat_share": self.heat_share.to_dict(),
            "setback_value": self.setback_value.to_dict(),
        })

    async def _check_heat_pump_alarm(self, now: datetime, buy_price: float) -> None:
        c = self._config
        activity_entity = c.get(CONF_HEAT_PUMP_ACTIVITY_ENTITY)
        comp_entity = c.get(CONF_COMPRESSOR_HEATING_ENERGY_ENTITY)
        aux_entity = c.get(CONF_AUX_HEATING_ENERGY_ENTITY)
        if not (activity_entity or (comp_entity and aux_entity)):
            return
        activity_state = self.hass.states.get(activity_entity) if activity_entity else None
        if activity_entity and self._entity_not_ready_yet(activity_state):
            return
        code_entity = c.get(CONF_HEAT_PUMP_ERROR_CODE_ENTITY)
        code_state = self.hass.states.get(code_entity) if code_entity else None
        m = self._hp_alarm
        prev_source = m.source
        event = m.update(
            now,
            activity_state.state if activity_state else None,
            code_state.state if code_state else None,
            self._get_state_float(comp_entity, default=None) if comp_entity else None,
            self._get_state_float(aux_entity, default=None) if aux_entity else None,
        )
        if event or len(m.samples) != self._hp_alarm_samples_saved:
            self._hp_alarm_samples_saved = len(m.samples)
            self.hass.async_create_task(self._hp_alarm_store.async_save(m.to_dict()))
        if event == "started":
            local = dt_util.as_local(m.since) if m.since else None
            since = f"{local.day}/{local.month} {local:%H:%M}" if local else "okänt"
            if m.source == SOURCE_REPEAT:
                codes = f" ({', '.join(m.trip_codes)})" if m.trip_codes else ""
                message = (
                    f"Värmepumpens kompressor har löst ut {len(m.trips)} gånger sedan {since}{codes}. "
                    "Den startar om av sig själv men går bara korta stunder åt gången. "
                    "Kontrollera pannan och utedelen."
                )
            else:
                cost = m.extra_cost_per_day_sek(now, buy_price)
                reason = (
                    f"pannan rapporterar kompressorlarm{f' {m.code}' if m.code else ''}"
                    if m.source == SOURCE_ALARM
                    else f"elpatronen har värmt huset {m.aux_heating_kwh(now, ENERGY_WINDOW) or 0:.0f} kWh "
                         f"senaste {ENERGY_WINDOW.total_seconds() / 3600:.0f} h medan kompressorn stått still"
                )
                message = (
                    f"Värmepumpens kompressor går inte sedan {since}: {reason}. "
                    "Huset värms med elpatronen, ungefär tre gånger dyrare."
                    + (f" Uppskattad merkostnad {cost:.0f} kr/dygn." if cost else "")
                    + " Kontrollera pannan och utedelen."
                )
            _LOGGER.warning("Värmepumpslarm: %s", message)
            await self._send_hp_alarm_notice("⚠️ Värmepumpen i larm", message)
        elif event == "ended":
            _LOGGER.warning("Värmepumpslarmet har upphört – kompressorn är tillbaka")
            await self.hass.services.async_call(
                "persistent_notification", "dismiss",
                {"notification_id": "sem_heat_pump_alarm"}, blocking=False,
            )
            await self._send_hp_alarm_notice(
                "✅ Värmepumpen igång igen",
                f"Inget nytt kompressorlarm på {REPEAT_WINDOW.total_seconds() / 3600:.0f} h."
                if prev_source == SOURCE_REPEAT else "Kompressorlarmet har upphört.",
                persistent=False,
            )

    async def _send_hp_alarm_notice(self, title: str, message: str, persistent: bool = True) -> None:
        if persistent:
            await self.hass.services.async_call(
                "persistent_notification", "create",
                {"title": title, "message": message, "notification_id": "sem_heat_pump_alarm"},
                blocking=False,
            )
        service = (self._config.get(CONF_HEAT_PUMP_ALARM_NOTIFY) or "").strip()
        if not service:
            return
        domain, _, name = service.partition(".")
        if not name:
            domain, name = "notify", domain
        # Nyare mobilappsregistreringar har bara en notify-entitet och ingen
        # notify.mobile_app_*-tjänst (två telefoner av samma modell, 17 dec).
        if domain == "notify" and self.hass.states.get(f"notify.{name}") is not None:
            call = ("notify", "send_message", {"entity_id": f"notify.{name}", "title": title, "message": message})
        else:
            call = (domain, name, {"title": title, "message": message})
        try:
            await self.hass.services.async_call(*call, blocking=False)
        except Exception as err:
            _LOGGER.warning("Kunde inte skicka värmepumpsnotis via %s: %s", service, err)

    def _solcast_today_energy(self, now: datetime) -> tuple[float, float]:
        """(prognos hittills idag, prognos senaste timmen) i kWh ur Solcasts
        halvtimmar för idag – PriceScheduler tar bara med kommande slots."""
        c = self._config
        entity = c.get(CONF_SOLCAST_TODAY_DETAILED) or c.get(CONF_SOLCAST_TODAY)
        st = self.hass.states.get(entity) if entity else None
        so_far = last_hour = 0.0
        hour_ago = now - timedelta(hours=1)
        for entry in (st.attributes.get("detailedForecast") or []) if st else []:
            try:
                start = entry.get("period_start")
                start = start if isinstance(start, datetime) else datetime.fromisoformat(str(start))
                if start.tzinfo is None:
                    start = dt_util.as_local(start)
                kw = float(entry.get("pv_estimate", 0) or 0)
            except (AttributeError, TypeError, ValueError):
                continue
            end = start + timedelta(minutes=30)
            if dt_util.as_local(start).date() != dt_util.as_local(now).date() or start >= now:
                continue
            so_far += kw * (min(end, now) - start).total_seconds() / 3600.0
            overlap_h = (min(end, now) - max(start, hour_ago)).total_seconds() / 3600.0
            if overlap_h > 0:
                last_hour += kw * overlap_h
        return so_far, last_hour

    def _update_snow(self, now: datetime, outdoor_temp_c: Optional[float]) -> None:
        actual_entity = self._config.get(CONF_ACTUAL_SOLAR_DAILY_ENTITY)
        if not actual_entity:
            return
        actual = self._get_state_float(actual_entity, default=None)
        today = dt_util.as_local(now).date()
        actual_last_hour = None
        if actual is not None:
            self._snow_samples = [
                (ts, v) for ts, v in self._snow_samples
                if dt_util.as_local(ts).date() == today and ts >= now - timedelta(minutes=75) and v <= actual
            ]
            older = [v for ts, v in self._snow_samples if ts <= now - timedelta(hours=1)]
            if older:
                actual_last_hour = actual - older[-1]
            self._snow_samples.append((now, actual))
        so_far, last_hour = self._solcast_today_energy(now)
        new = update_snow_state(self._snow, today, actual, so_far, actual_last_hour, last_hour, outdoor_temp_c)
        if new != self._snow:
            if new.covered != self._snow.covered:
                _LOGGER.info(
                    "Solpanelerna %s: %.1f kWh mot prognos %.1f kWh idag (%.1f °C)",
                    "verkar snötäckta" if new.covered else "producerar igen",
                    actual or 0.0, so_far, outdoor_temp_c if outdoor_temp_c is not None else float("nan"),
                )
            self._snow = new
            self.hass.async_create_task(self._snow_store.async_save(
                {"covered": new.covered, "ratio": new.ratio, "since": new.since, "cleared_on": new.cleared_on}
            ))

    async def _load_pv_ratio_store(self) -> None:
        data = await self._pv_ratio_store.async_load()
        if isinstance(data, dict):
            self._pv_ratio_history = data.get("history", [])
            self._pv_today_forecast_kwh = data.get("today_forecast_kwh")
            self._pv_ratio_date = data.get("ratio_date", "")

    async def _save_pv_ratio_store(self) -> None:
        await self._pv_ratio_store.async_save({
            "history": self._pv_ratio_history,
            "today_forecast_kwh": self._pv_today_forecast_kwh,
            "ratio_date": self._pv_ratio_date,
        })

    def _update_pv_production_ratio(self, now: datetime, solar_forecast_today_kwh: float) -> float:
        """P3-2: rullande 3-dygns kvot faktisk/prognos solproduktion.

        Källor: actual_solar_daily_entity (nollställs vid midnatt) mot Solcasts
        prognos för samma dygn, fångad EN gång tidigt på dygnet (innan
        produktion hunnit äta av "remaining"-värdet). Kvot < 0,6 → golvet
        (build_plan) höjs mot full nattautonomi via _uncertainty_markup().
        """
        actual_entity = self._config.get(CONF_ACTUAL_SOLAR_DAILY_ENTITY)
        if not actual_entity:
            return 1.0

        _actual_state = self.hass.states.get(actual_entity)
        current_actual_available = _actual_state is not None and _actual_state.state not in ("unavailable", "unknown")
        current_actual = self._get_state_float(actual_entity)
        today_str = now.strftime("%Y-%m-%d")

        if today_str != self._pv_ratio_date:
            # Nytt dygn – gårdagens slutvärde är det SENAST SAMPLADE (från
            # föregående cykel), eftersom current_actual redan kan ha
            # nollställts för det nya dygnet av källsensorn. Villkoret kollar
            # _pv_last_actual_available (ett verkligt state fanns), INTE
            # _pv_last_actual_reading > 0 – en genuin nolldag (snötäckta
            # paneler) ska räknas in som kvot 0, inte hoppas över på samma
            # sätt som en sensor som aldrig svarat.
            if (
                self._pv_ratio_date
                and self._pv_today_forecast_kwh is not None
                and self._pv_last_actual_available
            ):
                self._pv_ratio_history.append({
                    "date": self._pv_ratio_date,
                    "actual_kwh": self._pv_last_actual_reading,
                    "forecast_kwh": self._pv_today_forecast_kwh,
                })
                self._pv_ratio_history = self._pv_ratio_history[-3:]
                self.hass.async_create_task(self._save_pv_ratio_store())
                _LOGGER.info(
                    "Produktionskvot: %s faktisk=%.1f kWh prognos=%.1f kWh",
                    self._pv_ratio_date, self._pv_last_actual_reading, self._pv_today_forecast_kwh,
                )
            self._pv_ratio_date = today_str
            self._pv_today_forecast_kwh = None

        if self._pv_today_forecast_kwh is None and solar_forecast_today_kwh > 0:
            self._pv_today_forecast_kwh = solar_forecast_today_kwh
            self.hass.async_create_task(self._save_pv_ratio_store())

        self._pv_last_actual_reading = current_actual
        self._pv_last_actual_available = current_actual_available

        if not self._pv_ratio_history:
            return 1.0
        total_actual = sum(h["actual_kwh"] for h in self._pv_ratio_history)
        total_forecast = sum(h["forecast_kwh"] for h in self._pv_ratio_history)
        return total_actual / total_forecast if total_forecast > 0 else 1.0

    async def _load_daily_consumption_store(self) -> None:
        data = await self._daily_consumption_store.async_load()
        if isinstance(data, dict):
            self._daily_consumption_history = data.get("history", [])
            self._daily_consumption_date = data.get("date", "")
            self._dump_energy_today_kwh = float(data.get("dump_kwh_in_progress", 0.0))

    async def _save_daily_consumption_store(self) -> None:
        await self._daily_consumption_store.async_save({
            "history": self._daily_consumption_history,
            "date": self._daily_consumption_date,
            "dump_kwh_in_progress": self._dump_energy_today_kwh,
        })

    def _get_rolling_consumption_kwh(self) -> Optional[float]:
        """7-dygns (eller färre, tills historiken byggts upp) rullande snitt."""
        vals = [d["net_kwh"] for d in self._daily_consumption_history if "net_kwh" in d]
        return sum(vals) / len(vals) if vals else None

    async def _load_heating_backup_store(self) -> None:
        data = await self._heating_backup_store.async_load()
        if isinstance(data, dict):
            self._heating_backup_history = data.get("history", [])
            self._heating_backup_date = data.get("date", "")
            self._aux_heat_energy_today_kwh = float(data.get("aux_heat_energy_kwh_in_progress", 0.0))
            self._aux_heat_on_seconds_today = float(data.get("aux_heat_on_seconds_in_progress", 0.0))

    async def _save_heating_backup_store(self) -> None:
        await self._heating_backup_store.async_save({
            "history": self._heating_backup_history,
            "date": self._heating_backup_date,
            "aux_heat_energy_kwh_in_progress": self._aux_heat_energy_today_kwh,
            "aux_heat_on_seconds_in_progress": self._aux_heat_on_seconds_today,
        })

    async def _load_hourly_shape_store(self) -> None:
        data = await self._hourly_shape_store.async_load()
        if isinstance(data, dict):
            self._hourly_shape_history = data.get("history", [])
            self._shape_current_date = data.get("date", "")
            raw_hours = data.get("current_hours")
            if isinstance(raw_hours, list) and len(raw_hours) == 24:
                self._shape_current_hours = raw_hours

    async def _save_hourly_shape_store(self) -> None:
        await self._hourly_shape_store.async_save({
            "history": self._hourly_shape_history,
            "date": self._shape_current_date,
            "current_hours": self._shape_current_hours,
        })

    async def _load_plan_log_store(self) -> None:
        data = await self._plan_log_store.async_load()
        if isinstance(data, dict) and isinstance(data.get("snapshots"), list):
            self._plan_log = data["snapshots"]
            if self._plan_log:
                self._plan_log_last_key = str(self._plan_log[-1].get("key", ""))

    async def _save_plan_log_store(self) -> None:
        await self._plan_log_store.async_save({"snapshots": self._plan_log})

    def _maybe_log_plan(self, now: datetime, state, price_schedule) -> None:
        """Sparar en ögonblicksbild av planen vid första planbygget efter
        00:00, 06:00, 14:00 och 20:00 (14 = efter Nordpools morgondagspriser,
        20 = före nattens nätladdningsbeslut). Max 40 bilder (~10 dygn) ×
        36 h framåt håller filen runt 1 MB."""
        try:
            plan = self._day_plan
            if plan is None:
                return
            local = now.astimezone()
            bucket = sum(1 for h in (6, 14, 20) if local.hour >= h)
            key = f"{local:%Y-%m-%d}-{bucket}"

            buy_by_start = {s.start: (s.buy_sek, s.sell_sek) for s in price_schedule.slots}
            cutoff = local + timedelta(hours=36)

            def _rows(p):
                out = []
                for s in p.slots:
                    if s.start >= cutoff:
                        break
                    buy, sell = buy_by_start.get(s.start, (None, None))
                    out.append([
                        s.start.astimezone().strftime("%d %H:%M"), s.action,
                        round(s.target_power_w), round(s.battery_soc_est_pct, 1),
                        round(buy, 3) if buy is not None else None,
                        round(sell, 3) if sell is not None else None,
                        1 if s.hold_battery else 0, s.reason,
                    ])
                return out

            if key == self._plan_log_last_key:
                return
            rows = _rows(plan)

            def _attr(entity_id, name):
                st = self.hass.states.get(entity_id) if entity_id else None
                value = st.attributes.get(name) if st else None
                return round(float(value), 2) if isinstance(value, (int, float)) else None

            tomorrow_entity = self._config.get(CONF_SOLCAST_TOMORROW)
            self._plan_log.append({
                "key": key,
                "at": local.isoformat(timespec="minutes"),
                "soc_pct": round(state.battery_soc_pct, 1),
                "v": round(plan.marginal_value_sek_kwh, 3),
                "v_charge": round(plan.marginal_value_charge_sek_kwh, 3),
                "marginal_slot_start": plan.marginal_slot_start.astimezone().strftime("%d %H:%M") if plan.marginal_slot_start else None,
                "export_floor_kwh": round(plan.export_floor_kwh, 2),
                "pv_production_ratio": round(plan.pv_production_ratio, 2),
                "predicted_daily_kwh": round(state.predicted_daily_kwh, 2),
                "yesterday_consumption_kwh": state.yesterday_consumption_kwh,
                "solar_today_p50_kwh": round(state.solar_forecast_today_kwh, 2),
                "solar_tomorrow_p50_kwh": round(state.solar_forecast_tomorrow_kwh, 2),
                "solar_tomorrow_p10_kwh": _attr(tomorrow_entity, "estimate10"),
                "solar_tomorrow_p90_kwh": _attr(tomorrow_entity, "estimate90"),
                "notes": plan.notes,
                "summary": plan.summary,
                "protected_kwh": round(plan.protected_kwh, 2),
                "daily_load_kwh_by_date": {str(d): round(v, 2) for d, v in self._day_plan_levels.items()},
                "slot_columns": ["start", "action", "power_w", "soc_pct", "buy", "sell", "hold_battery", "reason"],
                "slots": rows,
            })
            self._plan_log = self._plan_log[-40:]
            self._plan_log_last_key = key
            self.hass.async_create_task(self._save_plan_log_store())
        except Exception as err:
            _LOGGER.debug("Planlogg: kunde inte spara ögonblicksbild: %s", err)

    async def _load_solcast_archive_store(self) -> None:
        data = await self._solcast_archive_store.async_load()
        if isinstance(data, dict) and isinstance(data.get("snapshots"), list):
            self._solcast_archive = data["snapshots"]
            if self._solcast_archive:
                self._solcast_archive_last_key = str(self._solcast_archive[-1].get("key", ""))

    async def _save_solcast_archive_store(self) -> None:
        await self._solcast_archive_store.async_save({"snapshots": self._solcast_archive})

    def _maybe_archive_solcast(self, now: datetime, today_attrs: Optional[dict], tomorrow_attrs: Optional[dict]) -> None:
        """Max 120 bilder (60 dygn) × 96 slots ≈ 400 kB."""
        try:
            local = now if now.tzinfo else now.astimezone()
            if local.hour < 6:
                return
            key = f"{local:%Y-%m-%d}-{1 if local.hour >= 13 else 0}"
            if key == self._solcast_archive_last_key:
                return
            rows = []
            for attrs in (today_attrs, tomorrow_attrs):
                for entry in (attrs or {}).get("detailedForecast", []) or []:
                    start = entry.get("period_start")
                    if start is None:
                        continue
                    rows.append([
                        start.isoformat() if isinstance(start, datetime) else str(start),
                        round(float(entry.get("pv_estimate", 0) or 0), 3),
                        round(float(entry.get("pv_estimate10", 0) or 0), 3),
                        round(float(entry.get("pv_estimate90", 0) or 0), 3),
                    ])
            if not rows:
                return
            self._solcast_archive.append({
                "key": key,
                "at": local.isoformat(timespec="minutes"),
                "slot_columns": ["period_start", "p50_kw", "p10_kw", "p90_kw"],
                "slots": rows,
            })
            self._solcast_archive = self._solcast_archive[-120:]
            self._solcast_archive_last_key = key
            self.hass.async_create_task(self._save_solcast_archive_store())
        except Exception as err:
            _LOGGER.debug("Solcast-arkiv: kunde inte spara prognos: %s", err)

    async def _load_savings_store(self) -> None:
        data = await self._savings_store.async_load()
        if isinstance(data, dict):
            self._savings.load(data)

    async def _save_savings_store(self) -> None:
        await self._savings_store.async_save(self._savings.to_dict())

    def _update_daily_savings(self, now: datetime, grid_w: float, battery_w: float, buy: float, sell: float) -> None:
        c = self._config
        # _get_state_float ger 0 för otillgängliga entiteter; en nolla på nätet
        # med batteriet igång skulle bokföras som en stor besparing.
        for entity_id in (c.get(CONF_GRID_POWER_L1), c.get(CONF_GRID_POWER_L2),
                          c.get(CONF_GRID_POWER_L3), c.get(CONF_BATTERY_INVERTER_POWER)):
            st = self.hass.states.get(entity_id) if entity_id else None
            if st is None or st.state in ("unavailable", "unknown"):
                self._savings.pause()
                return
        rolled = self._savings.update(now, grid_w, battery_w, buy, sell, self._battery_stock_cost_sek)
        if rolled or self._savings_last_save is None or now - self._savings_last_save >= timedelta(minutes=15):
            self._savings_last_save = now
            self.hass.async_create_task(self._save_savings_store())

    def _finalize_shape_hour(self) -> None:
        """Skriv in senaste timmens medeleffekt (kWh för den timmen) i
        _shape_current_hours[timmen]. Anropas när timmen eller dygnet byts."""
        if self._shape_current_hour < 0 or not self._shape_hour_samples:
            return
        mean_w = sum(self._shape_hour_samples) / len(self._shape_hour_samples)
        self._shape_current_hours[self._shape_current_hour] = mean_w / 1000.0

    def _update_hourly_shape(self, now: datetime, house_load_w: float) -> None:
        """Ackumulerar house_load_w inom pågående timme; vid timme/dygnsbyte
        stängs föregående timme av och (vid dygnsbyte) committas hela dygnets
        24 timvärden som normaliserade fraktioner till _hourly_shape_history
        (max 21 dygn). Ett ofullständigt dygn (t.ex. efter en omstart mitt på
        dagen) får None för saknade timmar – de hoppas över i P50/P75-uträkningen,
        inte tolkade som noll."""
        today_str = now.strftime("%Y-%m-%d")
        hour = now.hour
        day_changed = today_str != self._shape_current_date
        hour_changed = hour != self._shape_current_hour

        if day_changed or hour_changed:
            self._finalize_shape_hour()
            # Spara varje avslutad timme till disk direkt, inte bara vid
            # dygnsskifte - annars förlorar en omstart mitt på dagen HELA
            # dagens hittills ackumulerade data (upptäckt 2026-09-15: fem
            # dygns sparad historik visade data bara för sena kvällstimmar,
            # eftersom kvälls-omstarter under utveckling nollställde allt
            # sedan midnatt varje gång, natt/morgon hann aldrig committas).
            if not day_changed:
                self.hass.async_create_task(self._save_hourly_shape_store())

        if day_changed:
            if self._shape_current_date and any(h is not None for h in self._shape_current_hours):
                day_total = sum(h for h in self._shape_current_hours if h is not None)
                if day_total > 0:
                    fractions = [
                        (h / day_total if h is not None else None)
                        for h in self._shape_current_hours
                    ]
                    self._hourly_shape_history.append({"date": self._shape_current_date, "hours": fractions})
                    self._hourly_shape_history = self._hourly_shape_history[-21:]
            self._shape_current_hours = [None] * 24
            self._shape_current_date = today_str
            self.hass.async_create_task(self._save_hourly_shape_store())

        if day_changed or hour_changed:
            self._shape_current_hour = hour
            self._shape_hour_samples = []

        self._shape_hour_samples.append(house_load_w)

    def _get_load_shape(self, percentile: float) -> Optional[list[float]]:
        """24 värden (fraktion av dygnets totala kWh per timme), given percentil
        (0.5=P50, 0.75=P75) över det rullande <=21-dygnsfönstret. None om ingen
        historik finns än – build_plan() faller då tillbaka till den platta takten.

        Live-incident 2026-09-23: varje timmes percentil togs oberoende av de
        andra timmarna - en enda dag med en ovanlig kvällslast (elpatron, EV,
        diskmaskin) på EN timme slog igenom fullt i just den timmens 75:e
        percentil, utan att vägas mot att samma dags ÖVRIGA timmar inte alls
        var lika höga. Resultat: P75-formens dygnssumma för kl 18-23 kunde
        själv överstiga 108% av HELA dygnets förbrukning - fysiskt omöjligt.
        energy_planner.py:s merit-order tolkade det som att kvällen krävde
        flera gånger mer energi än verkligheten, åt upp nästan hela
        batteriets kapacitet i förtid och tryngde ut den betydligt mindre
        (och korrekta) morgontoppen helt. Renormaliserar därför resultatet
        till summa 1,0 (en giltig dygnsfördelning) - P75:s avsedda signal
        ("vissa timmar är historiskt mer riskabla") behålls som en RELATIV
        omviktning mellan timmarna, bara utan att blåsa upp dygnstotalen.
        """
        if not self._hourly_shape_history:
            return None
        result: list[Optional[float]] = []
        for hour in range(24):
            vals = sorted(
                d["hours"][hour] for d in self._hourly_shape_history
                if d.get("hours") and len(d["hours"]) == 24 and d["hours"][hour] is not None
            )
            if not vals:
                result.append(None)
                continue
            idx = min(int(percentile * len(vals)), len(vals) - 1)
            result.append(vals[idx])
        if all(v is None for v in result):
            return None
        total = sum(v for v in result if v is not None)
        if total > 0:
            result = [v / total if v is not None else None for v in result]
        return result

    def _build_controller(self) -> EnergyController:
        c = self._config
        return EnergyController(
            max_current_per_phase=float(c.get(CONF_MAX_CURRENT_PER_PHASE, DEFAULT_MAX_CURRENT)),
            grid_voltage=float(c.get(CONF_GRID_VOLTAGE, DEFAULT_GRID_VOLTAGE)),
            max_export_w=float(c.get(CONF_MAX_EXPORT_W, DEFAULT_MAX_EXPORT_W)),
            battery_min_soc=float(c.get(CONF_BATTERY_MIN_SOC, DEFAULT_BATTERY_MIN_SOC)),
            battery_max_soc=float(c.get(CONF_BATTERY_MAX_SOC, DEFAULT_BATTERY_MAX_SOC)),
        )

    # ── Avläsningshjälpare ────────────────────────────────────────────

    def _get_future_solar_hourly(self, now: datetime) -> list[tuple[datetime, float]]:
        """Timvis pessimistisk (p10) soleffekt i kW för dagarna bortom Nordpools
        prishorisont, ur Solcasts forecast_day_3..7. Entitetsnamnen härleds ur
        imorgon-entiteten (…forecast_tomorrow → …forecast_day_N); saknas de
        hoppas de över tyst. Används av legionella-valet."""
        tomorrow_entity = self._config.get(CONF_SOLCAST_TOMORROW)
        if not tomorrow_entity or not tomorrow_entity.endswith("forecast_tomorrow"):
            return []
        base = tomorrow_entity[: -len("forecast_tomorrow")]
        out: list[tuple[datetime, float]] = []
        for n in range(3, 8):
            st = self.hass.states.get(f"{base}forecast_day_{n}")
            if st is None:
                continue
            for entry in st.attributes.get("detailedHourly") or []:
                start = dt_util.parse_datetime(str(entry.get("period_start")))
                kw = entry.get("pv_estimate10")
                if start is not None and kw is not None and start + timedelta(hours=1) > now:
                    out.append((start, float(kw)))
        return out

    def _get_state_float(self, entity_id: Optional[str], default: float = 0.0) -> float:
        if not entity_id:
            return default
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            return default
        try:
            return float(state.state)
        except (ValueError, TypeError):
            return default

    def _get_state_bool(self, entity_id: Optional[str]) -> bool:
        if not entity_id:
            return False
        state = self.hass.states.get(entity_id)
        if state is None:
            return False
        return state.state.lower() in ("on", "true", "1", "home", "charging")

    def _get_state_tristate(self, entity_id: Optional[str]) -> Optional[bool]:
        """Som _get_state_bool, men returnerar None vid unavailable/unknown istället
        för att tolka det som av. Används där ett tillfälligt kommunikationsglapp
        inte får misstolkas som en riktig av-övergång (t.ex. legionella-switchen)."""
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            return None
        return state.state.lower() in ("on", "true", "1", "home", "charging")

    def _get_sun_datetime(self, attribute: str) -> Optional[datetime]:
        """Läs sol-tidpunkt från sun.sun-entitetens attribut."""
        sun_state = self.hass.states.get("sun.sun")
        if sun_state is None:
            return None
        raw = sun_state.attributes.get(attribute)
        if raw is None:
            return None
        try:
            if isinstance(raw, datetime):
                return raw
            dt = datetime.fromisoformat(str(raw))
            if dt.tzinfo is None:
                dt = dt.astimezone()
            return dt
        except (ValueError, TypeError):
            return None

    def _is_charger_connected(self, entity_id: Optional[str]) -> bool:
        """Kontrollera om laddarsensorn indikerar att en bil är ansluten."""
        if not entity_id:
            return False
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            return False
        return state.state.lower() in CHARGER_CONNECTED_STATES

    def _get_grid_power_w(self, entity_id: Optional[str]) -> float:
        return self._get_state_float(entity_id) * self._grid_scale

    def _get_ev_power_w(self, entity_id: Optional[str]) -> float:
        return self._get_state_float(entity_id) * self._ev_scale

    def _nordpool_price_in_cents(self, state_attributes: dict) -> bool:
        """Returnera True om Nordpool-sensorn rapporterar i öre (HACS) istället för kr (officiell)."""
        nordpool_type = self._config.get(CONF_NORDPOOL_TYPE, NORDPOOL_TYPE_HACS)
        if nordpool_type == NORDPOOL_TYPE_OFFICIAL:
            return False
        # HACS: läs price_in_cents från attribut, fallback True
        return bool(state_attributes.get("price_in_cents", True))

    def _get_nordpool_price(self) -> float:
        """Läs Nordpool spotpris och returnera i SEK/kWh."""
        entity_id = self._config.get(CONF_NORDPOOL_ENTITY)
        if not entity_id:
            return 0.0
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            return 0.0
        try:
            raw = float(state.state)
            return raw / 100.0 if self._nordpool_price_in_cents(state.attributes) else raw
        except (ValueError, TypeError):
            return 0.0

    def _build_charger_states(self) -> list[ChargerState]:
        charger_cfgs = self._get_charger_configs()
        result: list[ChargerState] = []

        for i, ch_data in enumerate(charger_cfgs):
            cars = [
                CarConfig(
                    name=car.get("name", "Bil"),
                    ev_soc=car.get("ev_soc") or None,
                    ev_soc_target=float(car.get("ev_soc_target", 80.0)),
                    car_phases=int(car.get("car_phases", 1)),
                    phase=car.get("phase") or None,
                    battery_capacity_kwh=float(car.get("battery_capacity_kwh", 0.0)),
                    deadline_entity=car.get("deadline_entity") or None,
                )
                for car in ch_data.get("cars", [])
            ]

            cfg = ChargerConfig(
                name=ch_data.get("name", "Laddare"),
                charger_switch=ch_data.get("charger_switch", ""),
                charger_current=ch_data.get("charger_current", ""),
                connected_sensor=ch_data.get("connected_sensor") or None,
                charger_power=ch_data.get("charger_power") or None,
                phases=int(ch_data.get("phases", 1)),
                phase=ch_data.get("phase") or None,
                cars=cars,
            )

            connected = self._is_charger_connected(cfg.connected_sensor)
            active_car_name = self._active_cars.get(cfg.name, NO_CAR_SELECTED)

            # SOC för aktiv bil
            soc_pct: Optional[float] = None
            for car in cars:
                if car.name == active_car_name and car.ev_soc:
                    raw = self._get_state_float(car.ev_soc, default=-1.0)
                    if raw >= 0:
                        soc_pct = raw
                    break

            # Rensa bilval automatiskt när SOC-mål är uppnått
            if active_car_name != NO_CAR_SELECTED and soc_pct is not None:
                for car in cars:
                    if car.name == active_car_name and soc_pct >= car.ev_soc_target:
                        _LOGGER.info(
                            "Laddare '%s': %s nådde SOC-mål %.0f%% – återställer bilval",
                            cfg.name, active_car_name, soc_pct,
                        )
                        self._active_cars[cfg.name] = NO_CAR_SELECTED
                        active_car_name = NO_CAR_SELECTED
                        soc_pct = None
                        break

            power_w = self._get_ev_power_w(cfg.charger_power) if cfg.charger_power else 0.0

            # Vakthund: bil vald + laddning beordrad men ingen effekt inom 5 min → rensa bilval
            if active_car_name != NO_CAR_SELECTED and connected:
                prev_decision = self._last_decision
                prev_charger_enabled = (
                    prev_decision is not None
                    and i < len(prev_decision.charger_decisions)
                    and prev_decision.charger_decisions[i].enable
                )
                if prev_charger_enabled and power_w < 50.0:
                    if cfg.name not in self._charge_command_times:
                        self._charge_command_times[cfg.name] = dt_util.now()
                    elif (dt_util.now() - self._charge_command_times[cfg.name]).total_seconds() >= 300:
                        _LOGGER.warning(
                            "Laddare '%s': laddning beordrad i >5 min utan ström (%.0f W) – återställer bilval",
                            cfg.name, power_w,
                        )
                        self._active_cars[cfg.name] = NO_CAR_SELECTED
                        active_car_name = NO_CAR_SELECTED
                        soc_pct = None
                        self._charge_command_times.pop(cfg.name, None)
                else:
                    self._charge_command_times.pop(cfg.name, None)
            else:
                self._charge_command_times.pop(cfg.name, None)

            result.append(ChargerState(
                config=cfg,
                connected=connected,
                active_car_name=active_car_name,
                current_a=self._get_state_float(cfg.charger_current),
                power_w=power_w,
                soc_pct=soc_pct,
            ))

        return result

    def _compute_ev_schedule_inputs(
        self, chargers: list[ChargerState], now: datetime,
    ) -> tuple[float, Optional[datetime], float, Optional[str]]:
        """v1.0 steg 6: deadline-garanti UTÖVER solladdningen i
        energy_controller._compute_loads()s EV-loop. Bara den FÖRSTA laddaren/bilen
        med både `deadline_entity` och `battery_capacity_kwh` konfigurerade och
        en aktiv bil vald schemaläggs - planeraren tar bara emot ETT EV-behov.

        Returnerar (ev_energy_needed_kwh, ev_deadline, ev_max_power_kw,
        charger_name) - allt 0.0/None om ingen bil är deadline-konfigurerad
        just nu (exakt tidigare beteende, ingen schemaläggning alls).
        """
        for ch in chargers:
            car = ch.active_car
            if not car or not car.deadline_entity or car.battery_capacity_kwh <= 0:
                continue
            deadline_state = self.hass.states.get(car.deadline_entity)
            if not deadline_state or deadline_state.state in ("unknown", "unavailable"):
                continue
            deadline = dt_util.parse_datetime(deadline_state.state)
            if deadline is None:
                continue
            if deadline.tzinfo is None:
                deadline = dt_util.as_local(deadline)
            if deadline <= now:
                continue
            soc_now = ch.soc_pct if ch.soc_pct is not None else car.ev_soc_target
            deficit_pct = max(0.0, car.ev_soc_target - soc_now)
            energy_needed_kwh = deficit_pct / 100.0 * car.battery_capacity_kwh
            if energy_needed_kwh <= 0.01:
                continue
            grid_voltage = float(self._config.get(CONF_GRID_VOLTAGE, DEFAULT_GRID_VOLTAGE))
            max_power_kw = MAX_EV_CURRENT * grid_voltage * car.car_phases / 1000.0
            return energy_needed_kwh, deadline, max_power_kw, ch.config.name
        return 0.0, None, 0.0, None

    def _plan_ev_demand(self, state, now: datetime) -> tuple[Optional[dict], Optional[str]]:
        """Bilens nätladdningsbehov till planen (fas B5.2) och laddarens namn.

        Bil med deadline: 16 A fram till deadline. Utan deadline ersätter
        planen vinterns "billig timme" (C05) under samma villkor – lite sol
        idag eller imorgon – med 8 A och deadline nästa 07:00.
        """
        energy, deadline, power_kw, name = self._compute_ev_schedule_inputs(state.chargers, now)
        grid_voltage = float(self._config.get(CONF_GRID_VOLTAGE, DEFAULT_GRID_VOLTAGE))
        if name:
            ch = next(c for c in state.chargers if c.config.name == name)
            return ({"energy_kwh": energy, "deadline": deadline, "power_kw": power_kw,
                     "phases": tuple(ch.effective_phases)}, name)
        low_solar = (
            (0 < state.solar_forecast_today_kwh < DEFAULT_CHEAP_CHARGE_MAX_SOLAR_KWH)
            or state.solar_forecast_tomorrow_kwh < DEFAULT_CHEAP_CHARGE_MAX_SOLAR_KWH
        )
        if not low_solar:
            return None, None
        deadline = now.replace(hour=7, minute=0, second=0, microsecond=0)
        if deadline <= now:
            deadline += timedelta(days=1)
        for ch in state.chargers:
            if not ch.connected or ch.active_car_name == NO_CAR_SELECTED:
                continue
            car = ch.active_car
            if ch.soc_pct is not None and ch.soc_pct >= ch.soc_target:
                continue
            power_kw = max(MIN_EV_CURRENT, MAX_EV_CURRENT // 2) * grid_voltage * ch.car_phases / 1000.0
            hours = (deadline - now).total_seconds() / 3600.0
            if car and car.battery_capacity_kwh > 0 and ch.soc_pct is not None:
                energy = (ch.soc_target - ch.soc_pct) / 100.0 * car.battery_capacity_kwh
            else:
                # Okänt behov: som C05, laddar alla billiga kvartar fram till deadline.
                energy = power_kw * hours
            return ({"energy_kwh": min(energy, power_kw * hours), "deadline": deadline,
                     "power_kw": power_kw, "phases": tuple(ch.effective_phases)}, ch.config.name)
        return None, None

    def _get_house_load_w(self, grid_l1, grid_l2, grid_l3, solar_w, battery_power_w, ev_total_w) -> tuple[float, bool]:
        """Returnerar (huslast_w, from_sensor). from_sensor=True innebär att en
        riktig mätarläsning (median-filtrerad) användes – golvskyddet mot gårdagens
        snitt ska då INTE tillämpas, bara när vi föll tillbaka på energibalansformeln."""
        house_entity = self._config.get(CONF_HOUSE_LOAD_ENTITY)
        if house_entity:
            val = self._get_state_float(house_entity, default=-1.0)
            if val > 0:
                self._house_load_samples.append(val)
                if len(self._house_load_samples) > 5:
                    self._house_load_samples = self._house_load_samples[-5:]
                return statistics.median(self._house_load_samples), True
        grid_total = grid_l1 + grid_l2 + grid_l3
        bat_charge    = max(0.0,  battery_power_w)
        bat_discharge = max(0.0, -battery_power_w)
        return max(0.0, grid_total + solar_w - bat_discharge + bat_charge - ev_total_w), False

    def _get_house_load_avg_w(self, house_load_w: float, now: datetime) -> float:
        """Glidande medel av huslasten över _EVENING_LOAD_AVG_WINDOW – se
        konstantens kommentar för varför kvällsmålet behöver ett trögare
        underlag än den snabba house_load_w."""
        self._house_load_long_samples.append((now, house_load_w))
        cutoff = now - _EVENING_LOAD_AVG_WINDOW
        self._house_load_long_samples = [
            (ts, v) for ts, v in self._house_load_long_samples if ts >= cutoff
        ]
        values = [v for _, v in self._house_load_long_samples]
        return statistics.fmean(values) if values else house_load_w

    # ── Bilval ────────────────────────────────────────────────────────

    def reset_battery_cost(self) -> None:
        """Nollställ batterikostnadsackumulatorn via service-anrop."""
        if self._battery_cost_reset_cb:
            self._battery_cost_reset_cb()

    async def async_export_history(self, directory: Optional[str] = None) -> str:
        """Exportera de interna historik-stores (produktionskvot, dagsförbrukning,
        lastprofil, elpatron-/eltillskottsbaslinje) till CSV via service-anrop.

        Default-katalogen ligger under www/ så filerna blir nedladdningsbara via
        /local/smart_energy_manager_export/ utan extra konfiguration.
        """
        target_dir = directory or self.hass.config.path("www", "smart_energy_manager_export")

        def _write() -> None:
            os.makedirs(target_dir, exist_ok=True)

            with open(os.path.join(target_dir, "pv_ratio.csv"), "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["date", "actual_kwh", "forecast_kwh"])
                for row in self._pv_ratio_history:
                    w.writerow([row.get("date"), row.get("actual_kwh"), row.get("forecast_kwh")])

            with open(os.path.join(target_dir, "daily_consumption.csv"), "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["date", "total_kwh", "dump_kwh", "net_kwh"])
                for row in self._daily_consumption_history:
                    w.writerow([row.get("date"), row.get("total_kwh"), row.get("dump_kwh"), row.get("net_kwh")])

            with open(os.path.join(target_dir, "hourly_shape.csv"), "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["date"] + [f"hour_{h:02d}" for h in range(24)])
                for row in self._hourly_shape_history:
                    hours = row.get("hours") or [None] * 24
                    w.writerow([row.get("date"), *hours])

            with open(os.path.join(target_dir, "heating_backup.csv"), "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["date", "aux_heat_on_hours", "aux_heat_energy_kwh"])
                for row in self._heating_backup_history:
                    w.writerow([row.get("date"), row.get("aux_heat_on_hours"), row.get("aux_heat_energy_kwh")])

        await self.hass.async_add_executor_job(_write)
        _LOGGER.info("Historik exporterad till %s", target_dir)
        return target_dir

    def set_active_car(self, charger_name: str, car_name: str) -> None:
        """Anropas av select-entiteten när användaren väljer bil."""
        self._active_cars[charger_name] = car_name
        _LOGGER.info("Laddare '%s': bil vald → '%s'", charger_name, car_name)

    def get_active_car(self, charger_name: str) -> str:
        return self._active_cars.get(charger_name, NO_CAR_SELECTED)

    def get_charger_car_options(self, charger_name: str) -> list[str]:
        """Returnera lista av bilnamn för en given laddare + sentinel."""
        for ch_data in self._get_charger_configs():
            if ch_data.get("name") == charger_name:
                names = [car.get("name", "Bil") for car in ch_data.get("cars", [])]
                return [NO_CAR_SELECTED] + names
        return [NO_CAR_SELECTED]

    # ── Officiell Nordpool-integration ───────────────────────────────

    async def _fetch_official_nordpool_slots(self) -> dict | None:
        """Hämta prisslots från officiella Nordpool-integrationen via service-anrop.

        Returnerar dict med today/tomorrow-listor i same format som HACS raw_today/raw_tomorrow
        (fältet heter "value" i SEK/kWh). Cachar resultatet per dag.
        """
        entries = self.hass.config_entries.async_entries("nordpool")
        if not entries:
            _LOGGER.warning("Officiell Nordpool-integration ej hittad i HA")
            return None

        entry_id = entries[0].entry_id
        area = self._config.get(CONF_NORDPOOL_AREA, DEFAULT_NORDPOOL_AREA)
        today = dt_util.now().date()
        today_str = today.isoformat()
        tomorrow_str = (today + timedelta(days=1)).isoformat()

        def _convert(slots: list) -> list:
            return [
                {"start": s["start"], "end": s["end"], "value": s["price"] / 1000}
                for s in slots
            ]

        cached = self._official_nordpool_cache
        if cached.get("date") == today_str and cached.get("today"):
            if not cached.get("tomorrow"):
                try:
                    resp = await self.hass.services.async_call(
                        "nordpool", "get_prices_for_date",
                        {"config_entry": entry_id, "date": tomorrow_str},
                        blocking=True, return_response=True,
                    )
                    slots = next(iter((resp or {}).values()), [])
                    if slots:
                        cached["tomorrow"] = _convert(slots)
                except Exception as exc:
                    _LOGGER.debug("Imorgondagens officiella Nordpool-priser ej tillgängliga: %s", exc)
            return cached

        try:
            resp_today = await self.hass.services.async_call(
                "nordpool", "get_prices_for_date",
                {"config_entry": entry_id, "date": today_str},
                blocking=True, return_response=True,
            )
            today_slots = next(iter((resp_today or {}).values()), [])

            resp_tomorrow = await self.hass.services.async_call(
                "nordpool", "get_prices_for_date",
                {"config_entry": entry_id, "date": tomorrow_str},
                blocking=True, return_response=True,
            )
            tomorrow_slots = next(iter((resp_tomorrow or {}).values()), [])

            self._official_nordpool_cache = {
                "date": today_str,
                "today": _convert(today_slots),
                "tomorrow": _convert(tomorrow_slots),
            }
            return self._official_nordpool_cache
        except Exception as exc:
            _LOGGER.warning("Fel vid hämtning av officiella Nordpool-priser: %s", exc)
            return None

    # ── Huvuduppdatering ──────────────────────────────────────────────

    async def _async_update_data(self) -> dict:
        c = self._config
        try:
            spot_price, buy_price, sell_price = self._read_prices()
            yesterday_kwh = self._read_yesterday_kwh()

            grid_l1 = self._get_grid_power_w(c.get(CONF_GRID_POWER_L1))
            grid_l2 = self._get_grid_power_w(c.get(CONF_GRID_POWER_L2))
            grid_l3 = self._get_grid_power_w(c.get(CONF_GRID_POWER_L3))

            solar_w       = self._get_state_float(c.get(CONF_SOLAR_INVERTER_TOTAL))
            _bat_raw      = self._get_state_float(c.get(CONF_BATTERY_INVERTER_POWER))
            battery_pwr_w = -_bat_raw if c.get(CONF_BATTERY_POWER_INVERTED, False) else _bat_raw
            chargers      = self._build_charger_states()

            house_load_w = self._read_house_load_w(
                grid_l1, grid_l2, grid_l3, solar_w, battery_pwr_w, chargers, yesterday_kwh,
            )
            solar_surplus_w = max(0.0, solar_w - house_load_w)

            now = dt_util.now()
            self._update_daily_savings(now, grid_l1 + grid_l2 + grid_l3, battery_pwr_w, buy_price, sell_price)
            house_load_avg_w = self._get_house_load_avg_w(house_load_w, now)
            self._update_hourly_shape(now, house_load_w)
            price_schedule = await self._build_price_schedule(now)
            solar_takeover_dt = self._compute_solar_takeover_dt(yesterday_kwh, house_load_w, solar_w)

            outdoor_temp, temp_for_model = self._read_outdoor_temps(now)
            # Desinficering/legionella pågår? – återanvänd samma switch som legionella-fliken
            disinfecting_active = self._get_state_bool(c.get(CONF_LEGIONELLA_SWITCH))
            predicted_daily_kwh = self._predict_daily_kwh(temp_for_model, disinfecting_active)

            # Legionella – läs switch (tri-state: unavailable ska INTE tolkas som av,
            # annars misstolkas ett kort kommunikationsglapp mot ems-esp som att
            # pannan avslutat körningen) och temp. Läses här (innan dump-spårningen
            # nedan) eftersom båda behöver den.
            legionella_switch_on = self._get_state_tristate(c.get(CONF_LEGIONELLA_SWITCH))
            if legionella_switch_on:
                self._legionella_last_on_time = now
            hot_water_temp = self._get_hot_water_temp()

            self._update_consumption_trackers(now, yesterday_kwh, outdoor_temp, legionella_switch_on)
            self._battery_care_active, days_since_full = self._read_battery_care()
            legionella_active, legionella_reason = self._legionella.should_run_now(
                now, solar_surplus_w,
                switch_is_on=legionella_switch_on,
                water_temp=hot_water_temp,
                price_schedule=price_schedule,
                house_load_w=house_load_avg_w if house_load_avg_w is not None else house_load_w,
                future_solar=self._get_future_solar_hourly(now),
                blocked_reason="Sonnen underhållsladdar" if self._battery_care_active else None,
            )

            state = self._build_energy_state(
                now,
                solar_w=solar_w,
                battery_pwr_w=battery_pwr_w,
                chargers=chargers,
                grid_l1=grid_l1,
                grid_l2=grid_l2,
                grid_l3=grid_l3,
                house_load_w=house_load_w,
                house_load_avg_w=house_load_avg_w,
                hot_water_temp=hot_water_temp,
                legionella_active=legionella_active,
                spot_price=spot_price,
                buy_price=buy_price,
                sell_price=sell_price,
                price_schedule=price_schedule,
                yesterday_kwh=yesterday_kwh,
                outdoor_temp=outdoor_temp,
                disinfecting_active=disinfecting_active,
                predicted_daily_kwh=predicted_daily_kwh,
                solar_takeover_dt=solar_takeover_dt,
            )
            state.battery_care_active = self._battery_care_active
            self._state = state
            full_charge_by = self._update_full_charge(now, state, price_schedule, days_since_full)

            pv_production_ratio = self._update_pv_production_ratio(now, state.solar_forecast_today_kwh)
            self._update_snow(now, state.outdoor_temp_c)

            await self._maybe_rebuild_plan(now, state, price_schedule, pv_production_ratio, full_charge_by)
            active_plan = self._apply_active_plan(now, state)
            decision = await self._decide_and_execute(
                now, state, active_plan, solar_surplus_w, legionella_active, legionella_reason,
            )
            return self._coordinator_data(
                state, decision, price_schedule, solar_surplus_w,
                legionella_active, legionella_reason, pv_production_ratio,
            )

        except Exception as err:
            _LOGGER.exception("Fel vid uppdatering av Smart Energy Manager")
            raise UpdateFailed(f"Error updating Smart Energy Manager: {err}") from err

    def _read_prices(self) -> tuple[float, float, float]:
        c = self._config
        spot_price    = self._get_nordpool_price()
        grid_fees     = float(c.get(CONF_GRID_FEES,         DEFAULT_GRID_FEES))
        energy_tax    = float(c.get(CONF_ENERGY_TAX,        DEFAULT_ENERGY_TAX))
        vat_rate      = float(c.get(CONF_VAT_RATE,          DEFAULT_VAT_RATE))
        extra_revenue = float(c.get(CONF_SELL_EXTRA_REVENUE, DEFAULT_SELL_EXTRA_REVENUE))

        buy_price  = self._controller.calculate_buy_price(spot_price, grid_fees, energy_tax, vat_rate)
        sell_price = self._controller.calculate_sell_price(spot_price, extra_revenue)
        return spot_price, buy_price, sell_price

    def _read_yesterday_kwh(self) -> Optional[float]:
        yest_entity = self._config.get(CONF_YESTERDAY_CONSUMPTION_ENTITY)
        if yest_entity:
            _yest_st = self.hass.states.get(yest_entity)
            if _yest_st:
                _lp = _yest_st.attributes.get("last_period")
                return float(_lp) if _lp is not None else None
        return None

    def _read_house_load_w(
        self, grid_l1, grid_l2, grid_l3, solar_w, battery_pwr_w, chargers, yesterday_kwh,
    ) -> float:
        ev_total_w = sum(ch.power_w for ch in chargers)
        house_load_w, _house_load_from_sensor = self._get_house_load_w(
            grid_l1, grid_l2, grid_l3, solar_w, battery_pwr_w, ev_total_w
        )
        # Golvskydd gäller BARA energibalansformeln (house_load_entity saknas/unavailable).
        # Den formeln har en känd bugg vid batteribyte (urladdning→laddning): grid-sensorn
        # visar export (-) i övergångscykeln → house_load ≈ 0W → solöverskott = hela
        # solproduktionen → batteriet ber om maxladdning från nätet. En riktig mätarläsning
        # (median-filtrerad ovan) ska aldrig klämmas mot gårdagens snitt – en genuin dipp
        # mitt på dagen är då legitim, inte en formelbugg.
        if not _house_load_from_sensor and solar_w > 200 and yesterday_kwh:
            _load_floor = yesterday_kwh / 24.0 * 1000.0
            if house_load_w < _load_floor:
                _LOGGER.debug(
                    "Huslast %.0fW under golvet %.0fW (formelbuggar vid batteribyte) – korrigeras",
                    house_load_w, _load_floor,
                )
                house_load_w = _load_floor
        return house_load_w

    async def _build_price_schedule(self, now: datetime):
        """Prisschema från Nordpool + Solcast-attributen."""
        c = self._config
        nordpool_entity = c.get(CONF_NORDPOOL_ENTITY)
        nordpool_type = c.get(CONF_NORDPOOL_TYPE, NORDPOOL_TYPE_HACS)
        price_schedule = None
        if nordpool_entity:
            try:
                solcast_today_attrs = None
                solcast_tomorrow_attrs = None
                # solcast_today_entity pekar normalt på en "remaining"-sensor (P3-2
                # produktionskvot + låg-sol-EV-marginal vill ha det värdet) som saknar
                # detailedForecast - per-slot-prognosen (is_dark, kvällsfyllning,
                # reserve_at) behöver därför en egen källa. Faller tillbaka på
                # solcast_today_entity om den separata inte är satt.
                sc_today = c.get(CONF_SOLCAST_TODAY_DETAILED) or c.get(CONF_SOLCAST_TODAY)
                sc_tomorrow = c.get(CONF_SOLCAST_TOMORROW)
                if sc_today:
                    st = self.hass.states.get(sc_today)
                    if st:
                        solcast_today_attrs = dict(st.attributes)
                if sc_tomorrow:
                    st = self.hass.states.get(sc_tomorrow)
                    if st:
                        solcast_tomorrow_attrs = dict(st.attributes)
                self._maybe_archive_solcast(now, solcast_today_attrs, solcast_tomorrow_attrs)

                if nordpool_type == NORDPOOL_TYPE_OFFICIAL:
                    official_data = await self._fetch_official_nordpool_slots()
                    if official_data and official_data.get("today"):
                        synthetic_attrs = {
                            "raw_today": official_data["today"],
                            "raw_tomorrow": official_data.get("tomorrow", []),
                        }
                        price_schedule = self._price_scheduler.compute(
                            synthetic_attrs, now,
                            solcast_today_attrs=solcast_today_attrs,
                            solcast_tomorrow_attrs=solcast_tomorrow_attrs,
                            price_in_cents=False,
                        )
                else:
                    nordpool_state = self.hass.states.get(nordpool_entity)
                    if nordpool_state and nordpool_state.attributes:
                        price_schedule = self._price_scheduler.compute(
                            nordpool_state.attributes, now,
                            solcast_today_attrs=solcast_today_attrs,
                            solcast_tomorrow_attrs=solcast_tomorrow_attrs,
                            price_in_cents=self._nordpool_price_in_cents(nordpool_state.attributes),
                        )
            except Exception as e:
                _LOGGER.warning("Kunde inte beräkna prisschema: %s", e)
        return price_schedule

    def _compute_solar_takeover_dt(
        self, yesterday_kwh: Optional[float], house_load_w: float, solar_w: float,
    ) -> Optional[datetime]:
        """Tidpunkt då sol förväntas täcka huslasten.

        Referenslast = gårdagens snitt (stabil, immun mot nattliga spikar).
        Sök först i dagens prognos (framtida slots), sedan imorgons.
        Sparar undan det senaste giltiga värdet så att inaktuell Solcast-data
        inte nollställer takeover-tid mitt i natten.
        """
        c = self._config
        _ref_load_w = (yesterday_kwh / 24.0 * 1000.0) if yesterday_kwh else house_load_w
        solar_takeover_dt = None
        _now_for_takeover = datetime.now(timezone.utc)
        for _sc_key in (CONF_SOLCAST_TODAY_DETAILED, CONF_SOLCAST_TODAY, CONF_SOLCAST_TOMORROW):
            _sc_entity = c.get(_sc_key)
            if not _sc_entity:
                continue
            _sc_st = self.hass.states.get(_sc_entity)
            if not _sc_st:
                continue
            for slot in _sc_st.attributes.get("detailedForecast", []):
                try:
                    slot_start = datetime.fromisoformat(slot["period_start"])
                    if slot_start.tzinfo is None:
                        slot_start = slot_start.replace(tzinfo=timezone.utc)
                    if slot_start <= _now_for_takeover:
                        continue
                    if slot.get("pv_estimate10", 0.0) * 1000.0 >= _ref_load_w:
                        solar_takeover_dt = slot_start
                        break
                except Exception:
                    pass
            if solar_takeover_dt is not None:
                break

        # Nollställ sparat värde när sol producerar (nytt dygn börjar)
        if solar_w > 200:
            self._saved_solar_takeover_dt = None

        if solar_takeover_dt is not None:
            self._saved_solar_takeover_dt = solar_takeover_dt
        elif self._saved_solar_takeover_dt is not None:
            # Solcast inaktuell – återanvänd senast kända takeover-tid
            solar_takeover_dt = self._saved_solar_takeover_dt
            _LOGGER.debug("solar_takeover_dt: Solcast inaktuell, återanvänder sparat värde %s", solar_takeover_dt)
        if solar_takeover_dt is None and (sun_rising := self._get_sun_datetime("next_rising")):
            solar_takeover_dt = sun_rising + timedelta(hours=3)
            _LOGGER.debug("solar_takeover_dt: fallback soluppgång+3h → %s", solar_takeover_dt)
        return solar_takeover_dt

    def _read_outdoor_temps(self, now: datetime) -> tuple[Optional[float], Optional[float]]:
        """(momentan utetemp, temperatur till förbrukningsmodellen).

        Dämpad (utjämnad) utetemp är en bättre proxy för värmebehov än
        ett eget dygnsmedel av momentana avläsningar (se
        docs/forbrukningsanalys.md) – används direkt om konfigurerad,
        annars faller vi tillbaka på det gamla rullande-medel-beteendet.
        Momentanvärdet behövs alltid för state.outdoor_temp_c - oavsett om
        den dämpade sensorn används för modellen eller ej. Läses därför
        okonditionerat, inte bara inuti fallback-grenen.
        """
        c = self._config
        outdoor_temp: Optional[float] = None
        temp_entity = c.get(CONF_OUTDOOR_TEMP_ENTITY)
        if temp_entity:
            val = self._get_state_float(temp_entity)
            if val != 0.0 or self.hass.states.get(temp_entity) is not None:
                outdoor_temp = val

        damped_temp_entity = c.get(CONF_DAMPED_OUTDOOR_TEMP_ENTITY)
        temp_for_model: Optional[float] = None
        if damped_temp_entity:
            val = self._get_state_float(damped_temp_entity)
            if val != 0.0 or self.hass.states.get(damped_temp_entity) is not None:
                temp_for_model = val

        if temp_for_model is None:
            # Bygg upp rullande dygnsmedeltemperatur.
            # Modellen är kalibrerad mot dygnsmedeltemp, inte ögonblicksvärde.
            if outdoor_temp is not None:
                today_str = now.strftime("%Y-%m-%d")
                if today_str != self._temp_sample_date:
                    # Nytt dygn – lås in gårdagens medelvärde och nollställ
                    if self._temp_samples:
                        self._yesterday_avg_temp = sum(self._temp_samples) / len(self._temp_samples)
                        _LOGGER.debug(
                            "Temperaturmedel för %s: %.1f °C (%d mätningar)",
                            self._temp_sample_date, self._yesterday_avg_temp, len(self._temp_samples),
                        )
                    self._temp_samples = []
                    self._temp_sample_date = today_str
                self._temp_samples.append(outdoor_temp)

            # Välj temperaturindata: gårdagens medel om tillgängligt, annars aktuell
            temp_for_model = self._yesterday_avg_temp if self._yesterday_avg_temp is not None else outdoor_temp
        return outdoor_temp, temp_for_model

    def _predict_daily_kwh(self, temp_for_model: Optional[float], disinfecting_active: bool) -> float:
        c = self._config
        predicted_daily_kwh = 0.0
        if temp_for_model is not None:
            t_bal = float(c.get(CONF_HEAT_BALANCE_TEMP, DEFAULT_HEAT_BALANCE_TEMP))
            k     = float(c.get(CONF_HEAT_FACTOR_KWH_DD, DEFAULT_HEAT_FACTOR_KWH_DD))
            base  = float(c.get(CONF_BASE_DHW_KWH, DEFAULT_BASE_DHW_KWH))
            predicted_daily_kwh = base + k * max(0.0, t_bal - temp_for_model)
            if disinfecting_active:
                extra = float(c.get(CONF_DISINFECTING_EXTRA_KWH, DEFAULT_DISINFECTING_EXTRA_KWH))
                predicted_daily_kwh += extra
        return predicted_daily_kwh

    def _update_consumption_trackers(
        self,
        now: datetime,
        yesterday_kwh: Optional[float],
        outdoor_temp: Optional[float],
        legionella_switch_on: Optional[bool],
    ) -> None:
        """Dygnsförbrukning netto exkl. dump och elpatronens baslinje."""
        c = self._config
        # 7-dygns rullande dygnsförbrukning, netto exkl. "dump" – elpatronenergi
        # UTANFÖR ett legionella-desinficeringsfönster (v1.0 steg 1B). Grindar
        # på elpatronens EGNA status/nivå (fångar pannans egen PV-logik och
        # manuella körningar, inte bara SEM:s kommenderade extra-varmvatten),
        # och på den RIKTIGA desinficeringsswitchen med 45 minuters eftersläng
        # (EMS-ESP rapporterar av något innan uppvärmningen faktiskt stannar) –
        # inte en antagen veckodag. auxheaterlevel är en effektnivå i procent av
        # elpatronens märkeffekt (regression: 8,83 kW, 22 dygns data).
        auxheater_status = self._get_state_tristate(c.get(CONF_AUXHEATER_STATUS_ENTITY))
        auxheater_level_val = self._get_state_float(c.get(CONF_AUXHEATER_LEVEL_ENTITY), default=None)
        auxheater_rated_kw = float(c.get(CONF_AUXHEATER_RATED_KW, DEFAULT_AUXHEATER_RATED_KW))
        today_str = now.strftime("%Y-%m-%d")
        if today_str != self._daily_consumption_date:
            if self._daily_consumption_date and yesterday_kwh is not None:
                net_kwh = max(0.0, yesterday_kwh - self._dump_energy_today_kwh)
                self._daily_consumption_history.append({
                    "date": self._daily_consumption_date,
                    "total_kwh": round(yesterday_kwh, 3),
                    "dump_kwh": round(self._dump_energy_today_kwh, 3),
                    "net_kwh": round(net_kwh, 3),
                    "mean_temp_c": (
                        round(self._outdoor_temp_day_sum / self._outdoor_temp_day_n, 2)
                        if self._outdoor_temp_day_n else None
                    ),
                })
                self._daily_consumption_history = self._daily_consumption_history[-7:]
                self.hass.async_create_task(self._save_daily_consumption_store())
                _LOGGER.info(
                    "Dygnsförbrukning %s: totalt %.1f kWh, dump %.1f kWh, netto %.1f kWh",
                    self._daily_consumption_date, yesterday_kwh, self._dump_energy_today_kwh, net_kwh,
                )
            self._dump_energy_today_kwh = 0.0
            self._daily_consumption_date = today_str
            self._dump_last_update = now
            self._outdoor_temp_day_sum = 0.0
            self._outdoor_temp_day_n = 0
        if outdoor_temp is not None:
            self._outdoor_temp_day_sum += outdoor_temp
            self._outdoor_temp_day_n += 1

        if self._dump_last_update is not None:
            _dt_h = (now - self._dump_last_update).total_seconds() / 3600.0
            # Övre gräns (30 min) skyddar mot felaktiga hopp efter en omstart
            # eller ett långt pollningsglapp. Oläsbar elpatron-status/nivå
            # hoppar över cykeln helt (räknas varken som dump eller normal
            # förbrukning just den cykeln) istället för att tolkas som 0 –
            # samma princip som P3-2-fixen.
            if (
                auxheater_status is True
                and auxheater_level_val is not None
                and 0.0 < _dt_h < 0.5
            ):
                in_disinfection_window = (
                    legionella_switch_on is not False  # True ELLER okänt (oklart -> obligatorisk, säkrare riktning)
                    or (
                        self._legionella_last_on_time is not None
                        and now - self._legionella_last_on_time <= timedelta(minutes=45)
                    )
                )
                if not in_disinfection_window:
                    auxheater_power_w = auxheater_level_val / 100.0 * auxheater_rated_kw * 1000.0
                    self._dump_energy_today_kwh += auxheater_power_w / 1000.0 * _dt_h
        self._dump_last_update = now

        # Steg 7 punkt 2-baslinje: elpatron-/eltillskottsaktivitet totalt,
        # OBEROENDE av dygnsförbrukningens legionella-undantag ovan (annat
        # syfte - se kommentaren vid store-deklarationen i __init__). Ingen
        # auxheater_status-koppling (den CONF:en är ofta okonfigurerad,
        # som här) - auxheater_level_val > 0 räcker som "på"-signal.
        if today_str != self._heating_backup_date:
            if self._heating_backup_date:
                self._heating_backup_history.append({
                    "date": self._heating_backup_date,
                    "aux_heat_on_hours": round(self._aux_heat_on_seconds_today / 3600.0, 2),
                    "aux_heat_energy_kwh": round(self._aux_heat_energy_today_kwh, 3),
                })
                self._heating_backup_history = self._heating_backup_history[-60:]
                self.hass.async_create_task(self._save_heating_backup_store())
            self._aux_heat_on_seconds_today = 0.0
            self._aux_heat_energy_today_kwh = 0.0
            self._heating_backup_date = today_str
            self._heating_backup_last_update = now

        if self._heating_backup_last_update is not None:
            _hb_dt_h = (now - self._heating_backup_last_update).total_seconds() / 3600.0
            if auxheater_level_val is not None and 0.0 < _hb_dt_h < 0.5 and auxheater_level_val > 0.0:
                self._aux_heat_on_seconds_today += _hb_dt_h * 3600.0
                aux_power_w = auxheater_level_val / 100.0 * auxheater_rated_kw * 1000.0
                self._aux_heat_energy_today_kwh += aux_power_w / 1000.0 * _hb_dt_h
        self._heating_backup_last_update = now

    def _build_energy_state(
        self,
        now: datetime,
        *,
        solar_w: float,
        battery_pwr_w: float,
        chargers: list,
        grid_l1: float,
        grid_l2: float,
        grid_l3: float,
        house_load_w: float,
        house_load_avg_w: Optional[float],
        hot_water_temp: Optional[float],
        legionella_active: bool,
        spot_price: float,
        buy_price: float,
        sell_price: float,
        price_schedule,
        yesterday_kwh: Optional[float],
        outdoor_temp: Optional[float],
        disinfecting_active: bool,
        predicted_daily_kwh: float,
        solar_takeover_dt: Optional[datetime],
    ) -> EnergyState:
        c = self._config
        return EnergyState(
            solar_power_w=solar_w,
            solar_forecast_today_kwh=self._get_state_float(c.get(CONF_SOLCAST_TODAY)),
            solar_forecast_tomorrow_kwh=self._get_state_float(c.get(CONF_SOLCAST_TOMORROW)),
            # 0 om ingen strypningsentitet konfigurerad - stänger av P4-2 steg 5 helt
            # (se _compute_loads: "if remaining_w > 100 and state.inverter_rated_kw > 0").
            inverter_rated_kw=(
                float(c.get(CONF_SOLAR_INVERTER_RATED_KW, DEFAULT_SOLAR_INVERTER_RATED_KW))
                if c.get(CONF_SOLAR_CURTAILMENT_ENTITY) else 0.0
            ),

            battery_soc_pct=self._get_state_float(c.get(CONF_BATTERY_SOC), default=50.0),
            battery_power_w=battery_pwr_w,
            battery_capacity_kwh=float(c.get(CONF_BATTERY_CAPACITY_KWH, 10.0)),
            battery_max_power_kw=float(c.get(CONF_BATTERY_MAX_POWER_KW, 5.0)),
            battery_ac_discharge_energy_kwh=self._get_state_float(
                c.get(CONF_BATTERY_AC_DISCHARGE_ENERGY_ENTITY), default=None,
            ),
            battery_ac_charge_energy_kwh=self._get_state_float(
                c.get(CONF_BATTERY_AC_CHARGE_ENERGY_ENTITY), default=None,
            ),

            chargers=chargers,

            heat_pump_power_w=self._get_state_float(c.get(CONF_HEAT_PUMP_POWER)),
            heat_pump_phase=c.get(CONF_HEAT_PUMP_PHASE, DEFAULT_HEAT_PUMP_PHASE),
            extra_hot_water_on=self._get_state_bool(c.get(CONF_HEAT_PUMP_EXTRA_HOT_WATER)),
            extra_hot_water_locked_on=self._extra_hot_water_locked(now),
            heat_pump_phase_current_a=self._get_heat_pump_phase_currents(),
            heat_pump_patron_phases=c.get(CONF_HEAT_PUMP_PATRON_PHASES, DEFAULT_HEAT_PUMP_PATRON_PHASES),
            heat_pump_patron_power_kw=float(c.get(CONF_HEAT_PUMP_PATRON_POWER_KW, DEFAULT_HEAT_PUMP_PATRON_POWER_KW)),
            boiler_pvmaxcomp_max_kw=float(c.get(CONF_BOILER_PVMAXCOMP_MAX_KW, DEFAULT_BOILER_PVMAXCOMP_MAX_KW)),

            legionella_active=legionella_active,

            grid_power_l1=grid_l1,
            grid_power_l2=grid_l2,
            grid_power_l3=grid_l3,
            grid_current_l1=self._get_state_float(c.get(CONF_GRID_CURRENT_L1)),
            grid_current_l2=self._get_state_float(c.get(CONF_GRID_CURRENT_L2)),
            grid_current_l3=self._get_state_float(c.get(CONF_GRID_CURRENT_L3)),

            house_load_w=house_load_w,
            house_load_avg_w=house_load_avg_w,
            hot_water_temp_c=hot_water_temp,
            extra_hot_water_max_temp=float(c.get(CONF_EXTRA_HOT_WATER_MAX_TEMP, DEFAULT_EXTRA_HOT_WATER_MAX_TEMP)),
            extra_hot_water_min_temp=float(c.get(CONF_EXTRA_HOT_WATER_MIN_TEMP, DEFAULT_EXTRA_HOT_WATER_MIN_TEMP)),

            spot_price_sek_kwh=spot_price,
            buy_price_sek_kwh=buy_price,
            sell_price_sek_kwh=sell_price,

            operating_mode=self.operating_mode,
            now=now,
            price_schedule=price_schedule,
            yesterday_consumption_kwh=yesterday_kwh,
            rolling_consumption_kwh=self._get_rolling_consumption_kwh(),
            outdoor_temp_c=outdoor_temp,
            avg_temp_yesterday_c=self._yesterday_avg_temp,
            disinfecting_active=disinfecting_active,
            predicted_daily_kwh=predicted_daily_kwh,
            solar_takeover_dt=solar_takeover_dt,
        )

    def _read_battery_care(self) -> tuple[bool, Optional[float]]:
        """(Sonnen underhållsladdar, dagar sedan senaste fulladdning)."""
        entity_id = self._config.get(CONF_BATTERY_CARE_ENTITY)
        st = self.hass.states.get(entity_id) if entity_id else None
        if st is None:
            return False, None
        active = str(st.state).lower() in ("true", "on")
        try:
            days = float(st.attributes["seconds_since_full_charge"]) / 86400.0
        except (KeyError, TypeError, ValueError):
            days = None
        return active, days

    def _update_full_charge(
        self, now: datetime, state: EnergyState, price_schedule, days_since_full: Optional[float],
    ) -> Optional[datetime]:
        # Under Sonnens egen laddning finns inget att beställa.
        if state.battery_care_active or not price_schedule:
            return None
        eta_leg = float(self._config.get(CONF_ETA_ROUNDTRIP, DEFAULT_ETA_ROUNDTRIP)) ** 0.5
        missing_kwh = state.battery_capacity_kwh * max(0.0, 100.0 - state.battery_soc_pct) / 100.0
        return self._full_charge.update(
            now if now.tzinfo else now.astimezone(), days_since_full, state.battery_soc_pct,
            price_schedule.slots, missing_kwh / eta_leg, state.battery_max_power_kw,
        )

    async def _maybe_rebuild_plan(
        self, now: datetime, state: EnergyState, price_schedule, pv_production_ratio: float,
        full_charge_by: Optional[datetime] = None,
    ) -> None:
        """Bygg om dag-framåt-planen när den gått ut eller indata ändrats."""
        c = self._config
        # Direkt efter omstart saknar Sonnen-sensorn värde och SOC faller tillbaka på 50 %;
        # en plan byggd på det låg kvar i 15 min (9/11: V 6,20 kr med batteriet på 99 %).
        soc_known = self._get_state_float(c.get(CONF_BATTERY_SOC), default=None) is not None
        if not (price_schedule and soc_known):
            return
        ps_sig = (
            len(price_schedule.slots),
            price_schedule.slots[0].start if price_schedule.slots else None,
            price_schedule.slots[-1].start if price_schedule.slots else None,
        )
        plan_expired = self._day_plan is None or now >= self._day_plan.valid_until
        # Planen byggs också om när Legionellas fönster ändras (valt,
        # startat, klart) – patronen tar fasutrymmet DP annars laddar i.
        legionella_window = self._legionella.planned_window
        # Ny snötäckning (eller fri igen) ska slå igenom direkt, inte efter 15 min.
        snow_sig = (self._snow.covered, round(self._snow.ratio * 20) / 20)
        if not (plan_expired or ps_sig != self._last_plan_ps_sig
                or legionella_window != self._plan_legionella_window
                or snow_sig != self._plan_snow_sig
                or full_charge_by != self._plan_full_charge_by):
            return
        self._plan_full_charge_by = full_charge_by
        self._plan_legionella_window = legionella_window
        self._plan_snow_sig = snow_sig
        known_loads = []
        if legionella_window is not None:
            known_loads.append((
                legionella_window[0], legionella_window[1],
                float(c.get(CONF_HEAT_PUMP_PATRON_POWER_KW, DEFAULT_HEAT_PUMP_PATRON_POWER_KW)),
                tuple(c.get(CONF_HEAT_PUMP_PATRON_PHASES, DEFAULT_HEAT_PUMP_PATRON_PHASES)),
            ))
        try:
            await self._update_forecast_temps()
            self._solar_factors = solar_factors(
                self._snow, dt_util.as_local(now).date(), self._forecast_days_by_date,
            )
            _tomorrow = dt_util.as_local(now).date() + timedelta(days=1)
            self._day_plan_levels = calibrated_daily_levels(
                self._daily_consumption_history, now.date(), self._forecast_mean_temp_by_date,
            ) or {}
            _ev_demand, self._plan_ev_charger_name = self._plan_ev_demand(state, now)
            _t0 = time.monotonic()
            self._day_plan = await self.hass.async_add_executor_job(functools.partial(
                self._dp_planner.build_plan,
                now=now,
                battery_soc_pct=state.battery_soc_pct,
                battery_capacity_kwh=state.battery_capacity_kwh,
                battery_max_power_kw=state.battery_max_power_kw,
                ps=price_schedule,
                predicted_daily_kwh=state.predicted_daily_kwh,
                solar_forecast_tomorrow_kwh=state.solar_forecast_tomorrow_kwh
                * self._solar_factors.get(_tomorrow, 1.0),
                solar_takeover_dt=state.solar_takeover_dt,
                house_load_w=state.house_load_w,
                pv_production_ratio=pv_production_ratio,
                yesterday_consumption_kwh=state.yesterday_consumption_kwh,
                house_load_avg_w=state.house_load_avg_w,
                rolling_consumption_kwh=state.rolling_consumption_kwh,
                load_shape_p50=self._get_load_shape(0.5),
                daily_load_kwh_by_date=self._day_plan_levels or None,
                known_loads=known_loads,
                ev_demand=_ev_demand,
                phase_limit_a=self._controller.max_current_effective,
                grid_voltage=self._controller.voltage,
                solar_factor_by_date=self._solar_factors or None,
                full_charge_by=full_charge_by,
            ))
            self._last_plan_ps_sig = ps_sig
            _LOGGER.info(
                "Plan (DP) byggd på %.0f ms: %s",
                (time.monotonic() - _t0) * 1000.0, self._day_plan.notes,
            )
            self._maybe_log_plan(now, state, price_schedule)
        except Exception as _plan_err:
            _LOGGER.warning("Plan (DP): kunde inte byggas: %s", _plan_err)

    def _apply_active_plan(self, now: datetime, state: EnergyState) -> Optional[DayPlan]:
        """Planen om den är färsk nog, med aktuell slot inskriven i state."""
        active_plan = plan_if_fresh(self._day_plan, now)
        if (active_plan is None) != self._plan_stale and self._day_plan is not None:
            if active_plan is None:
                _LOGGER.warning("Planen är för gammal – styr utan plan tills en ny byggs")
            else:
                _LOGGER.info("Ny plan – exekutorn följer planen igen")
        self._plan_stale = active_plan is None and self._day_plan is not None
        if active_plan:
            state.battery_full_charge = active_plan.full_charge_by is not None
            _cs = active_plan.slot_at(now)
            state.plan_action = _cs.action if _cs else None
            state.plan_export_floor_kwh = active_plan.export_floor_kwh
            state.plan_marginal_value_charge_sek_kwh = active_plan.marginal_value_charge_sek_kwh
            # Bilens nätladdning kommer bara från planen (B5.2/B5.4.1).
            _ev_cs = _cs if self._plan_ev_charger_name else None
            if _ev_cs is not None:
                state.plan_ev_charge_w = _ev_cs.ev_charge_w
                state.plan_ev_charger_name = self._plan_ev_charger_name
        return active_plan

    async def _decide_and_execute(
        self,
        now: datetime,
        state: EnergyState,
        active_plan: Optional[DayPlan],
        solar_surplus_w: float,
        legionella_active: bool,
        legionella_reason: str,
    ) -> ControlDecision:
        decision = self._controller.compute(state)
        self._last_decision = decision

        # Plan-executor: enda skrivställe för batteriets börvärden när en
        # plan finns (P2-5). Delad metod med backtest-simulatorn – se
        # EnergyController.apply_battery_plan() för hela resonemanget.
        decision = self._controller.apply_battery_plan(
            active_plan, self.operating_mode, state, decision, now, solar_surplus_w,
        )
        self._last_decision = decision

        if legionella_active:
            decision.reason = legionella_reason + " | " + decision.reason

        # Applicera minimitid-spärr på extra varmvatten innan exekvering
        self._apply_extra_hot_water_min_runtime(decision, now)

        # Skicka HA-notifieringar för laddare utan bilval
        if decision.chargers_needing_selection:
            await self._notify_car_selection_needed(decision.chargers_needing_selection)

        await self._check_battery_operating_mode()
        await self._check_heat_pump_alarm(now, state.buy_price_sek_kwh)
        await self._update_floor_zones(now, state)
        # Manual: EnergyController.compute() returnerar en tom ControlDecision
        # (alla fält på sitt default-värde: 0 W, enable=False) för att signalera
        # "inga beslut fattas" - men _execute_decision() skriver blint det den
        # får. Utan denna spärr skrevs den tomma decisionen till Sonnen/laddare/
        # varmvatten varje cykel, vilket i praktiken nollställde/stängde av allt
        # brukaren just då försökte styra manuellt - motsatsen till manual-lägets
        # syfte (CLAUDE.md: "används när du vill styra ... manuellt").
        if self.operating_mode != MODE_MANUAL:
            await self._execute_decision(state, decision, now)
        return decision

    def _coordinator_data(
        self,
        state: EnergyState,
        decision: ControlDecision,
        price_schedule,
        solar_surplus_w: float,
        legionella_active: bool,
        legionella_reason: str,
        pv_production_ratio: float,
    ) -> dict:
        c = self._config
        return {
            "state": state,
            "decision": decision,
            "buy_price": state.buy_price_sek_kwh,
            "sell_price": state.sell_price_sek_kwh,
            "spot_price": state.spot_price_sek_kwh,
            "house_load_w": state.house_load_w,
            "solar_power_w": state.solar_power_w,
            "solar_surplus_w": solar_surplus_w,
            "ev_total_power_w": sum(ch.power_w for ch in state.chargers),
            "battery_soc_pct": state.battery_soc_pct,
            "battery_min_soc": float(c.get(CONF_BATTERY_MIN_SOC, DEFAULT_BATTERY_MIN_SOC)),
            "battery_max_power_kw": state.battery_max_power_kw,
            "legionella_active": legionella_active,
            "legionella_last_run": self._legionella.last_run,
            "legionella_days_since": self._legionella.days_since_last_run,
            "legionella_next_due": self._legionella.next_due(),
            "legionella_reason": legionella_reason,
            "chargers_needing_selection": decision.chargers_needing_selection,
            "price_schedule": price_schedule,
            "yesterday_consumption_kwh": state.yesterday_consumption_kwh,
            "negative_slots_ahead": price_schedule.negative_slots_ahead if price_schedule else 0,
            "best_discharge_price": price_schedule.best_discharge_slot.buy_sek if price_schedule and price_schedule.best_discharge_slot else None,
            "best_charge_price": price_schedule.best_charge_slot.buy_sek if price_schedule and price_schedule.best_charge_slot else None,
            "solar_next_2h_kwh": price_schedule.solar_next_2h_kwh if price_schedule else 0.0,
            "solar_next_4h_kwh": price_schedule.solar_next_4h_kwh if price_schedule else 0.0,
            "solar_next_8h_kwh": price_schedule.solar_next_8h_kwh if price_schedule else 0.0,
            "peak_solar_kw_next_8h": price_schedule.peak_solar_kw_next_8h if price_schedule else 0.0,
            "hours_to_solar_peak": price_schedule.hours_to_solar_peak if price_schedule else 0.0,
            "should_wait_for_solar": price_schedule.should_wait_for_solar if price_schedule else False,
            "day_plan": self._day_plan,
            "pv_production_ratio": pv_production_ratio,
            "daily_savings": self._savings.today_summary(),
            "daily_savings_history": self._savings.history,
            "heat_pump_alarm": self._hp_alarm,
        }

    async def _update_forecast_temps(self) -> None:
        """Fyller _forecast_mean_temp_by_date ur väderentitetens dygnsprognos –
        planens lastnivå per prognosdygn (calibrated_daily_levels). Utan
        väderentitet, eller om anropet misslyckas, behålls förra värdet och
        planen bygger ändå; prognosen är ett tillägg, inte en förutsättning."""
        weather_entity = self._config.get(CONF_WEATHER_ENTITY)
        if not weather_entity:
            return
        if self._entity_not_ready_yet(self.hass.states.get(weather_entity)):
            _LOGGER.debug("Väderprognos: %s inte tillgänglig än efter start", weather_entity)
            return

        try:
            response = await self.hass.services.async_call(
                "weather", "get_forecasts",
                {"entity_id": weather_entity, "type": "daily"},
                blocking=True, return_response=True,
            )
        except Exception as err:
            _LOGGER.warning("Kunde inte hämta väderprognos från %s: %s", weather_entity, err)
            return

        forecast_days = (response or {}).get(weather_entity, {}).get("forecast", [])
        self._forecast_mean_temp_by_date = {}
        self._forecast_days_by_date = {}
        for day in forecast_days:
            try:
                day_dt_raw = day.get("datetime")
                temp_max_c = day.get("temperature")
                temp_min_c = day.get("templow")
                if not day_dt_raw or temp_max_c is None or temp_min_c is None:
                    continue
                day_dt = datetime.fromisoformat(day_dt_raw)
                if day_dt.tzinfo is None:
                    day_dt = day_dt.astimezone()
                day_date = dt_util.as_local(day_dt).date()
                self._forecast_mean_temp_by_date[day_date] = (float(temp_max_c) + float(temp_min_c)) / 2.0
                self._forecast_days_by_date[day_date] = (day.get("condition"), float(temp_max_c), float(temp_min_c))
            except (ValueError, TypeError) as err:
                _LOGGER.debug("Kunde inte tolka väderprognos-dag %s: %s", day, err)

    def _entity_not_ready_yet(self, state) -> bool:
        """Inom _STARTUP_GRACE efter start: entiteten finns inte eller är
        unavailable/unknown – vänta i stället för att varna."""
        if dt_util.now() - self._started_at >= _STARTUP_GRACE:
            return False
        return state is None or state.state in ("unavailable", "unknown")

    async def _check_battery_operating_mode(self) -> None:
        """Varna om batteriets egna driftläge inte står på 'manual' – utan detta
        är alla börvärden SEM skriver verkningslösa, tyst."""
        entity_id = self._config.get(CONF_BATTERY_OPERATING_MODE_ENTITY)
        if not entity_id:
            return
        state = self.hass.states.get(entity_id)
        if self._entity_not_ready_yet(state):
            return
        is_manual = state is not None and state.state.lower() == "manual"

        if not is_manual and not self._battery_mode_warning_active:
            self._battery_mode_warning_active = True
            _LOGGER.warning(
                "Batteriets driftläge (%s) står inte på 'manual' – SEM:s börvärden har ingen effekt",
                entity_id,
            )
            await self.hass.services.async_call(
                "persistent_notification", "create",
                {
                    "title": "⚠️ Smart Energy Manager – batteriet lyssnar inte",
                    "message": (
                        f"`{entity_id}` står inte på **manual**. SEM:s laddnings-/urladdningsbörvärden "
                        f"skrivs men har ingen effekt förrän driftläget ändras."
                    ),
                    "notification_id": "sem_battery_mode_warning",
                },
                blocking=False,
            )
        elif is_manual and self._battery_mode_warning_active:
            self._battery_mode_warning_active = False
            await self.hass.services.async_call(
                "persistent_notification", "dismiss",
                {"notification_id": "sem_battery_mode_warning"},
                blocking=False,
            )

    async def _notify_car_selection_needed(self, charger_names: list[str]) -> None:
        """Skicka persistent HA-notifiering för laddare som behöver bilval."""
        for name in charger_names:
            notification_id = f"sem_car_selection_{name.lower().replace(' ', '_')}"
            await self.hass.services.async_call(
                "persistent_notification", "create",
                {
                    "title": f"⚡ Smart Energy Manager – Välj bil",
                    "message": (
                        f"Laddare **{name}** är ansluten men ingen bil är vald.\n\n"
                        f"Välj bil i entiteten `select.sem_charger_{name.lower().replace(' ', '_')}_active_car` "
                        f"för att starta laddning."
                    ),
                    "notification_id": notification_id,
                },
                blocking=False,
            )

    def _should_write_number(self, entity_id: str, target_value: float, now: datetime) -> bool:
        """P6-1: skriv bara om värdet ändrats mer än dödbandet, eller om
        heartbeat-intervallet passerat sedan senaste skrivningen (självläkning
        om en tidigare skrivning tappades bort). Jämför mot ENTITETENS LIVE-
        tillstånd, inte en egen cache – annars missas externa ändringar."""
        last_write = self._last_write_times.get(entity_id)
        if last_write is None or (now - last_write) >= _HEARTBEAT_INTERVAL:
            return True
        state = self.hass.states.get(entity_id)
        if state is None:
            return True
        try:
            current = float(state.state)
        except (ValueError, TypeError):
            return True
        return abs(current - target_value) > _POWER_DEADBAND_W

    def _should_write_switch(self, entity_id: str, target_on: bool, now: datetime) -> bool:
        """Som _should_write_number, men för switchar (exakt tillståndsjämförelse)."""
        last_write = self._last_write_times.get(entity_id)
        if last_write is None or (now - last_write) >= _HEARTBEAT_INTERVAL:
            return True
        state = self.hass.states.get(entity_id)
        if state is None:
            return True
        return (state.state == "on") != target_on

    async def _write_battery_setpoints(self, charge_w: float, discharge_w: float, now: Optional[datetime] = None) -> None:
        """Skriv batteriets börvärden – nolla alltid motsatt riktning FÖRST (blockerande)
        innan den aktiva riktningen sätts, så att Sonnen aldrig ser båda skilda från noll
        samtidigt vid ett riktningsbyte. P6-1-dödband hoppas bara över om `now` ges
        (async_zero_battery vid unload måste alltid skriva på riktigt, ingen deadband).

        Sonnens API-dokumentation antyder ETT delat internt börvärde (riktning+
        magnitud) bakom "Forcera laddning"/"Forcera urladdning", inte två oberoende
        register - senaste skrivningen vinner oavsett håll. Live-fall 2026-09-06:
        P6-1s hjärtslag (skriv om oförändrat värde minst var 5:e minut) skrev
        periodiskt om den INAKTIVA riktningens 0 mitt under en aktiv laddning/
        urladdning, vilket kortvarigt nollställde det delade börvärdet tills
        nästa cykel rättade till det - synligt som en enstaka nollpunkt i
        battery_inout var ~5-10:e minut. Hjärtslaget skrivs därför bara på den
        inaktiva riktningen när BÅDA ska vara 0 (verklig vila, inget aktivt håll
        håller börvärdet färskt) - annars bara vid en faktisk rättning."""
        charge_entity    = self._config.get(CONF_BATTERY_INVERTER_CHARGE)
        discharge_entity = self._config.get(CONF_BATTERY_INVERTER_DISCHARGE)

        async def _write(entity_id: Optional[str], value: float, blocking: bool, *, skip_heartbeat: bool = False) -> None:
            if not entity_id:
                return
            if now is not None:
                if skip_heartbeat:
                    state = self.hass.states.get(entity_id)
                    if state is not None:
                        try:
                            if abs(float(state.state) - value) <= _POWER_DEADBAND_W:
                                return
                        except (ValueError, TypeError):
                            pass
                elif not self._should_write_number(entity_id, value, now):
                    return
            await self.hass.services.async_call(
                "number", "set_value",
                {"entity_id": entity_id, "value": round(value)},
                blocking=blocking,
            )
            if now is not None:
                self._last_write_times[entity_id] = now

        if charge_w > 0:
            if discharge_w <= 0:
                await _write(discharge_entity, 0, blocking=True, skip_heartbeat=True)
            await _write(charge_entity, charge_w, blocking=False)
        elif discharge_w > 0:
            if charge_w <= 0:
                await _write(charge_entity, 0, blocking=True, skip_heartbeat=True)
            await _write(discharge_entity, discharge_w, blocking=False)
        else:
            await _write(charge_entity, 0, blocking=True)
            await _write(discharge_entity, 0, blocking=True)

    async def async_zero_battery(self) -> None:
        """Nolla båda batteribörvärdena. Anropas vid unload så att integrationen
        aldrig lämnar batteriet fruset i sitt senaste laddnings-/urladdningsläge."""
        await self._write_battery_setpoints(0.0, 0.0)

    async def _execute_decision(self, state: EnergyState, decision: ControlDecision, now: datetime) -> None:
        await self._write_battery_setpoints(
            decision.battery_charge_power_w, decision.battery_discharge_power_w, now
        )

        for ch_state, ch_dec in zip(state.chargers, decision.charger_decisions):
            cfg = ch_state.config
            if ch_dec.enable and ch_dec.current_a > 0 and cfg.charger_current:
                if self._should_write_number(cfg.charger_current, ch_dec.current_a, now):
                    await self.hass.services.async_call(
                        "number", "set_value",
                        {"entity_id": cfg.charger_current, "value": round(ch_dec.current_a)},
                        blocking=False,
                    )
                    self._last_write_times[cfg.charger_current] = now
            if cfg.charger_switch and self._should_write_switch(cfg.charger_switch, ch_dec.enable, now):
                service = "turn_on" if ch_dec.enable else "turn_off"
                await self.hass.services.async_call(
                    "switch", service,
                    {"entity_id": cfg.charger_switch},
                    blocking=False,
                )
                self._last_write_times[cfg.charger_switch] = now

        # Stäng av notifiering för laddare som inte längre behöver bilval
        for ch_state in state.chargers:
            if ch_state.config.name not in decision.chargers_needing_selection:
                notification_id = f"sem_car_selection_{ch_state.config.name.lower().replace(' ', '_')}"
                await self.hass.services.async_call(
                    "persistent_notification", "dismiss",
                    {"notification_id": notification_id},
                    blocking=False,
                )

        # Extra varmvatten (elpatron) – styrs av styrlogik
        hot_water_entity = self._config.get(CONF_HEAT_PUMP_EXTRA_HOT_WATER)
        if hot_water_entity and self._should_write_switch(hot_water_entity, decision.extra_hot_water, now):
            service = "turn_on" if decision.extra_hot_water else "turn_off"
            await self.hass.services.async_call(
                "switch", service,
                {"entity_id": hot_water_entity},
                blocking=False,
            )
            self._last_write_times[hot_water_entity] = now

        # Legionella-switch – separat switch som pannan äger av-sidan
        # Vi slår bara PÅ; pannan slår AV när programmet är klart.
        legionella_switch = self._config.get(CONF_LEGIONELLA_SWITCH)
        if legionella_switch and state.legionella_active:
            # Kontrollera om switchen redan är på för att undvika onödiga anrop
            current = self.hass.states.get(legionella_switch)
            if current and current.state != "on":
                await self.hass.services.async_call(
                    "switch", "turn_on",
                    {"entity_id": legionella_switch},
                    blocking=False,
                )

        # P4-2 steg 5: växelriktarstrypning vid negativt pris. decision.curtailment_pct
        # står på 100 (ostrypt) i alla lägen utom när _compute_loads()s absorptionstrappa
        # aktivt behöver den, så vanlig dödband/hjärtslag räcker - ingen risk att
        # lämna strypningen aktiv efter att priset slutat vara negativt.
        curtailment_entity = self._config.get(CONF_SOLAR_CURTAILMENT_ENTITY)
        if curtailment_entity and self._should_write_number(curtailment_entity, decision.curtailment_pct, now):
            await self.hass.services.async_call(
                "number", "set_value",
                {"entity_id": curtailment_entity, "value": round(decision.curtailment_pct)},
                blocking=False,
            )
            self._last_write_times[curtailment_entity] = now

        # v1.0 steg 7 punkt 5: pannans soldriftläge (number.boiler_pvmaxcomp).
        # SEM sätter bara ett tak - pannan reglerar kompressorn inom det själv.
        # _should_write_number()s dödband (_POWER_DEADBAND_W = 50) är kalibrerat
        # för Watt, inte kW (0-25 kW-spannet) - i praktiken skriver den här
        # entiteten alltså mest på _HEARTBEAT_INTERVAL (5 min), inte på varje
        # verklig förändring. Samma avvägning som curtailment_entity redan gör
        # (curtailment_pct 0-100 mot samma 50-dödband) - inget nytt problem,
        # bara samma befintliga mönster återanvänt.
        pvmaxcomp_entity = self._config.get(CONF_BOILER_PVMAXCOMP_ENTITY)
        if pvmaxcomp_entity and self._should_write_number(pvmaxcomp_entity, decision.boiler_pvmaxcomp_kw, now):
            await self.hass.services.async_call(
                "number", "set_value",
                {"entity_id": pvmaxcomp_entity, "value": round(decision.boiler_pvmaxcomp_kw, 1)},
                blocking=False,
            )
            self._last_write_times[pvmaxcomp_entity] = now

    def _extra_hot_water_locked(self, now: datetime) -> bool:
        """Minimitiden för en pågående Extra VV-körning har inte gått ut."""
        if not self._extra_hot_water_actual_state or self._extra_hot_water_started_at is None:
            return False
        min_runtime_min = float(self._config.get(
            CONF_EXTRA_HOT_WATER_MIN_RUNTIME_MINUTES,
            DEFAULT_EXTRA_HOT_WATER_MIN_RUNTIME_MINUTES,
        ))
        return (now - self._extra_hot_water_started_at).total_seconds() / 60 < min_runtime_min

    def _get_heat_pump_phase_currents(self) -> Optional[dict]:
        """Värmepumpens uppmätta ström per elnätsfas, eller None om ingen
        fasströmsensor är konfigurerad och tillgänglig."""
        c = self._config
        currents: dict[str, float] = {}
        for ph, key in (("L1", CONF_HEAT_PUMP_CURRENT_L1), ("L2", CONF_HEAT_PUMP_CURRENT_L2),
                        ("L3", CONF_HEAT_PUMP_CURRENT_L3)):
            value = self._get_state_float(c.get(key), default=None)
            if value is not None:
                currents[ph] = value
        return currents or None

    def _apply_extra_hot_water_min_runtime(self, decision, now: datetime) -> None:
        """
        Förhindra att extra varmvatten flimrar på/av.

        Om styrlogiken nyss slog PÅ extra varmvatten och minimitiden inte
        har passerat, tvingar vi decision.extra_hot_water = True även om
        styrlogiken nu vill stänga av det. Minimitiden börjar räknas från
        den faktiska start-tidpunkten, inte varje cykel.
        """
        min_runtime_min = float(self._config.get(
            CONF_EXTRA_HOT_WATER_MIN_RUNTIME_MINUTES,
            DEFAULT_EXTRA_HOT_WATER_MIN_RUNTIME_MINUTES,
        ))

        wants_on = decision.extra_hot_water

        if decision.extra_hot_water_hard_stop:
            # Kontrollern eller fasskyddet kräver stopp nu (överskottet borta,
            # fasgräns) – minimitiden får inte hålla kvar patronen på nätel.
            self._extra_hot_water_actual_state = False
            self._extra_hot_water_started_at = None
            return

        if wants_on and not self._extra_hot_water_actual_state:
            # Övergång AV → PÅ: starta timern
            self._extra_hot_water_started_at = now
            self._extra_hot_water_actual_state = True
            return

        if not wants_on and self._extra_hot_water_actual_state:
            # Styrlogiken vill stänga av – kolla om minimitiden har passerat
            if self._extra_hot_water_started_at is not None:
                elapsed_min = (now - self._extra_hot_water_started_at).total_seconds() / 60
                if elapsed_min < min_runtime_min:
                    # Tvinga kvar PÅ tills minimitiden är uppnådd
                    decision.extra_hot_water = True
                    decision.reason += (
                        f" | Extra varmvatten låst PÅ ({elapsed_min:.1f}/{min_runtime_min:.0f} min)"
                    )
                    return
            # Minimitiden har passerat – tillåt avstängning
            self._extra_hot_water_actual_state = False
            self._extra_hot_water_started_at = None
            return

        if wants_on and self._extra_hot_water_actual_state:
            # Fortsätter vara på – inget att göra
            return

        # not wants_on and not self._extra_hot_water_actual_state – redan av, inget att göra

    def _get_hot_water_temp(self) -> Optional[float]:
        """Läs ackumulatortankens temperatur. Returnerar None om ingen sensor konfigurerad."""
        entity_id = self._config.get(CONF_HOT_WATER_TEMP_ENTITY)
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            return None
        try:
            return float(state.state)
        except (ValueError, TypeError):
            return None

    # ── Properties ────────────────────────────────────────────────────

    @property
    def last_decision(self) -> Optional[ControlDecision]:
        return self._last_decision

    @property
    def current_state(self) -> Optional[EnergyState]:
        return self._state

    @property
    def legionella(self) -> LegionellaManager:
        return self._legionella

    @property
    def day_plan(self) -> Optional[DayPlan]:
        return self._day_plan

    @property
    def day_plan_levels(self) -> dict:
        return self._day_plan_levels

    @property
    def snow_state(self) -> SnowState:
        return self._snow

    @property
    def solar_factors(self) -> dict:
        return self._solar_factors
