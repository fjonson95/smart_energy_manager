"""Constants for Smart Energy Manager."""
import re

DOMAIN = "smart_energy_manager"

# Effektsiffror ("+0W", "-2333W") rensas ur beslutstexten. Ligger här och inte
# i sensor.py så att testet kan importera den utan Home Assistant (CI).
POWER_VALUE_RE = re.compile(r"\s*[-+]?\d+(?:\.\d+)?W\b")
PLATFORMS = ["sensor", "binary_sensor", "switch", "number", "select"]

# ── Nätmätare & prissättning ──────────────────────────────────────────────────
CONF_NORDPOOL_ENTITY = "nordpool_entity"
CONF_NORDPOOL_TYPE = "nordpool_type"
NORDPOOL_TYPE_HACS = "hacs"
NORDPOOL_TYPE_OFFICIAL = "official"
CONF_NORDPOOL_AREA = "nordpool_area"
DEFAULT_NORDPOOL_AREA = "SE3"
CONF_SOLCAST_TODAY = "solcast_today_entity"
CONF_SOLCAST_TOMORROW = "solcast_tomorrow_entity"
# Separat entitet för per-slot-prognosen (detailedForecast/30 min). solcast_today_entity
# pekar normalt på en "remaining"-sensor (P3-2 produktionskvot + låg-sol-EV-marginal vill
# ha just det värdet, se coordinator._update_pv_production_ratio) - men Solcasts "remaining"-
# sensorer saknar strukturellt detailedForecast-attributet, så per-slot-logiken (is_dark,
# kvällsfyllning, reserve_at) behöver en egen källa, t.ex. Solcasts "Forecast Today"-sensor.
CONF_SOLCAST_TODAY_DETAILED = "solcast_today_detailed_entity"
CONF_ACTUAL_SOLAR_DAILY_ENTITY = "actual_solar_daily_entity"

CONF_GRID_POWER_L1 = "grid_power_l1_entity"
CONF_GRID_POWER_L2 = "grid_power_l2_entity"
CONF_GRID_POWER_L3 = "grid_power_l3_entity"
CONF_GRID_CURRENT_L1 = "grid_current_l1_entity"
CONF_GRID_CURRENT_L2 = "grid_current_l2_entity"
CONF_GRID_CURRENT_L3 = "grid_current_l3_entity"
CONF_MAX_CURRENT_PER_PHASE = "max_current_per_phase"
CONF_MAX_EXPORT_W = "max_export_w"
CONF_GRID_VOLTAGE = "grid_voltage"
CONF_GRID_FEES = "grid_fees_sek_kwh"
CONF_ENERGY_TAX = "energy_tax_sek_kwh"
CONF_VAT_RATE = "vat_rate"
CONF_SELL_EXTRA_REVENUE = "sell_extra_revenue"
CONF_HOUSE_LOAD_ENTITY = "house_load_entity"
CONF_GRID_POWER_UNIT = "grid_power_unit"
CONF_EV_POWER_UNIT = "ev_power_unit"

# ── Solceller ─────────────────────────────────────────────────────────────────
CONF_SOLAR_INVERTER_TOTAL = "solar_power_total_entity"
# P4-2 steg 5: strypning vid negativt pris. Kalibrerad mot märkeffekt, se P4-1.
CONF_SOLAR_CURTAILMENT_ENTITY = "solar_curtailment_entity"
CONF_SOLAR_INVERTER_RATED_KW = "solar_inverter_rated_kw"
DEFAULT_SOLAR_INVERTER_RATED_KW = 12.0

