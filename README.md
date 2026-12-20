# Smart Energy Manager – HACS Integration

![Version](https://img.shields.io/badge/version-0.9.98-blue)

A HACS integration for Home Assistant that optimizes self-consumption of solar energy with battery, EV charger, and electric boiler/water heater.

Läs detta på svenska: [README.sv.md](https://github.com/fjonson95/smart_energy_manager/blob/main/README.sv.md)

## What's New in 0.9.98

- Floor heating zones: lower the rooms per zone (0–4 degrees, never below the zone's floor) with a switch and a number per zone; off returns the rooms to their usual setpoints.
- New sensors: heating share per zone and "Floor heating – possible saving", what a setback would have saved yesterday while the battery was empty.

Older releases: [CHANGELOG.md](CHANGELOG.md).

## System Overview

Single-line overview of the installation SEM was built for (from the electrical drawings; the house's own panel is not included):

```
Grid 3×20 A
  │
Utility meter (Kamstrup) ── HAN port → P1IB → MQTT over Wi-Fi → HA
  │
HB1 40 A ──── Garage, MB3 63 A
                ├── C16A 3-phase ── EV charger (grid side – not backed up)
                ├── RCD 30 mA, C16A ── Sonnen 10 battery (3-phase)
                │      WM271 + current transformers: voltage, "Prod" (solar), "Förb" (house) → Sonnen via Modbus
                └── Sonnen Protect (contactors Q5P/Q6P: grid ⇄ backup)
                      │ protected side
Incoming cabinet ─────┤
                      ├── HB2 40 A ── C20A ── Solar inverter (3-phase)
                      └── Storage building, MB4 63 A ── 3EM (measures house + storage building)
                            ├── RCD 25 A/30 mA
                            │     ├── F1 C16A 3-phase ── Boiler/heat pump (own phase meter)
                            │     │     compressor ~3.5 kW on one phase, heating element ~5.8 kW across the other two
                            │     ├── F2 C16A 3-phase ── outlet
                            │     └── F3–F7 C10A ── lighting, outlets, fridge/freezer, other groups
                            └── House panel (not in the drawing)
```

- **Phase limit**: 3 × 20 A main fuses. SEM regulates against `max_current_per_phase` (17 A) minus a 2 A margin and adds up the battery, EV charger and boiler per phase (`_apply_phase_limits()`).
- **Backup**: everything on the protected side (solar inverter, house, storage building) is behind Sonnen Protect. The EV charger is on the grid side and is not powered during an outage.
- **Battery metering**: the WM271 belongs to the Sonnen battery (its own control). SEM reads the battery through the Sonnen integration.

> **NOTE:** The charger's number of phases (hardware) and the car's number of phases (`car_phases`, 1/2/3-phase) are two separate settings. Phase load in the phase protection is always governed by the **car's** built-in charger, not by the charger hardware's phase count – see [EV Charger and Car Selection](#ev-charger-and-car-selection).

### Electricity Meter Roles

| Meter | Location | In the drawing | Sign | Unit |
|---|---|---|---|---|
| Meter 1 | Grid connection | utility meter via HAN port (P1IB, MQTT) | Negative = export, Positive = import | kW |
| Meter 2 | Battery inverter AC side | Sonnen 10 (via the Sonnen integration) | Negative = consumption | W |
| Meter 3 | Solar inverter | inverter behind HB2/C20A | Positive = production | W |
| Meter 4 | Property load (excl. solar, battery, and EV charger) | 3EM at MB4 (house + storage building) | Positive = consumption | W |
| Meter 5 | Boiler | phase meter on F1 | Positive = consumption | W |

> **NOTE:** Meter 1 reports in **kW** – select the unit `kW` in the configuration. The EV charger (internal meter) also reports in **kW**.

---

## Features

### Auto Mode (Self-Consumption)
1. **Cover household load** – priority 1
2. **Charge cars from solar** – when solar surplus ≥ 1,400 W (1-phase) or 4,140 W (3-phase); current adjusted dynamically
3. **Charge cars from the grid according to the plan** – a car with a deadline (`deadline_entity`) gets the cheapest quarters before the deadline at 16 A; without a deadline, when little sun is expected today or tomorrow, it gets the cheapest quarters until 07:00 at 8 A. The car only charges from the grid in quarters the plan scheduled, and its load counts towards the phase limit
4. **Store solar surplus in the battery according to the plan** – in a charging quarter the battery takes the whole surplus; in other quarters the surplus is stored when the sell price is below the plan's stored value (V_charge) and sold otherwise. The boiler's solar mode and the hot-water dump only get what the battery leaves
5. **Extra hot water from solar surplus** – when the surplus covers the whole load (the boiler picks the compressor, ~3.5 kW, below 47 °C and the heating element, ~5.8 kW, above) and the heat is worth more than the sell price: when the battery is full, when the sell price is above the plan's stored value, or after negative prices earlier in the day. Tank temperature must be below the configured maximum (default 70°C)
6. **Battery charge/discharge follows a 48 h plan** – a dynamic program over the coming price slots, Solcast forecast and load forecast finds the cheapest battery schedule and decides per quarter-hour whether to store solar, cover the house from the battery, charge from the grid or export. See `sensor.sem_day_plan_*` and the energy plan card
7. **Negative electricity prices** – absorb all possible solar power into battery, cars, and hot water

### Price Planning (quarter-hours ahead)
Based on Nord Pool's `raw_today`/`raw_tomorrow` attributes, the following are calculated each cycle:
- **Best charging/discharging hour** for the coming 12h
- **Negative prices ahead** – the plan sees negative sell prices in its price horizon and leaves room in the battery for them itself. When ≥ 4 quarter-hours with a negative sell price are expected within 2 h, `sensor.sem_negative_slots_ahead` also shows a suggested headroom (attributes `should_absorb_proactively`, `recommended_headroom_pct`, up to 30 %) – informational only, the battery follows the plan. Extra hot water and EV charging are **not** started proactively; they wait until the price is actually negative
- Results are exposed via `sensor.sem_negative_slots_ahead`, `sensor.sem_best_discharge_price`, and `sensor.sem_best_charge_price`

### Solcast Solar Forecast (30-minute resolution)
If Solcast sensors are configured, the `detailedForecast` attribute (30-minute `pv_estimate` values in kW) is read each cycle and matched against Nord Pool price slots:
- **Per-slot solar data** – each price slot gets an expected solar power value (kW) and energy (kWh)
- **Solar aggregates** – rolling forecasts for the next 2 h, 4 h, and 8 h exposed as sensors
- **Peak solar** – the expected peak power (kW) within 8 h and how many hours until it occurs
- `sensor.sem_wait_for_solar` turns `on` when ≥ 2 kWh of solar is expected within 2 h and the buy price is above SEK 0.50/kWh – informational only; the plan already counts on the forecast solar when it decides on grid charging

### Force Modes
- **Force EV Charge** – charge all connected cars from the grid (max current, phase-limited)
- **Force Battery Charge** – charge battery from the grid

### Manual Mode
- **Manual** – disables all automatic control. No decisions are made; used when you want to control battery/charger/hot water manually via your own automations. Selected via `select.sem_operating_mode` (there is no dedicated switch for this mode).

### Phase Protection
Calculates phase load per phase and reduces in priority order:
1. Reduces EV charging current (lowest-priority charger first)
2. Reduces battery charging
3. Turns off extra hot water (heating element)

---

## EV Charger and Car Selection

### Charger → Cars Model

Each EV charger is configured as a **hardware unit** with a list of cars that can use it. When a car is connected, the user selects which car it is via a `select` entity in the dashboard.

```
Charger A (3-phase hardware)
├── Connection sensor: sensor.charger_status
├── Car 1: Volvo XC40    (SOC sensor, target 80%, 1-phase car charger, phase L1)
└── Car 2: Tesla Model 3 (SOC sensor, target 90%, 3-phase car charger)
```

The phase load that the phase protection calculates is always determined by the **car's** `car_phases` (1/2/3-phase), not by the charger hardware's phase count. A 1-phase car only loads its selected phase; a 2-phase car loads its phase plus the next one (e.g., L1+L2); a 3-phase car loads all three phases equally.

### Car Selection Flow

1. Car is connected → `sensor.sem_charger_a_connected` → `on`
2. The system pauses charging and sends a persistent HA notification
3. The user selects the car in `select.sem_charger_a_active_car`
4. The system charges using the correct SOC target and phase setting for the selected car
5. The notification closes automatically

### Configuration per Charger

| Setting | Description |
|---|---|
| Name | Display name for the charger |
| Connection sensor | Sensor showing `connected`/`charging`/`disconnected` |
| Charger switch | Switch to enable/disable charging |
| Charging current setpoint | Number entity for current setting (A) |
| Charging power sensor | Sensor for actual charging power (optional) |
| Number of phases | 1-phase or 3-phase (hardware) |

### Configuration per Car

| Setting | Description |
|---|---|
| Name | Display name for the car |
| SOC sensor | The car's battery sensor (optional) |
| Target SOC | Charging target in % (default 80%) |
| Number of phases (car's charger) | 1-phase, 2-phase, or 3-phase – the car's **built-in** charger, governs phase load |
| Phase | Starting phase the car charges on (relevant for 1- and 2-phase cars) |

---

## Electric Boiler – Phase Model and Temperature Control

The boiler has two separate circuits:

| Circuit | Operation | Phases | Typical power |
|---|---|---|---|
| Heat pump (compressor) | Normal house heating | **1-phase** (configurable, default L3) | 500–1,500 W |
| Heating element | Extra hot water | **2-phase** (the two remaining phases, default L1+L2) | 3,000–6,000 W |

The element phases are calculated automatically as the two phases *not* used by the compressor.

### Temperature Control for Extra Hot Water

A temperature sensor on the buffer tank is used to prevent unnecessary heating:

- **Max temp** (default 70°C): turns off extra hot water if the tank reaches this level
- **Min temp** (default 65°C): does not start extra hot water until the tank is below this level (even if everything else allows it)
- The temperature is shown in `sensor.sem_hot_water_temp`

### Minimum Runtime (anti-flicker)

To prevent the heating element from switching on/off every 30-second cycle, extra hot water is forced to stay ON for at least **5 minutes** (default, configurable) from the actual start time, even if the control logic wants to turn it off earlier.

---

## Legionella Disinfection

The boiler's built-in Legionella program is started every 5–9 days to heat the hot water to ≥ 65°C (configurable) and eliminate Legionella bacteria.

### How It Works

The system uses a **separate digital switch** to start the boiler's Legionella program:

- We turn the switch **ON** to start the program
- The boiler finishes the program and turns the switch **OFF** automatically when done
- If the switch is turned off prematurely, the cycle is aborted and the run is not counted as successful
- The run is confirmed via the temperature sensor – if the temperature does not reach the target value, the run is not registered as successful

### Start Priority Order

| Priority | Condition | Description |
|---|---|---|
| 1 | From the min day: the cheapest run window in the known prices (solar surplus valued at sell price, the rest at buy price) | Runs only if the window is ≤ 90 % of the average; waits for a sunnier day (Solcast day 3–7) if one is ≥ 10 % cheaper |
| 2 | Max day reached | Runs the best known window regardless of price, avoids the night 23:00–06:00 |

### Settings

| Setting | Default | Description |
|---|---|---|
| Enabled | Yes | Turn the feature on/off |
| Legionella switch | – | The boiler's digital program switch |
| Confirmation temp | 65°C | Temperature that confirms a successful run |
| Min interval | 5 days | Earliest day a run is considered |
| Max interval | 9 days | A run happens by the end of this day at the latest |
| Run time | 110 min | Length of the window the price is averaged over (the boiler controls the actual time) |

---

## Pricing

| | Formula |
|---|---|
| **Buy price** | `(spot price + grid fees + energy tax) × (1 + VAT)` |
| **Sell price** | `spot price + extra revenue (electricity certificates, etc.)` |

---

## Entities

### Sensors

| Entity | Description |
|---|---|
| `sensor.sem_buy_price` | Current buy price SEK/kWh |
| `sensor.sem_sell_price` | Current sell price SEK/kWh |
| `sensor.sem_spot_price` | Nord Pool spot price |
| `sensor.sem_battery_charge_power` | Battery charging setpoint (W) |
| `sensor.sem_battery_discharge_power` | Battery discharging setpoint (W) |
| `sensor.sem_phase_l1_load` | Calculated phase load L1 (W) |
| `sensor.sem_phase_l2_load` | Calculated phase load L2 (W) |
| `sensor.sem_phase_l3_load` | Calculated phase load L3 (W) |
| `sensor.sem_house_load` | House load W – Meter 4 direct or calculated |
| `sensor.sem_solar_surplus` | Solar surplus (W) |
| `sensor.sem_hot_water_temp` | Buffer tank temperature (°C) |
| `sensor.sem_decision_reason` | Text explanation of the latest decision |
| `sensor.sem_operating_mode` | Active operating mode |
| `sensor.sem_legionella_active` | `on` when the Legionella program is running |
| `sensor.sem_legionella_days_since` | Days since the last confirmed run |
| `sensor.sem_legionella_next_due` | Date of the next planned run |
| `sensor.sem_legionella_temp_confirmed` | `on` if temp is confirmed during an ongoing run |
| `sensor.sem_negative_slots_ahead` | Number of quarter-hours with negative sell price in the coming 8h |
| `sensor.sem_best_discharge_price` | Best (highest) buy price for discharging in the coming 12h, with timestamp as attribute |
| `sensor.sem_best_charge_price` | Lowest buy price for charging in the coming 12h, with timestamp as attribute |
| `sensor.sem_yesterday_consumption` | Yesterday's consumption excl. EV charging (kWh) – requires a configured sensor |
| `sensor.sem_solar_next_2h_kwh` | Expected solar energy next 2 h (kWh, Solcast median) |
| `sensor.sem_solar_next_4h_kwh` | Expected solar energy next 4 h (kWh, Solcast median) |
| `sensor.sem_solar_next_8h_kwh` | Expected solar energy next 8 h (kWh, Solcast median) |
| `sensor.sem_peak_solar_kw_next_8h` | Expected peak solar power within 8 h (kW) – attribute: `peak_solar_time` |
| `sensor.sem_hours_to_solar_peak` | Hours until solar peak within 8 h |
| `sensor.sem_wait_for_solar` | `on` when ≥ 2 kWh of solar is expected within 2 h and the buy price is above SEK 0.50/kWh (informational; does not steer the battery) |
| `sensor.sem_battery_accumulated_cost` | Accumulated cost (SEK) of energy currently in the battery – attributes: `solar_kwh_total`, `grid_kwh_total`, `average_price_sek_kwh`, `last_sell_price` |
| `sensor.sem_battery_average_price` | Average cost per kWh of energy currently in the battery (SEK/kWh) |
| `sensor.sem_daily_savings` | Savings today (SEK) compared with the same house without the battery – attributes: components, yesterday, last 30 days |

**Per charger** (replace `<charger>` with the charger's name in lowercase):

| Entity | Description |
|---|---|
| `sensor.sem_charger_<charger>_connected` | `on`/`off` – car physically connected |
| `sensor.sem_charger_<charger>_active_car` | Name of the selected car |
| `sensor.sem_charger_<charger>_current` | Charging current setpoint (A) |
| `sensor.sem_charger_<charger>_enabled` | Charging active `on`/`off` |

> `sensor.sem_phase_lX_load` is a **forecast**, not a measurement – it reflects the calculated phase load *after* the control decisions have been executed.

### Switches

| Entity | Function |
|---|---|
| `switch.sem_force_ev_charge_from_grid` | Force EV charging from the grid |
| `switch.sem_force_charge_battery_from_grid` | Force battery charging |

### Select

| Entity | Function |
|---|---|
| `select.sem_operating_mode` | Select operating mode: `auto` / `force_charge_ev` / `force_charge_battery` / `manual` |
| `select.sem_charger_<charger>_active_car` | Select which car is connected to the charger |

### Number (adjustable in real time)

| Entity | Function |
|---|---|
| `number.sem_battery_min_soc` | Battery min SOC % |
| `number.sem_battery_max_soc` | Battery max SOC % |

---

## Installation via HACS

### Integration
1. Go to HACS → Integrations → ⋮ → Custom repositories
2. Add `https://github.com/fjonson95/smart_energy_manager`, category: Integration
3. Install "Smart Energy Manager"
4. Restart Home Assistant
5. Settings → Integrations → Add → Smart Energy Manager

### Lovelace cards (charger card + energy plan card)
HACS's plugin category only tracks one downloadable file per repository, so both cards ship in a single bundle, `smart-energy-manager-cards.js`, which registers both `sem-charger-card` and `sem-energy-plan-card`.

1. Go to HACS → Frontend → ⋮ → Custom repositories
2. Add `https://github.com/fjonson95/smart_energy_manager`, category: Plugin — this is the same repository URL as the integration, added a second time under a different category
3. Install "Smart Energy Manager"
4. Settings → Dashboards → ⋮ → Resources → Add Resource → `/hacsfiles/smart_energy_manager/smart-energy-manager-cards.js`, type: JavaScript Module (HACS adds this automatically on recent Home Assistant versions)
5. Hard-reload the dashboard (Ctrl+Shift+R) and add either card as usual

Manual (non-HACS) install still works: copy `www/sem-charger-card.js` and `www/sem-energy-plan-card.js` to `/config/www/` separately and add each as its own resource.

---

## Configuration

### Dependencies
One of these Nord Pool integrations must be installed:
- **nordpool (HACS)** – `custom_components/nordpool`, provides `raw_today`/`raw_tomorrow` with 15-minute prices
- **Nord Pool (official)** – built-in HA integration (HA 2024.x+), requires `nordpool_type = official` and `nordpool_area` (e.g. `SE3`) in configuration

Optional but recommended:
- **solcast_solar** – solar forecast

### Configuration Flow

Configuration takes place in six steps:

**Step 1 – Grid & Pricing**
- Nord Pool sensor (required) – spot price sensor from the chosen integration
- Nord Pool integration type – `hacs` (default) or `official`
- Nord Pool price area – e.g. `SE3` (only used with `official`)
- Grid meter per phase (L1/L2/L3)
- Current sensors per phase (for phase protection)
- Max current per phase (default 20 A)
- Grid voltage (default 230 V)
- Grid fees, energy tax, VAT, sales compensation
- House load controller – point to Meter 4 for direct house load measurement (recommended)
- Grid meter unit – select `kW` if Meter 1 reports in kilowatts
- EV charger power unit – select `kW` if the charger reports in kilowatts
- Yesterday's consumption – optional sensor for `sensor.sem_yesterday_consumption`

**Step 2 – Solar Panels**
- Solar inverter total and per phase
- Solcast forecasts today/tomorrow

**Step 3 – Battery**
- SOC sensor, power sensor, charging and discharging entities
- Capacity (kWh) and max power (kW)
- Min/max SOC limits

**Step 4 – Electric Boiler / Heat Pump**
- Power sensor (Meter 5) – the compressor's on/off status is read from the power, no separate switch needed
- Switch for extra hot water (heating element)
- Compressor phase (1-phase, default L3) – element phases are calculated automatically
- Heating element rated power (kW)
- **Buffer tank temperature sensor** (optional)
- **Max temp for extra hot water** (default 70°C)
- **Min temp for extra hot water** (default 65°C)
- **Minimum runtime for extra hot water** (default 5 min) – prevents on/off flicker

**Step 5 – Legionella Disinfection**
- Enable/disable the feature
- **Legionella switch** (the boiler's digital program switch)
- **Confirmation temp** (default 65°C – the run is approved when the tank reaches this temp)
- Min/max interval in days (default 5/9)
- Run time in minutes (default 110)

**Step 6 – EV Charger**
- Add one or more chargers
- Per charger: name, connection sensor, switch, current setpoint entity, charger phase count (1-phase or 3-phase hardware)
- Per car on the charger: name, SOC sensor, SOC target, **the car's phase count** (1/2/3-phase built-in charger – governs phase load), phase (for 1- and 2-phase cars)
- Repeat for each charger

All settings can be edited afterwards via **Settings → Integrations → Smart Energy Manager → Configure**.

### Unit Notes

| Sensor | Unit in HA | Setting |
|---|---|---|
| Meter 1 (grid meter) | kW | Grid meter unit → **kW** |
| Meter 3 / SolInv_prod | W | (default W) |
| BatInv_in_out | W, pos=charging, neg=discharging | (default W) |
| Meter 4 (house load) | W | House load controller → Meter 4 |
| Meter 5 (boiler) | W | Boiler power sensor → Meter 5 |
| Car_charging (internal) | kW | EV charger power unit → **kW** |

---

## Logging

```yaml
logger:
  logs:
    custom_components.smart_energy_manager: debug
```

---

## Example: Dashboard (Lovelace)

```yaml
type: vertical-stack
cards:
  - type: entity
    entity: select.sem_operating_mode
    name: Operating mode

  - type: glance
    entities:
      - entity: sensor.sem_buy_price
        name: Buy SEK/kWh
      - entity: sensor.sem_sell_price
        name: Sell SEK/kWh
      - entity: sensor.sem_solar_surplus
        name: Solar surplus W
      - entity: sensor.sem_house_load
        name: House load W
      - entity: sensor.sem_hot_water_temp
        name: Hot water °C

  - type: gauge
    entity: sensor.sem_battery_charge_power
    name: Battery charging W
    max: 5000

  - type: entities
    title: Charger A
    entities:
      - entity: sensor.sem_charger_laddare_a_connected
        name: Connected
      - entity: select.sem_charger_laddare_a_active_car
        name: Selected car
      - entity: sensor.sem_charger_laddare_a_current
        name: Charging current A
      - entity: sensor.sem_charger_laddare_a_enabled
        name: Charging active

  - type: entities
    title: Legionella
    entities:
      - entity: sensor.sem_legionella_active
        name: In progress
      - entity: sensor.sem_legionella_temp_confirmed
        name: Temp confirmed
      - entity: sensor.sem_legionella_days_since
        name: Days since last
      - entity: sensor.sem_legionella_next_due
        name: Next run

  - type: entity
    entity: sensor.sem_decision_reason
    name: Latest decision
```