# ── Batteri ───────────────────────────────────────────────────────────────────
CONF_BATTERY_INVERTER_POWER = "battery_inverter_power_entity"
CONF_BATTERY_INVERTER_CHARGE = "battery_inverter_charge_entity"
CONF_BATTERY_INVERTER_DISCHARGE = "battery_inverter_discharge_entity"
CONF_BATTERY_OPERATING_MODE_ENTITY = "battery_operating_mode_entity"
CONF_BATTERY_SOC = "battery_soc_entity"
CONF_BATTERY_CAPACITY_KWH = "battery_capacity_kwh"
CONF_BATTERY_MAX_POWER_KW = "battery_max_power_kw"
CONF_BATTERY_MIN_SOC = "battery_min_soc"
CONF_BATTERY_MAX_SOC = "battery_max_soc"
# Ackumulerade AC-ur-/urladdningsräknare (kWh, total_increasing) – valfria.
# Om satta: (a) grund för sem_battery_equivalent_cycles (v1.0 steg 1, se
# docs/v1_implementation_plan.md), (b) samma källa eta_roundtrip kalibrerades
# mot 2026-09-08 (0.849, uppmätt mot dessa räknare på just den här
# anläggningen – gäller INTE generellt för andra batterier/config-defaulten).
CONF_BATTERY_AC_DISCHARGE_ENERGY_ENTITY = "battery_ac_discharge_energy_entity"
CONF_BATTERY_AC_CHARGE_ENERGY_ENTITY = "battery_ac_charge_energy_entity"
# Sonnens "Batteriunderhåll aktivt" (state True/False, attribut
# seconds_since_full_charge). Utan den planerar SEM ingen egen fulladdning.
CONF_BATTERY_CARE_ENTITY = "battery_care_entity"

# ── Elpanna / värmepump ───────────────────────────────────────────────────────
CONF_HEAT_PUMP_POWER = "heat_pump_power_entity"
CONF_HEAT_PUMP_EXTRA_HOT_WATER = "heat_pump_extra_hot_water_entity"
CONF_HEAT_PUMP_PHASE = "heat_pump_phase"
CONF_HEAT_PUMP_PATRON_PHASES = "heat_pump_patron_phases"
CONF_HEAT_PUMP_PATRON_POWER_KW = "heat_pump_patron_power_kw"

# v1.0 steg 7 punkt 5: pannans egna soldriftläge (number.boiler_pvmaxcomp,
# 0-25 kW) - SEM sätter bara ett tak, pannan reglerar kompressorn inom det
# själv. Se heat_planner.solar_compressor_boost_kw().
CONF_BOILER_PVMAXCOMP_ENTITY = "boiler_pvmaxcomp_entity"
CONF_BOILER_PVMAXCOMP_MAX_KW = "boiler_pvmaxcomp_max_kw"
DEFAULT_BOILER_PVMAXCOMP_MAX_KW = 25.0

# ── EV-laddare (ny modell) ────────────────────────────────────────────────────
# Lista av laddare; varje laddare har en lista av möjliga bilar.
#
# Laddare-dict:
#   {
#     "name": str,                     # visningsnamn
#     "connected_sensor": str | None,  # sensor som visar connected/charging/disconnected
#     "charger_switch": str,           # switch för att aktivera/avaktivera laddning
#     "charger_current": str,          # number-entitet för strömsättning
#     "charger_power": str | None,     # sensor för faktisk laddeffekt (valfri)
#     "phases": int,                   # 1 eller 3 (hårdvara)
#     "phase": str | None,             # "L1"/"L2"/"L3" – only when phases==1
#     "cars": [                        # lista av bilar som kan använda denna laddare
#       {
#         "name": str,
#         "ev_soc": str | None,        # SOC-sensor
#         "ev_soc_target": float,      # mål-SOC %
#         "phase": str | None,         # fas bilen laddar på (vid 1-fas laddare)
#       },
#       ...
#     ]
#   }
CONF_EV_CHARGERS = "ev_chargers"

# Bakåtkompatibilitet – gamla nyckeln
CONF_EV_CARS = "ev_cars"

# Legacy single-car keys (kept for migration)
CONF_EV_CHARGER_POWER = "ev_charger_power_entity"
CONF_EV_CHARGER_SWITCH = "ev_charger_switch_entity"
CONF_EV_CHARGER_CURRENT = "ev_charger_current_entity"
CONF_EV_CHARGER_PHASES = "ev_charger_phases"
CONF_EV_CHARGER_PHASE = "ev_charger_phase"
CONF_EV_SOC = "ev_soc_entity"

# ── Legionella ────────────────────────────────────────────────────────────────
CONF_LEGIONELLA_ENABLED = "legionella_enabled"
CONF_LEGIONELLA_MIN_INTERVAL_DAYS = "legionella_min_interval_days"
CONF_LEGIONELLA_MAX_INTERVAL_DAYS = "legionella_max_interval_days"
CONF_LEGIONELLA_DURATION_MINUTES = "legionella_duration_minutes"
CONF_LEGIONELLA_LAST_RUN = "legionella_last_run"

# ── Standardvärden ────────────────────────────────────────────────────────────
DEFAULT_MAX_CURRENT = 20
DEFAULT_MAX_EXPORT_W = 14000.0     # Växelriktarens AC-exportgräns (skilt från fasströmsgränsen)
DEFAULT_PHASE_CURRENT_MARGIN = 2.0  # A – marginal mot fasgränsen (trög 30s-reglering + Sonnen-fördröjning)
# Batteriladdningen får öka högst så här fort (1 500 W per 30 s-cykel ≈ 2,2 A per fas).
# Sonnen tappar ibland laddningen till 0 W på egen hand; fasskyddet räknar då med
# senaste kommandot och lade hela glappet ovanpå – 0 → 5,9 kW gav 20,2 A på L2
# (1 dec 2026). Se docs/decisions.md 2026-12-01.
BATTERY_CHARGE_RAMP_W_PER_S = 50.0
DEFAULT_GRID_VOLTAGE = 230
DEFAULT_VAT_RATE = 0.25
DEFAULT_GRID_FEES = 0.45
DEFAULT_ENERGY_TAX = 0.536
DEFAULT_SELL_EXTRA_REVENUE = 0.065  # Nätnytta, Lerum Energi (6,50 öre inkl. moms) – uppmätt (v1.0 steg 1)
DEFAULT_BATTERY_MIN_SOC = 10
DEFAULT_BATTERY_MAX_SOC = 95

# Referensinstallationen (IVT, bekräftat 2026-11-20): kompressorn på L2, patronen mellan L1 och L3.
DEFAULT_HEAT_PUMP_PHASE = "L2"
DEFAULT_HEAT_PUMP_PATRON_PHASES = ["L1", "L3"]
DEFAULT_HEAT_PUMP_PATRON_POWER_KW = 6.0

# Värmepumpens uppmätta fasström (A) per elnätsfas – valfritt. Visar vad som
# faktiskt körs (kompressor på en fas, elpatron mellan två) när Extra VV är på.
CONF_HEAT_PUMP_CURRENT_L1 = "heat_pump_current_l1_entity"
CONF_HEAT_PUMP_CURRENT_L2 = "heat_pump_current_l2_entity"
CONF_HEAT_PUMP_CURRENT_L3 = "heat_pump_current_l3_entity"

# Extra VV: pannan värmer med kompressorn när tanken är svalare än detta och
# kopplar annars direkt in elpatronen (uppmätt 14–24 okt 2026: ≤45 °C bara
# kompressor, ≥48,9 °C patron inom ~20 s). Se docs/decisions.md 2026-10-24.
DHW_COMPRESSOR_MAX_TANK_TEMP_C = 47.0
DHW_COMPRESSOR_POWER_KW = 3.5
# Värmen en dump lagrar hade annars gjorts senare av kompressorn med ungefär
# denna COP; patronens kWh är därför bara värd köppris / COP.
HEAT_PUMP_DHW_COP = 3.5
# Pågående dump avbryts förbi minimitiden när mindre än denna andel av lasten
# täcks av överskottet (resten köps från nätet).
DUMP_HARD_STOP_SURPLUS_RATIO = 0.5

DEFAULT_LEGIONELLA_ENABLED = True
DEFAULT_LEGIONELLA_MIN_INTERVAL_DAYS = 5
DEFAULT_LEGIONELLA_MAX_INTERVAL_DAYS = 9
DEFAULT_LEGIONELLA_DURATION_MINUTES = 110

# ── Fas-alternativ ────────────────────────────────────────────────────────────
EV_PHASE_L1 = "L1"
EV_PHASE_L2 = "L2"
EV_PHASE_L3 = "L3"
EV_PHASES_OPTIONS = [EV_PHASE_L1, EV_PHASE_L2, EV_PHASE_L3]
EV_NUM_PHASES_OPTIONS = [1, 3]
PHASES = ["L1", "L2", "L3"]

# ── Driftlägen ────────────────────────────────────────────────────────────────
MODE_AUTO = "auto"
MODE_FORCE_CHARGE_EV = "force_charge_ev"
MODE_FORCE_CHARGE_BATTERY = "force_charge_battery"
MODE_MANUAL = "manual"
OPERATING_MODES = [MODE_AUTO, MODE_FORCE_CHARGE_EV, MODE_FORCE_CHARGE_BATTERY, MODE_MANUAL]


# ── Laddarsensorvärden som räknas som "ansluten" ──────────────────────────────
CHARGER_CONNECTED_STATES = {"connected", "charging", "plugged_in", "pluggedin", "waiting",
                             "ready", "preparing", "suspended_ev", "suspended_evse","ev connected"}

# Sentinel för "ingen bil vald" på en laddare. INTE "unknown" – det krockar med
# Home Assistants eget reserverade tillstånd för saknad data (STATE_UNKNOWN),
# vilket får select-entiteten att se ut som att den inte har ett värde alls.
NO_CAR_SELECTED = "none"

# ── Övrigt ────────────────────────────────────────────────────────────────────
UPDATE_INTERVAL = 30
MIN_SOLAR_FOR_EV_1PHASE = 1400
MIN_SOLAR_FOR_EV_3PHASE = 4140
MIN_EV_CURRENT = 6
MAX_EV_CURRENT = 16
NEGATIVE_PRICE_THRESHOLD = 0.0
UNIT_W = "W"
UNIT_KW = "kW"

# ── Ackumulatortank & varmvattenstyrning ──────────────────────────────────────
CONF_HOT_WATER_TEMP_ENTITY = "hot_water_temp_entity"
CONF_LEGIONELLA_SWITCH = "legionella_switch_entity"
CONF_EXTRA_HOT_WATER_MAX_TEMP = "extra_hot_water_max_temp"
CONF_EXTRA_HOT_WATER_MIN_TEMP = "extra_hot_water_min_temp"
CONF_LEGIONELLA_TARGET_TEMP = "legionella_target_temp"

DEFAULT_EXTRA_HOT_WATER_MAX_TEMP = 70.0   # °C – stoppa extra varmvatten över denna nivå
DEFAULT_EXTRA_HOT_WATER_MIN_TEMP = 65.0   # °C – starta inte extra varmvatten förrän temp är under detta
DEFAULT_LEGIONELLA_TARGET_TEMP = 65.0     # °C – bekräfta legionella klar när temp nått detta

# Elpatronens (aux heater) egen status/nivå – valfria, för dygnsbudgetens
# dump-exkludering (v1.0 steg 1B). auxheaterlevel är en effektnivå i procent
# av märkeffekten, INTE en energiräknare (sensor.boiler_dhw_auxelecheatnrgcons
# har bara hel-kWh-upplösning och duger inte per cykel).
CONF_AUXHEATER_STATUS_ENTITY = "auxheater_status_entity"
CONF_AUXHEATER_LEVEL_ENTITY = "auxheater_level_entity"
CONF_AUXHEATER_RATED_KW = "auxheater_rated_kw"
DEFAULT_AUXHEATER_RATED_KW = 8.83  # kW – regression av nivå mot energiräknaren, 22 dygns data

# Larmbevakning (heat_pump_alarm.py). EMS-ESP: sensor.boiler_hpactivity,
# sensor.boiler_lastcode, sensor.boiler_nrgconscompheating,
# sensor.boiler_auxelecheatnrgconsheating. Notistjänsten skrivs som
# "notify.mobile_app_xxx"; tom = bara HA-notis.
CONF_HEAT_PUMP_ACTIVITY_ENTITY = "heat_pump_activity_entity"
CONF_HEAT_PUMP_ERROR_CODE_ENTITY = "heat_pump_error_code_entity"
CONF_COMPRESSOR_HEATING_ENERGY_ENTITY = "compressor_heating_energy_entity"
CONF_AUX_HEATING_ENERGY_ENTITY = "aux_heating_energy_entity"
CONF_HEAT_PUMP_ALARM_NOTIFY = "heat_pump_alarm_notify_service"

# Golvvärmezoner (floor_zones.py): rumstermostater per zon, golv per zon och
# rumsytor ("allrum=33.6, tv_rum=13.9") för den ytviktade värmeandelen.
CONF_FLOOR_ZONE_ROOMS = {z: f"floor_zone_{z}_rooms" for z in ("rare", "living", "office", "wet", "bedroom")}
CONF_FLOOR_ZONE_FLOOR = {z: f"floor_zone_{z}_floor" for z in ("rare", "living", "office", "wet", "bedroom")}
CONF_FLOOR_ROOM_AREAS = "floor_room_areas"

# ── Prisplanering ─────────────────────────────────────────────────────────────
CONF_YESTERDAY_CONSUMPTION_ENTITY = "yesterday_consumption_entity"
CONF_OUTDOOR_TEMP_ENTITY = "outdoor_temp_entity"
# Dämpad (utjämnad) utetemp – bättre proxy för värmebehov än momentan avläsning.
# Valfri: om satt, ersätter den momentana temp_for_model-uppbyggnaden helt.
CONF_DAMPED_OUTDOOR_TEMP_ENTITY = "damped_outdoor_temp_entity"
# Weather-entitet (t.ex. weather.smhi_home) vars dygnsprognos (weather.get_forecasts,
# type: daily) ger prognosdygnens medeltemperatur till planens lastnivå
# (dp_planner.calibrated_daily_levels). Valfri: utan den används gårdagens nivå.
CONF_WEATHER_ENTITY = "weather_entity"

# ── Förbrukningsprognos ───────────────────────────────────────────────────────
# Modell: predicted_kwh = base_dhw + k_heat * max(0, T_balance - temp)
# Kalibrerade mot helårsstatistik okt 2025–sep 2026 (kompressor-andel =
# boiler_nrgconstotal-delta minus auxelecheatnrgconstotal-delta, mot
# thermostat_dampedoutdoortemp), se docs/forbrukningsanalys.md avsnitt 7.
# Ersätter den tidigare kalibreringen (nov 2025–jul 2026, k=1.275) som kraftigt
# underskattade förbrukningen vid riktig kyla (t.ex. -7,8°C: gamla modellen
# ~29 kWh mot uppmätt 63 kWh).
CONF_HEAT_BALANCE_TEMP       = "heat_balance_temp"
CONF_HEAT_FACTOR_KWH_DD      = "heat_factor_kwh_dd"
CONF_BASE_DHW_KWH            = "base_dhw_kwh"
CONF_DISINFECTING_EXTRA_KWH  = "disinfecting_extra_kwh"
DEFAULT_HEAT_BALANCE_TEMP    = 12.0   # °C – balanstemperatur (uppvärmning startar under denna)
DEFAULT_HEAT_FACTOR_KWH_DD   = 2.39   # kWh per gradddag
DEFAULT_BASE_DHW_KWH         = 1.0    # kWh/dag – fast varmvattenbas
DEFAULT_DISINFECTING_EXTRA_KWH = 5.0  # kWh extra vid desinficering/legionella

# DP-planerarens dygnsnivå (fas B3): 7 dygns faktiska snitt + k × graddagsdelta.
# Helhus, kalibrerad mot jan–apr + aug–sep 2026 (docs/decisions.md B3) – inte
# samma modell som heat_factor_kwh_dd ovan, som bara beskriver uppvärmningen.
DP_LOAD_BALANCE_TEMP_C = 15.0
DP_LOAD_K_KWH_DD       = 2.53

# EV-marginal i exportgolvet: flat säkerhetsbuffert (inte hela vägen till
# soc_target) när en bil är vald och kan behöva ladda under ett mörkt/lågsol-
# fönster. Se energy_planner.py::build_plan().
CONF_NEGATIVE_PRICE_THRESHOLD = "negative_price_threshold_sek"
CONF_PROACTIVE_ABSORPTION_SLOTS = "proactive_absorption_slots"
CONF_BATTERY_POWER_INVERTED = "battery_power_inverted"
CONF_ETA_ROUNDTRIP = "eta_roundtrip"

DEFAULT_NEGATIVE_PRICE_THRESHOLD = 0.0   # SEK/kWh
DEFAULT_PROACTIVE_ABSORPTION_SLOTS = 4   # Antal negativa kvartstimmar inom 2h för att reagera
DEFAULT_ETA_ROUNDTRIP = 0.849            # Batteriets tur-och-retur-verkningsgrad – uppmätt (v1.0 steg 1):
                                          # sensor.sonnen_batt_use_energy / sensor.sonnen_battcharge_energy,
                                          # anläggningens egna AC-räknare, inte en antagen siffra

DEFAULT_CHEAP_CHARGE_MAX_SOLAR_KWH = 10.0   # Lite sol idag/imorgon (kWh): bilens 8 A-schema

# ── Minimitid för extra varmvatten ──────────────────────────────────────────────
CONF_EXTRA_HOT_WATER_MIN_RUNTIME_MINUTES = "extra_hot_water_min_runtime_minutes"
DEFAULT_EXTRA_HOT_WATER_MIN_RUNTIME_MINUTES = 5
