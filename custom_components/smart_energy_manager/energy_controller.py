"""Core energy control logic for Smart Energy Manager."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional, TYPE_CHECKING
from datetime import datetime

from .price_scheduler import PriceSchedule
from .heat_planner import solar_compressor_boost_kw, should_dump_to_hot_water

if TYPE_CHECKING:
    from .energy_planner import DayPlan
from .const import (
    PHASES, DEFAULT_MAX_CURRENT, DEFAULT_GRID_VOLTAGE,
    MIN_EV_CURRENT, MAX_EV_CURRENT,
    MIN_SOLAR_FOR_EV_1PHASE, MIN_SOLAR_FOR_EV_3PHASE,
    NEGATIVE_PRICE_THRESHOLD,
    EV_PHASE_L1, NO_CAR_SELECTED,
    MODE_AUTO, MODE_FORCE_CHARGE_EV,
    MODE_FORCE_CHARGE_BATTERY, MODE_MANUAL,
    DEFAULT_HEAT_PUMP_PHASE, DEFAULT_HEAT_PUMP_PATRON_PHASES,
    DEFAULT_HEAT_PUMP_PATRON_POWER_KW,
    DEFAULT_MAX_EXPORT_W, DEFAULT_PHASE_CURRENT_MARGIN, BATTERY_CHARGE_RAMP_W_PER_S,
    DEFAULT_BOILER_PVMAXCOMP_MAX_KW,
    DHW_COMPRESSOR_MAX_TANK_TEMP_C, DHW_COMPRESSOR_POWER_KW,
    HEAT_PUMP_DHW_COP, DUMP_HARD_STOP_SURPLUS_RATIO,
)

_LOGGER = logging.getLogger(__name__)


def plan_surplus_charge_w(
    action: Optional[str], v_charge: Optional[float], sell: float,
    surplus_w: float, can_charge: bool, max_w: float,
) -> float:
    """Batteriets andel av ett verkligt solöverskott enligt planens kvart (B5.4.2).

    Samma regel i exekutorn och i _compute_loads, så att pannans soldriftstak och
    varmvattendumpen bara får det överskott batteriet faktiskt lämnar (steg 4:s
    gamla gissning skilde sig i 107 av 377 sommarkvartar). Laddande kvart tar
    allt, exportkvart inget, övriga lagrar när säljpriset är under planens
    V_charge. Utan plan (action None) tar batteriet allt.
    """
    if not can_charge or surplus_w <= 0.0:
        return 0.0
    if action is None or action in ("grid_charge", "solar_charge"):
        return min(surplus_w, max_w)
    if action == "export":
        return 0.0
    if surplus_w > 100.0 and v_charge is not None and sell < v_charge:
        return min(surplus_w, max_w)
    return 0.0


@dataclass
class PhaseLoad:
    L1: float = 0.0
    L2: float = 0.0
    L3: float = 0.0

    def max_phase(self) -> float:
        return max(self.L1, self.L2, self.L3)

    def as_dict(self) -> dict:
        return {"L1": self.L1, "L2": self.L2, "L3": self.L3}


# ── Laddare-dataklasser ────────────────────────────────────────────────────────

@dataclass
class CarConfig:
    """Konfiguration för en bil som kan använda en laddare."""
    name: str
    ev_soc: Optional[str] = None
    ev_soc_target: float = 80.0
    # Bilens inbyggda laddare: 1, 2 eller 3 faser
    car_phases: int = 1
    # Startfas – vid 1-fas: den enda fasen; vid 2-fas: första fasen (nästa fas = fas+1)
    phase: Optional[str] = EV_PHASE_L1
    # v1.0 steg 6: garanti-fallback utöver sol-opportunistisk laddning.
    # battery_capacity_kwh omvandlar ev_soc_target (%) till ett kWh-behov;
    # deadline_entity (input_datetime) säger när bilen måste vara klar.
    # 0.0/None = ingen deadline-schemaläggning för den här bilen (dagens
    # rent sol-opportunistiska beteende, oförändrat).
    battery_capacity_kwh: float = 0.0
    deadline_entity: Optional[str] = None


@dataclass
class ChargerConfig:
    """Statisk konfiguration för en EV-laddare."""
    name: str
    charger_switch: str
    charger_current: str
    connected_sensor: Optional[str] = None
    charger_power: Optional[str] = None
    phases: int = 1
    phase: Optional[str] = EV_PHASE_L1   # laddarhårdvarans fas (vid 1-fas)
    cars: list[CarConfig] = field(default_factory=list)


@dataclass
class ChargerState:
    """Körtidsstatus för en laddare."""
    config: ChargerConfig
    # Anslutningsstatus från sensor
    connected: bool = False
    # Namn på vald bil (NO_CAR_SELECTED = ingen vald ännu)
    active_car_name: str = NO_CAR_SELECTED
    # Faktisk laddström just nu
    current_a: float = 0.0
    # Faktisk effekt
    power_w: float = 0.0
    # SOC för aktiv bil (None om okänd)
    soc_pct: Optional[float] = None

    @property
    def active_car(self) -> Optional[CarConfig]:
        """Returnera CarConfig för vald bil, eller None om okänd."""
        if self.active_car_name == NO_CAR_SELECTED:
            return None
        for car in self.config.cars:
            if car.name == self.active_car_name:
                return car
        return None

    @property
    def soc_target(self) -> float:
        car = self.active_car
        return car.ev_soc_target if car else 80.0

    @property
    def effective_phases(self) -> list[str]:
        """
        Returnera lista av faser som bilen faktiskt laddar på.
        Bestäms av bilens inbyggda laddare (car_phases), inte laddarhårdvaran.
          1-fas bil: [car.phase]
          2-fas bil: [car.phase, nästa fas]   t.ex. L1 → [L1, L2]
          3-fas bil: [L1, L2, L3]
        """
        car = self.active_car
        car_phases = car.car_phases if car else 1
        start_phase = (car.phase if car and car.phase else self.config.phase) or "L1"

        if car_phases >= 3:
            return ["L1", "L2", "L3"]
        elif car_phases == 2:
            phase_order = ["L1", "L2", "L3"]
            idx = phase_order.index(start_phase) if start_phase in phase_order else 0
            return [phase_order[idx], phase_order[(idx + 1) % 3]]
        else:
            return [start_phase]

    @property
    def effective_phase(self) -> Optional[str]:
        """Bakåtkompatibilitet – returnerar första fasen eller None vid 3-fas."""
        phases = self.effective_phases
        return phases[0] if len(phases) == 1 else None

    @property
    def car_phases(self) -> int:
        """Antal faser bilens inbyggda laddare använder."""
        car = self.active_car
        return car.car_phases if car else 1


@dataclass
class ChargerDecision:
    """Styrningsbeslut för en laddare."""
    enable: bool = False
    current_a: float = 0.0
    reason: str = ""
    # True om laddaren är ansluten men ingen bil är vald → blockera + notifiera
    needs_car_selection: bool = False


# ── Övrig systemstat ──────────────────────────────────────────────────────────

@dataclass
class EnergyState:
    """Aktuellt tillstånd för hela energisystemet."""
    # Solar
    solar_power_w: float = 0.0
    solar_forecast_today_kwh: float = 0.0
    solar_forecast_tomorrow_kwh: float = 0.0

    # Batteri
    battery_soc_pct: float = 50.0
    battery_power_w: float = 0.0
    battery_capacity_kwh: float = 10.0
    battery_max_power_kw: float = 5.0

    # Ackumulerade AC-ur-/urladdningsräknare (kWh) – valfria, för
    # sem_battery_equivalent_cycles (v1.0 steg 1). None om ej konfigurerade.
    battery_ac_discharge_energy_kwh: Optional[float] = None
    battery_ac_charge_energy_kwh: Optional[float] = None

    # EV-laddare (ny modell)
    chargers: list[ChargerState] = field(default_factory=list)

    # Elpanna
    heat_pump_power_w: float = 0.0
    heat_pump_phase: str = DEFAULT_HEAT_PUMP_PHASE
    extra_hot_water_on: bool = False
    # Coordinatorns minimitid för Extra VV pågår – kontrollern och fasskyddet
    # ska räkna med att den är på, annars förutsäger fasskyddet en avstängning
    # som aldrig sker.
    extra_hot_water_locked_on: bool = False
    # Uppmätt värmepumpsström (A) per elnätsfas, t.ex. {"L1": 13.4, "L2": 0.2,
    # "L3": 13.4}. None = inga fasströmsensorer konfigurerade.
    heat_pump_phase_current_a: Optional[dict] = None
    heat_pump_patron_phases: list[str] = field(default_factory=lambda: list(DEFAULT_HEAT_PUMP_PATRON_PHASES))
    heat_pump_patron_power_kw: float = DEFAULT_HEAT_PUMP_PATRON_POWER_KW
    # v1.0 steg 7 punkt 5: pannans egna soldriftläges maxeffekt (number.boiler_pvmaxcomp-spannet).
    boiler_pvmaxcomp_max_kw: float = DEFAULT_BOILER_PVMAXCOMP_MAX_KW

    # Huslast
    house_load_w: float = 0.0

    # Glidande medel (några minuter, satt av coordinatorn) av house_load_w –
    # bara för kvällsmålets timmar-framåt-projektion i _compute_loads(), som annars
    # tar en enstaka kokplatta/dusch och antar att den pågår hela natten.
    # None (t.ex. i backtest) faller tillbaka på house_load_w.
    house_load_avg_w: Optional[float] = None

    # Varmvattentemperatur (ackumulatortank)
    hot_water_temp_c: Optional[float] = None      # None om sensor ej konfigurerad
    extra_hot_water_max_temp: float = 70.0        # stoppa extra varmvatten över detta (°C)
    extra_hot_water_min_temp: float = 65.0        # starta inte extra varmvatten förrän temp är under detta (°C)

    # Legionella
    legionella_active: bool = False
    # Sonnen underhållsladdar på egen hand och lyder inga börvärden.
    battery_care_active: bool = False
    # Planen har beställt en underhållsfulladdning: taket är 100 %, inte max-SOC.
    battery_full_charge: bool = False

    # Nät
    grid_power_l1: float = 0.0
    grid_power_l2: float = 0.0
    grid_power_l3: float = 0.0
    grid_current_l1: float = 0.0
    grid_current_l2: float = 0.0
    grid_current_l3: float = 0.0

    # Priser
    spot_price_sek_kwh: float = 0.0
    buy_price_sek_kwh: float = 0.0
    sell_price_sek_kwh: float = 0.0

    # Prisschema (kvartstimmar framåt från Nordpool)
    price_schedule: Optional[PriceSchedule] = None

    # Gårdagens förbrukning exkl. EV-laddning (kWh)
    yesterday_consumption_kwh: Optional[float] = None

    # 7-dygns rullande snitt av dygnsförbrukning, netto exkl. extra
    # varmvatten-energi (sol-/negativpris-styrd, se coordinator._get_rolling_consumption_kwh()).
    # None tills minst en dag hunnit rulla över sedan uppdateringen driftsattes.
    rolling_consumption_kwh: Optional[float] = None

    # Utomhustemperatur (°C) – aktuell mätning
    outdoor_temp_c: Optional[float] = None

    # Gårdagens dygnsmedeltemperatur (°C) – mer stabil indata för prognosen
    avg_temp_yesterday_c: Optional[float] = None

    # Sant om desinficering/legionella pågår just nu
    disinfecting_active: bool = False

    # Beräknad daglig förbrukning (kWh) från temperaturmodell
    # base_dhw + k * max(0, T_balance - avg_temp) [+ extra om disinfecting]
    predicted_daily_kwh: float = 0.0

    # Tidpunkt då sol förväntas täcka huslasten (beräknat från Solcast imorgon)
    solar_takeover_dt: Optional[datetime] = None

    # Aktuell planslot-action från planen ("export", "grid_charge", "cover_load", "idle", …)
    # Sätts av coordinator precis innan compute() anropas. None = ingen plan tillgänglig.
    plan_action: Optional[str] = None

    # DayPlan.export_floor_kwh – batterienergi som ska sparas till att solen tar över.
    # Sätts av coordinator precis innan compute() anropas. None = ingen plan tillgänglig.
    plan_export_floor_kwh: Optional[float] = None

    # DayPlan.marginal_value_charge_sek_kwh (V_charge) – v1.0 steg 7 punkt 6:
    # samma tröskel som avgör om batteriet laddas från solöverskott, återanvänd
    # av heat_planner.should_dump_to_hot_water(). None = ingen plan tillgänglig.
    plan_marginal_value_charge_sek_kwh: Optional[float] = None

    # Aktuell planslots ev_charge_w + vilken laddare den gäller – bilens enda
    # nätladdning (fas B5.2; "billig timme" C05 borttagen i B5.4.1). None = ingen
    # bil är schemalagd just nu (se coordinator._plan_ev_demand).
    plan_ev_charge_w: Optional[float] = None
    plan_ev_charger_name: Optional[str] = None

    # Driftläge
    operating_mode: str = MODE_AUTO

    # "Nu", satt av coordinator via homeassistant.util.dt.now() (HA:s konfigurerade
    # tidszon, inte containerns systemtid). None = fallback till datetime.now()
    # nedan – håller den här filen fri från HA-beroenden för standalone/backtest-bruk.
    now: Optional[datetime] = None

    # Solväxelriktarens märkeffekt (kW) – underlag för P4-2:s strypningssteg
    # (P4-1-kalibrerat: number.sg_power_limitation_setting räknas mot denna,
    # inte mot aktuell produktion). 0 = strypning ej konfigurerad/inaktiv.
    inverter_rated_kw: float = 0.0


@dataclass
class ControlDecision:
    """Styrningsbeslut för ett kontrollcykel."""
    battery_charge_power_w: float = 0.0
    battery_discharge_power_w: float = 0.0
    charger_decisions: list[ChargerDecision] = field(default_factory=list)
    extra_hot_water: bool = False
    # Stäng av Extra VV nu, även inom minimitiden (överskottet borta eller fasgräns).
    extra_hot_water_hard_stop: bool = False
    # Växelriktarens effektbegränsning i % av märkeffekt (P4-2 steg 5).
    # 100 = ostrypt/normal drift. Skrivs bara om en strypningsentitet är
    # konfigurerad (se coordinator._execute_decision).
    curtailment_pct: float = 100.0
    reason: str = ""
    phase_loads: PhaseLoad = field(default_factory=PhaseLoad)
    # Laddare som behöver bilval (för notifieringar)
    chargers_needing_selection: list[str] = field(default_factory=list)
    # Controllerens beräknade kvällsmål (SOC %) för plan-executor-sensor
    # v1.0 steg 7 punkt 5: tak för pannans egna soldriftläge (number.boiler_pvmaxcomp).
    # 0 = av/normalt (inget överskott kvar att ge kompressorn). Skrivs bara om en
    # entitet är konfigurerad (se coordinator._execute_decision).
    boiler_pvmaxcomp_kw: float = 0.0

    @property
    def any_ev_enabled(self) -> bool:
        return any(d.enable for d in self.charger_decisions)


class EnergyController:
    """
    Huvudstyrlogik för Smart Energy Manager.

    Fas-modell
    ──────────
    Sol-inverter:       3-fas, lika fördelat L1/L2/L3
    Batteri-inverter:   3-fas, lika fördelat L1/L2/L3
    1-fas laddare:      ström på bilens konfigurerade fas
    3-fas laddare:      lika ström på alla tre faser
    Värmepump:          1-fas (konfigurerbar)
    Elpatron:           2-fas (de två återstående faserna)

    Prioritet (autoläge)
    ────────────────────
    1. Täck huslast från sol
    2. Ladda anslutna bilar från solöverskott
    3. Ladda batteri från återstående överskott
    4. Extra varmvatten när batteri fullt och överskott kvar
    5. Ladda ur batteri för huslast (när köppris > tröskel)
    """

    def __init__(
        self,
        max_current_per_phase: float = DEFAULT_MAX_CURRENT,
        grid_voltage: float = DEFAULT_GRID_VOLTAGE,
        max_export_w: float = DEFAULT_MAX_EXPORT_W,
        battery_min_soc: float = 10.0,
        battery_max_soc: float = 95.0,
    ):
        self.max_current = max_current_per_phase
        self.max_current_effective = max(0.0, max_current_per_phase - DEFAULT_PHASE_CURRENT_MARGIN)
        self.voltage = grid_voltage
        self.max_phase_power = max_current_per_phase * grid_voltage
        self.max_export_w = max_export_w
        self.battery_min_soc = battery_min_soc
        self.battery_max_soc = battery_max_soc
        # v1.0: SEM:s eget senast skickade batterikommando (laddning-urladdning,
        # W). Används i _apply_phase_limits() istället för Sonnen-batteriets
        # egen statusåterläsning (state.battery_power_w), som uppdaterar
        # oregelbundet (30-180s, ej synkat med SEM:s 30s-cykel) - se
        # kommentaren i _apply_phase_limits() för hela resonemanget.
        self._last_battery_command_w: float = 0.0
        self._prev_battery_command_w: float = 0.0
        self._prev_actual_charge_w: float = 0.0
        self._last_phase_limit_at: Optional[datetime] = None

    # ── Publik ingångspunkt ───────────────────────────────────────────

    def compute(self, state: EnergyState) -> ControlDecision:
        n = len(state.chargers)
        decision = ControlDecision(
            charger_decisions=[ChargerDecision() for _ in range(n)]
        )

        if state.operating_mode == MODE_MANUAL:
            decision.reason = "Manual mode – no automatic control"
            return decision

        if state.operating_mode == MODE_FORCE_CHARGE_EV:
            return self._force_charge_ev(state)

        if state.operating_mode == MODE_FORCE_CHARGE_BATTERY:
            return self._force_charge_battery(state)

        return self._compute_loads(state)

    # ── Bilvalskontroll ───────────────────────────────────────────────

    def _check_car_selection(
        self, state: EnergyState, decision: ControlDecision
    ) -> None:
        """
        Markera laddare som är anslutna men saknar bilval.
        Dessa blockeras från laddning och läggs i chargers_needing_selection.
        """
        for i, (ch, dec) in enumerate(zip(state.chargers, decision.charger_decisions)):
            if ch.connected and ch.active_car_name == NO_CAR_SELECTED:
                dec.enable = False
                dec.current_a = 0.0
                dec.needs_car_selection = True
                dec.reason = f"{ch.config.name}: ansluten men ingen bil vald"
                decision.chargers_needing_selection.append(ch.config.name)

    # ── Auto-läge ─────────────────────────────────────────────────────

    def _compute_loads(self, state: EnergyState) -> ControlDecision:
        n = len(state.chargers)
        decision = ControlDecision(
            reason="Auto mode",
            charger_decisions=[ChargerDecision() for _ in range(n)],
        )

        solar_w = state.solar_power_w
        battery_soc = state.battery_soc_pct
        buy_price = state.buy_price_sek_kwh
        sell_price = state.sell_price_sek_kwh
        negative_price = sell_price < NEGATIVE_PRICE_THRESHOLD

        house_load_w = self._house_load(state)
        solar_surplus_w = max(0.0, solar_w - house_load_w)

        # Korrigera surplus via energibalans när nätet faktiskt exporterar:
        #   riktigt_överskott = nätexport + pågående_batteriladdning
        # Huslastsensorn kan överskatta (inkluderar laster direktförsörjda av sol-L3)
        # vilket gör solar−house för litet. Formeln gäller BARA vid aktiv export —
        # används den även vid nätimport skapas en feedback-loop som håller kvar
        # batteriladdningen trots att solöverskottet är borta.
        # Export som kommer ur batteriet är inget solöverskott: 11 nov 2026
        # exporterade plan B 8 kW med 0 W sol och billaddaren beordrades 16 A "sol".
        _grid_total_w = state.grid_power_l1 + state.grid_power_l2 + state.grid_power_l3
        _batt_charge_w = max(0.0, state.battery_power_w)
        _batt_discharge_w = max(0.0, -state.battery_power_w)
        _raw_export_w = max(0.0, -_grid_total_w)
        if _raw_export_w > 0:
            _effective_surplus_w = min(solar_w, _raw_export_w + _batt_charge_w - _batt_discharge_w)
            if _effective_surplus_w > solar_surplus_w:
                _LOGGER.debug(
                    "Nät-export surplus korrigering: %.0fW (export=%.0fW batt_charge=%.0fW) > beräknat %.0fW",
                    _effective_surplus_w, _raw_export_w, _batt_charge_w, solar_surplus_w,
                )
                solar_surplus_w = _effective_surplus_w

        _LOGGER.debug(
            "Auto: solar=%.0fW house=%.0fW surplus=%.0fW soc=%.0f%% buy=%.3f neg=%s",
            solar_w, house_load_w, solar_surplus_w, battery_soc, buy_price, negative_price,
        )

        # ── Proaktiv absorption: negativa priser väntar inom 2h ─────
        # Håller headroom i batteriet genom att sänka laddningstaket – men
        # fortsätter genom den vanliga logiken (självkonsumtion, EV,
        # varmvatten) istället för att stänga av allt i väntan på att priset
        # faktiskt blir negativt.
        ps = state.price_schedule
        had_negative_today = ps is not None and ps.negative_slots_passed_today > 0
        _charge_max_soc = self._max_soc(state)
        if ps and ps.should_absorb_proactively and not negative_price:
            decision.reason += f" | Headroom inför neg pris ({ps.negative_slots_ahead} slots inom 8h)"
            effective_max_soc = self.battery_max_soc - (ps.recommended_headroom * 100)
            if battery_soc > effective_max_soc:
                _charge_max_soc = effective_max_soc
                decision.reason += f" | Håller {ps.recommended_headroom*100:.0f}% headroom"

        # Negativt pris: kaskad batteri → varmvatten → bil → strypning, varje steg äter av resten. Se docs/decisions.md C01.
        if negative_price:
            remaining_w = max(0.0, solar_surplus_w)
            steps: list[str] = []

            if battery_soc < self._max_soc(state):
                charge_w = state.battery_max_power_kw * 1000
                decision.battery_charge_power_w = charge_w
                remaining_w = max(0.0, remaining_w - charge_w)
                steps.append(f"steg 1 batteri {charge_w:.0f}W")

            if remaining_w > 100 and self._can_start_extra_hot_water(state):
                decision.extra_hot_water = True
                remaining_w = max(0.0, remaining_w - self._hot_water_expected_load(state)[0])
                steps.append("steg 2 varmvatten")

            if remaining_w > 100:
                for i, ch in enumerate(state.chargers):
                    if remaining_w <= 100:
                        break
                    if not ch.connected or ch.active_car_name == NO_CAR_SELECTED:
                        continue
                    car = ch.active_car
                    if car and ch.soc_pct is not None and ch.soc_pct >= car.ev_soc_target:
                        continue
                    decision.charger_decisions[i] = ChargerDecision(
                        enable=True, current_a=MAX_EV_CURRENT,
                        reason="negativt pris – laddar bilen",
                    )
                    car_phases = car.car_phases if car else 1
                    remaining_w = max(0.0, remaining_w - self._charger_power(MAX_EV_CURRENT, car_phases))
                    steps.append(f"steg 4 bil {ch.config.name}")

            if remaining_w > 100 and state.inverter_rated_kw > 0:
                # Klämmer växelriktarens produktion ner till exakt det som
                # husets last + steg 1/2/4:s absorption faktiskt förbrukar –
                # allt därutöver skulle bara exporterats till minuspris.
                target_output_w = solar_w - remaining_w
                target_pct = target_output_w / (state.inverter_rated_kw * 1000.0) * 100.0
                decision.curtailment_pct = max(20.0, min(100.0, target_pct))
                steps.append(f"steg 5 strypning {decision.curtailment_pct:.0f}%")
            elif remaining_w > 100:
                steps.append("inget kvar att absorbera i (strypning ej konfigurerad)")

            decision.reason += (
                " | Negativt pris: " + ", ".join(steps) if steps else " | Negativt pris: inget att göra"
            )

            self._check_car_selection(state, decision)
            # update_memory=False: apply_battery_plan() körs alltid efteråt i
            # auto-läge (se dess docstring) och äger det slutgiltiga minnes-
            # skrivandet - annars stör det här preliminära anropet minnet innan
            # det slutgiltiga anropet hinner läsa föregående cykels värde.
            return self._apply_phase_limits(state, decision, update_memory=False)

        # ── Normal auto ───────────────────────────────────────────────
        remaining_surplus = solar_surplus_w
        batt_max_w = state.battery_max_power_kw * 1000.0
        can_charge = battery_soc < _charge_max_soc
        has_plan = state.plan_action is not None

        # Husbatteriet prioriteras före EV (CLAUDE.md prioritet #2). Planens andel
        # reserveras ur remaining_surplus INNAN EV-loopen – men bara om Sonnen
        # faktiskt absorberar (> 100 W); nära fullt throttlar den, och då får EV
        # överskottet.
        _battery_preempt_w = 0.0
        if decision.battery_discharge_power_w == 0.0 and max(0.0, state.battery_power_w) > 100:
            _battery_preempt_w = plan_surplus_charge_w(
                state.plan_action, state.plan_marginal_value_charge_sek_kwh, sell_price,
                remaining_surplus, can_charge, batt_max_w,
            )
            remaining_surplus = max(0.0, remaining_surplus - _battery_preempt_w)

        for i, ch in enumerate(state.chargers):
            if not ch.connected:
                continue
            if ch.active_car_name == NO_CAR_SELECTED:
                continue
            car = ch.active_car
            if car and ch.soc_pct is not None and ch.soc_pct >= car.ev_soc_target:
                decision.charger_decisions[i].reason = f"SOC mål nått ({ch.soc_pct:.0f}%)"
                continue

            min_surplus = MIN_SOLAR_FOR_EV_1PHASE if ch.car_phases == 1 else MIN_SOLAR_FOR_EV_3PHASE
            if remaining_surplus >= min_surplus:
                cur = self._surplus_to_current(remaining_surplus, ch.car_phases)
                if cur >= MIN_EV_CURRENT:
                    consumed = self._charger_power(cur, ch.car_phases)
                    decision.charger_decisions[i] = ChargerDecision(
                        enable=True, current_a=cur,
                        reason=f"solladdar {cur:.0f}A",
                    )
                    remaining_surplus = max(0.0, remaining_surplus - consumed)
                    decision.reason += f" | {ch.config.name} {cur:.0f}A sol"

        # Nätladdning UTÖVER solladdningen ovan, bara i kvartar planen schemalagt
        # (dp_planner.build_plan, billigaste kvartar före deadline) och bara om
        # solen inte redan laddar bilen den här cykeln. Rör inte remaining_surplus
        # - det här är en nätdragning, inte solöverskott.
        if state.plan_ev_charger_name and (state.plan_ev_charge_w or 0.0) > 0:
            for i, ch in enumerate(state.chargers):
                if ch.config.name != state.plan_ev_charger_name:
                    continue
                if decision.charger_decisions[i].enable:
                    break  # redan laddar på sol den här cykeln
                if not ch.connected or ch.active_car_name == NO_CAR_SELECTED:
                    break
                car = ch.active_car
                if car and ch.soc_pct is not None and ch.soc_pct >= car.ev_soc_target:
                    break
                cur = min(MAX_EV_CURRENT, max(MIN_EV_CURRENT, state.plan_ev_charge_w / (self.voltage * ch.car_phases)))
                decision.charger_decisions[i] = ChargerDecision(
                    enable=True, current_a=cur,
                    reason=f"plan {cur:.0f}A",
                )
                decision.reason += f" | {ch.config.name} {cur:.0f}A plan"
                break

        # Återlägg reserverad batterikapacitet – EV-loopen körde på reducerat överskott;
        # det reserverade beloppet plus ev. EV-rest utgör nu vad batteriet kan ta.
        remaining_surplus += _battery_preempt_w
        battery_take_w = plan_surplus_charge_w(
            state.plan_action, state.plan_marginal_value_charge_sek_kwh, sell_price,
            remaining_surplus, can_charge, batt_max_w,
        )
        if battery_take_w > 0.0:
            decision.battery_charge_power_w = battery_take_w
            remaining_surplus -= battery_take_w
            if not has_plan:
                decision.reason += f" | Batteri laddar {battery_take_w:.0f}W (ingen plan)"

        # v1.0 steg 7 punkt 5: pannans egna soldriftläge – sätt bara ett TAK
        # (number.boiler_pvmaxcomp) av det överskott som blir kvar EFTER hus/EV/
        # batteri, pannan reglerar kompressorn inom det själv. Samma
        # remaining_surplus som når fram till varmvatten-prioriteten nedan –
        # se heat_planner.solar_compressor_boost_kw()s docstring.
        decision.boiler_pvmaxcomp_kw = solar_compressor_boost_kw(
            remaining_surplus, max_comp_power_kw=state.boiler_pvmaxcomp_max_kw
        )

        # Extra VV är en PÅ/AV-brytare och pannan väljer själv kompressor eller
        # patron (se _hot_water_expected_load). Överskottet måste täcka HELA
        # den lasten, och värmen måste vara värd mer än säljpriset. Pågående
        # dumps egen last finns redan i huslasten och räknas tillbaka – annars
        # ser varje cykel "inget överskott" och dumpen växlar av/på med
        # minimitiden som takt (14 okt 2026: 13 starter på 3 h). Se docs/decisions.md C04.
        hw_draw = self._hot_water_draw_w(state) if state.extra_hot_water_on else {}
        hw_own_w = sum(hw_draw.values())
        if state.extra_hot_water_on and hw_own_w > 100:
            hw_required_w = hw_own_w
            patron_phases = state.heat_pump_patron_phases or DEFAULT_HEAT_PUMP_PATRON_PHASES
            hw_is_patron = sum(hw_draw.get(p, 0.0) for p in patron_phases) > hw_draw.get(state.heat_pump_phase, 0.0)
        else:
            hw_required_w, _, hw_is_patron = self._hot_water_expected_load(state)
        # Ett underskott får inte klämmas till 0 här – då ser en dump på nätel
        # ut att täckas av sin egen återlagda last.
        base_surplus_w = solar_surplus_w if solar_w > house_load_w else solar_w - house_load_w
        consumed_by_ev_and_battery_w = max(0.0, solar_surplus_w - remaining_surplus)
        surplus_for_dump_w = base_surplus_w - consumed_by_ev_and_battery_w + hw_own_w
        surplus_covers_dump = surplus_for_dump_w >= hw_required_w
        heat_value = self._dump_heat_value_sek_kwh(state, hw_is_patron)
        dump_profitable = sell_price < 0 or (heat_value is not None and sell_price < heat_value)

        dump_to_hot_water = (
            surplus_covers_dump
            and dump_profitable
            and state.plan_marginal_value_charge_sek_kwh is not None
            and should_dump_to_hot_water(
                state.plan_marginal_value_charge_sek_kwh, sell_price,
                state.hot_water_temp_c, state.extra_hot_water_min_temp,
            )
        )
        battery_full_dump = surplus_covers_dump and dump_profitable and battery_soc >= self.battery_max_soc
        # negative_slots_passed_today är sann resten av dygnet efter en negativ
        # kvart; utan överskottskravet startar patronen på nätel i kvällstoppen.
        after_negative_dump = had_negative_today and surplus_covers_dump and dump_profitable
        varmvatten_ok = battery_full_dump or after_negative_dump or dump_to_hot_water
        if (
            state.extra_hot_water_on and not varmvatten_ok
            and surplus_for_dump_w < DUMP_HARD_STOP_SURPLUS_RATIO * hw_required_w
        ):
            decision.extra_hot_water_hard_stop = True
            decision.reason += (
                f" | Extra varmvatten avbryts (överskott {surplus_for_dump_w:.0f}W "
                f"< {DUMP_HARD_STOP_SURPLUS_RATIO:.0%} av {hw_required_w:.0f}W)"
            )
        elif state.extra_hot_water_locked_on and not varmvatten_ok and self._can_start_extra_hot_water(state):
            decision.extra_hot_water = True
            decision.reason += " | Extra varmvatten låst PÅ (minimitid)"
        elif varmvatten_ok and self._can_start_extra_hot_water(state):
            decision.extra_hot_water = True
            temp_str = f", tank {state.hot_water_temp_c:.0f}°C" if state.hot_water_temp_c is not None else ""
            if after_negative_dump and not battery_full_dump:
                trigger = "passerat neg pris"
            elif not battery_full_dump:
                trigger = "V_charge<sälj, dumpar överskott"
            else:
                trigger = "batteri fullt"
            source = "patron" if hw_is_patron else "kompressor"
            decision.reason += (
                f" | Extra varmvatten ({trigger}, {source} {hw_required_w:.0f}W"
                f", värme {heat_value:.2f} > sälj {sell_price:.2f} kr{temp_str})"
                if heat_value is not None else
                f" | Extra varmvatten ({trigger}, {source} {hw_required_w:.0f}W{temp_str})"
            )

        # Utan plan: täck husets underskott ur batteriet. Med plan ersätter
        # exekutorn batteridelen (apply_battery_plan), så texten skrivs bara här.
        if (state.plan_action != "export" and decision.battery_charge_power_w == 0.0
                and solar_w < house_load_w and battery_soc > self.battery_min_soc):
            decision.battery_discharge_power_w = min(batt_max_w, house_load_w - solar_w)
            if not has_plan:
                decision.reason += f" | Egenförbrukning {decision.battery_discharge_power_w:.0f}W (ingen plan)"

        if battery_soc <= self.battery_min_soc:
            decision.battery_discharge_power_w = 0
            decision.reason += " | Batteri vid min SOC"

        if decision.battery_charge_power_w > 0 and decision.battery_discharge_power_w > 0:
            _LOGGER.warning(
                "Konflikt: charge=%.0fW och discharge=%.0fW satta samtidigt – ignorerar discharge. Orsak: %s",
                decision.battery_charge_power_w, decision.battery_discharge_power_w, decision.reason,
            )
            decision.battery_discharge_power_w = 0.0

        self._check_car_selection(state, decision)
        # update_memory=False: se kommentaren vid negativt-pris-grenens anrop ovan.
        return self._apply_phase_limits(state, decision, update_memory=False)

    # ── Force-lägen ───────────────────────────────────────────────────

    def _force_charge_ev(self, state: EnergyState) -> ControlDecision:
        n = len(state.chargers)
        decision = ControlDecision(
            reason="Force charge EVs from grid",
            charger_decisions=[
                ChargerDecision(
                    enable=ch.connected and ch.active_car_name != NO_CAR_SELECTED,
                    current_a=MAX_EV_CURRENT,
                    reason="forced",
                )
                for ch in state.chargers
            ],
        )
        # Tvångsladdning av bilen ska inte stoppa batteriet från att fånga
        # kvarvarande solöverskott – annars går det till export istället
        # för att lagras (upptäckt live: hela överskottet gick till nätet
        # medan bilen tvångsladdades).
        house_load_w = self._house_load(state)
        ev_forced_w = sum(
            self._charger_power(dec.current_a, ch.car_phases)
            for ch, dec in zip(state.chargers, decision.charger_decisions)
            if dec.enable
        )
        remaining_surplus = max(0.0, state.solar_power_w - house_load_w - ev_forced_w)
        if remaining_surplus > 100 and state.battery_soc_pct < self.battery_max_soc:
            decision.battery_charge_power_w = min(state.battery_max_power_kw * 1000, remaining_surplus)
            decision.reason += f" | Batteri fångar resterande sol {decision.battery_charge_power_w:.0f}W"
        self._check_car_selection(state, decision)
        return self._apply_phase_limits(state, decision)

    def _force_charge_battery(self, state: EnergyState) -> ControlDecision:
        n = len(state.chargers)
        decision = ControlDecision(
            reason="Force charge battery from grid",
            charger_decisions=[ChargerDecision() for _ in range(n)],
        )
        if state.battery_soc_pct < self.battery_max_soc:
            decision.battery_charge_power_w = state.battery_max_power_kw * 1000

        # Tvångsladdning av batteriet ska inte stoppa bilen från att ladda på
        # kvarvarande solöverskott (spegelbild av samma bugg i _force_charge_ev).
        house_load_w = self._house_load(state)
        remaining_surplus = max(0.0, state.solar_power_w - house_load_w - decision.battery_charge_power_w)
        for i, ch in enumerate(state.chargers):
            if not ch.connected or ch.active_car_name == NO_CAR_SELECTED:
                continue
            min_surplus = MIN_SOLAR_FOR_EV_1PHASE if ch.car_phases == 1 else MIN_SOLAR_FOR_EV_3PHASE
            if remaining_surplus >= min_surplus:
                cur = self._surplus_to_current(remaining_surplus, ch.car_phases)
                if cur >= MIN_EV_CURRENT:
                    decision.charger_decisions[i] = ChargerDecision(
                        enable=True, current_a=cur, reason="solladdar under batteriets tvångsladdning",
                    )
                    remaining_surplus -= self._charger_power(cur, ch.car_phases)

        self._check_car_selection(state, decision)
        return self._apply_phase_limits(state, decision)

    # ── Plan-executor (P2-5) ────────────────────────────────────────────

    def _execute_dp_slot(self, decision, slot, plan, state, surplus_w, ev_total_w,
                         house_def_w, batt_max_w, ev_reason) -> None:
        """Planens kvart klämd mot fysiken (fas B5.3, HANDOFF.md 4.6).

        Planen har redan vägt pris mot lagrat värde. Det verkliga överskottet/
        underskottet styr riktningen; hur mycket överskott batteriet tar avgör
        plan_surplus_charge_w(), samma regel som _compute_loads använder."""
        buy = state.buy_price_sek_kwh
        sell = state.sell_price_sek_kwh
        v_charge = plan.marginal_value_charge_sek_kwh
        can_charge = state.battery_soc_pct < self._max_soc(state)
        can_discharge = state.battery_soc_pct > self.battery_min_soc
        act = slot.action
        batt_surplus_w = plan_surplus_charge_w(
            act, v_charge, sell, max(0.0, surplus_w - ev_total_w), can_charge, batt_max_w,
        )

        if act == "grid_charge":
            if can_charge:
                decision.battery_charge_power_w = min(max(0.0, slot.target_power_w) + batt_surplus_w, batt_max_w)
            what = "nätladdar"
        elif act == "solar_charge":
            # v0.9.78: nätdelen bara när köpet är billigare än det lagrade värdet.
            cheap = buy <= v_charge
            grid_part_w = max(0.0, slot.grid_charge_w) if cheap and can_charge else 0.0
            decision.battery_charge_power_w = min(batt_surplus_w + grid_part_w, batt_max_w)
            if (decision.battery_charge_power_w == 0.0 and house_def_w > 0.0 and can_discharge
                    and not (slot.hold_battery and cheap)):
                decision.battery_discharge_power_w = min(house_def_w, batt_max_w)
                what = "verkligt underskott → egenförbrukning"
            elif batt_surplus_w == 0.0 and grid_part_w > 0.0:
                what = "verkligt underskott → laddar nätdelen"
            else:
                what = "solladdar"
        elif act == "export":
            if can_discharge:
                decision.battery_discharge_power_w = min(abs(slot.target_power_w) + house_def_w, batt_max_w)
            what = "exporterar"
        elif surplus_w > 100:
            if sell < v_charge:
                decision.battery_charge_power_w = batt_surplus_w
                what = f"verkligt solöverskott lagras (sälj {sell:.2f} < V {v_charge:.2f})"
            else:
                what = f"verkligt solöverskott säljs (sälj {sell:.2f} ≥ V {v_charge:.2f})"
        elif slot.hold_battery:
            what = "håller batteriet"
        else:
            if can_discharge:
                decision.battery_discharge_power_w = min(house_def_w, batt_max_w)
            what = "egenförbrukning"

        power_w = decision.battery_charge_power_w - decision.battery_discharge_power_w
        decision.reason = f"{ev_reason} | Plan {act}: {what} {power_w:+.0f}W | {slot.reason}"

    def apply_battery_plan(
        self,
        day_plan: Optional["DayPlan"],
        operating_mode: str,
        state: EnergyState,
        decision: ControlDecision,
        now: datetime,
        solar_surplus_w: float,
    ) -> ControlDecision:
        """Enda skrivställe för batteriets börvärden när en plan finns.

        Ersätter compute()s preliminära batteridel med planens kvart klämd mot
        realtid (_execute_dp_slot) och kör om fasskyddet eftersom börvärdena
        precis ändrats. Delad mellan coordinator.py och backtest-simulatorn
        (testdata/backtest.py), så att backtesten speglar driften.
        """
        if operating_mode == MODE_AUTO and state.battery_care_active:
            decision.battery_charge_power_w = 0.0
            decision.battery_discharge_power_w = 0.0
            decision.reason = f"{decision.reason} | Sonnen underhållsladdar – batteriet styrs inte"
            return self._apply_phase_limits(state, decision)

        if not day_plan or operating_mode != MODE_AUTO:
            return decision

        if state.sell_price_sek_kwh < NEGATIVE_PRICE_THRESHOLD:
            # Trappans beslut får inte skrivas över av planen; fasminnet skrivs här på varje returväg. Se docs/decisions.md C06.
            self._last_battery_command_w = decision.battery_charge_power_w - decision.battery_discharge_power_w
            return decision

        now_slot = day_plan.slot_at(now)
        if not now_slot:
            # Samma resonemang som negativt-pris-grenen ovan.
            self._last_battery_command_w = decision.battery_charge_power_w - decision.battery_discharge_power_w
            return decision

        ev_total_w = sum(ch.power_w for ch in state.chargers)
        batt_max_w = state.battery_max_power_kw * 1000.0
        house_def_w = max(0.0, state.house_load_w - state.solar_power_w)

        # compute()s reason (EV/varmvatten/fasskydd) behålls som prefix.
        ev_reason = decision.reason
        decision.battery_charge_power_w = 0.0
        decision.battery_discharge_power_w = 0.0
        self._execute_dp_slot(decision, now_slot, day_plan, state, solar_surplus_w,
                              ev_total_w, house_def_w, batt_max_w, ev_reason)

        decision = self._apply_phase_limits(state, decision)

        _LOGGER.info(
            "Plan-executor kl %s: action=%s chg=%.0fW dis=%.0fW",
            now.strftime("%H:%M"), now_slot.action,
            decision.battery_charge_power_w, decision.battery_discharge_power_w,
        )
        return decision

    # ── Fasbegränsning ────────────────────────────────────────────────

    def _apply_phase_limits(
        self, state: EnergyState, decision: ControlDecision, update_memory: bool = True,
    ) -> ControlDecision:
        # Baslast från uppmätt fasström; effekt/spänning missar tomgångsström (2026-09-11). Se docs/decisions.md C08.
        loads: dict[str, float] = {}
        for ph, power_w, current_a in (
            ("L1", state.grid_power_l1, state.grid_current_l1),
            ("L2", state.grid_power_l2, state.grid_current_l2),
            ("L3", state.grid_power_l3, state.grid_current_l3),
        ):
            if current_a > 0.0:
                sign = 1.0 if power_w >= 0.0 else -1.0
                loads[ph] = sign * current_a * self.voltage
            else:
                loads[ph] = power_w
        # Varning bara vid verklig överlast: uppmätt ström över den KONFIGURERADE
        # gränsen. Regleringen siktar på max − marginal, så 15,1 A mot 15 A är
        # normal drift (18 nov 2026: 38 varningar med L2 i snitt 15,0–15,2 A).
        measured_a = {ph: abs(w) / self.voltage for ph, w in loads.items()}

        # Sonnen kan stå på 0 W fast kommandot är flera kW (egna tapp, 1 dec 2026).
        # Fasberäkningen nedan utgår från kommandot (C09) och skulle då lägga hela
        # glappet ovanpå. Ökningen räknas därför från det lägsta av kommandot och
        # Sonnens egen återläsning; den släpande sensorn kan bara bromsa, aldrig
        # höja. Första anropet efter start saknar tidsbas och begränsas inte.
        actual_charge_w = max(0.0, state.battery_power_w)
        # Varnas bara på övergången laddar → 0 W: återläsningen släpar 30–180 s, så
        # "0 W trots kommando" ensamt är normalt de första cyklerna efter start.
        # Nära max-SOC slutar Sonnen själv ta emot laddning (19 dec 2026: ~30 varningar
        # på 2 h vid 95–96 % mot max 99) – det är inget tapp.
        if (self._last_battery_command_w > 1000.0 and self._prev_battery_command_w > 1000.0
                and self._prev_actual_charge_w > 1000.0 and actual_charge_w < 50.0
                and state.battery_soc_pct < self.battery_max_soc - 5.0
                and update_memory):
            _LOGGER.warning(
                "Sonnen tappade laddningen: %.0f W → %.0f W trots kommando %.0f W",
                self._prev_actual_charge_w, state.battery_power_w, self._last_battery_command_w,
            )
        if (decision.battery_charge_power_w > 0.0 and self._last_phase_limit_at is not None
                and state.now is not None):
            elapsed_s = max(0.0, (state.now - self._last_phase_limit_at).total_seconds())
            ramp_ref_w = min(max(0.0, self._last_battery_command_w), actual_charge_w)
            max_charge_w = ramp_ref_w + BATTERY_CHARGE_RAMP_W_PER_S * elapsed_s
            if decision.battery_charge_power_w > max_charge_w:
                _LOGGER.debug(
                    "Laddrampen: %.0f W → %.0f W (kommando %.0f W, Sonnen %.0f W, %.0f s)",
                    decision.battery_charge_power_w, max_charge_w,
                    self._last_battery_command_w, actual_charge_w, elapsed_s,
                )
                decision.battery_charge_power_w = max_charge_w

        # Baslinje = SEM:s eget senaste kommando, inte Sonnens fördröjda sensor (pendling 2026-09-14). Se docs/decisions.md C09.
        current_batt_per_phase = self._last_battery_command_w / 3.0  # positiv=laddning, negativ=urladdning
        new_batt_per_phase = (
            decision.battery_charge_power_w - decision.battery_discharge_power_w
        ) / 3.0
        for ph in PHASES:
            loads[ph] += new_batt_per_phase - current_batt_per_phase

        # EV: ta bort nuvarande laddning (ingår i elmätarvärdet), lägg till beslutets laddning.
        # Fasbelastningen bestäms av BILENS inbyggda laddare (car_phases),
        # inte laddarhårdvarans fasantal.
        ev_phase_loads: list[dict[str, float]] = []
        for i, (ch, dec) in enumerate(zip(state.chargers, decision.charger_decisions)):
            ph_load_new: dict[str, float] = {p: 0.0 for p in PHASES}
            if dec.enable and dec.current_a > 0:
                active_phases = ch.effective_phases  # [L1], [L1,L2] eller [L1,L2,L3]
                per_phase_w = dec.current_a * self.voltage
                for ph in active_phases:
                    ph_load_new[ph] = per_phase_w

            # Dra bort nuvarande EV-effekt (ingår redan i elmätarvärdet)
            if ch.power_w > 0:
                active_phases = ch.effective_phases
                current_ev_per_phase = ch.power_w / len(active_phases)
                for ph in active_phases:
                    loads[ph] -= current_ev_per_phase

            # Lägg till beslutets EV-effekt
            for ph in PHASES:
                loads[ph] += ph_load_new[ph]

            ev_phase_loads.append(ph_load_new)

        # Extra VV: bara ändringen räknas. Vid start den last pannan väntas välja
        # (kompressor eller patron), vid stopp bara det som faktiskt körs – att
        # dra bort patronen från L1/L3 när kompressorn går på L2 gav falsk
        # "export" och strypt urladdning (24 okt 2026). hw_contrib = det som
        # försvinner om Extra VV stängs av nu.
        hw_contrib: dict[str, float] = {p: 0.0 for p in PHASES}
        if decision.extra_hot_water and not state.extra_hot_water_on:
            hw_load_w, hw_phases, _ = self._hot_water_expected_load(state)
            for ph in hw_phases:
                hw_contrib[ph] = hw_load_w / len(hw_phases)
                loads[ph] += hw_contrib[ph]
        elif decision.extra_hot_water and state.extra_hot_water_on:
            hw_contrib.update(self._hot_water_draw_w(state))
        elif not decision.extra_hot_water and state.extra_hot_water_on:
            for ph, w in self._hot_water_draw_w(state).items():
                loads[ph] -= w

        # Reduktionspass (max 4) – båda riktningar. Marginal mot den konfigurerade
        # fasgränsen eftersom regleringen är trög (30s cykel + Sonnens egen fördröjning).
        for iteration in range(4):
            any_violation = False
            for ph in PHASES:
                phase_current = loads[ph] / self.voltage
                if abs(phase_current) <= self.max_current_effective:
                    continue
                any_violation = True

                if phase_current < 0:
                    # Exportriktning – enda kontrollerbara källan är batteriurladdning
                    # (solproduktionen styr vi inte).
                    over_w = (abs(phase_current) - self.max_current_effective) * self.voltage
                    _LOGGER.log(
                        logging.WARNING if iteration == 0 and measured_a[ph] > self.max_current else logging.DEBUG,
                        "Pass %d: fas %s export – uppmätt %.1fA, med beslutet %.1fA (gräns %.1fA, reglerar mot %.1fA)",
                        iteration, ph, measured_a[ph], abs(phase_current), self.max_current, self.max_current_effective,
                    )
                    if decision.battery_discharge_power_w > 0:
                        reduce_w_total = min(over_w * 3, decision.battery_discharge_power_w)
                        decision.battery_discharge_power_w -= reduce_w_total
                        for p in PHASES:
                            loads[p] += reduce_w_total / 3.0
                    continue

                over_w = (phase_current - self.max_current_effective) * self.voltage

                _LOGGER.log(
                    logging.WARNING if iteration == 0 and measured_a[ph] > self.max_current else logging.DEBUG,
                    "Pass %d: fas %s import – uppmätt %.1fA, med beslutet %.1fA (gräns %.1fA, reglerar mot %.1fA)",
                    iteration, ph, measured_a[ph], phase_current, self.max_current, self.max_current_effective,
                )

                # Prio 1: EV (lägst prio sist)
                for i in range(len(state.chargers) - 1, -1, -1):
                    if over_w <= 0:
                        break
                    ch = state.chargers[i]
                    dec = decision.charger_decisions[i]
                    if not dec.enable:
                        continue

                    active_phases = ch.effective_phases  # [L1], [L1,L2] eller [L1,L2,L3]

                    # Påverkar denna laddare den överbelastade fasen?
                    if ph not in active_phases:
                        continue

                    max_reduce_a = dec.current_a - MIN_EV_CURRENT
                    if max_reduce_a <= 0:
                        # Stäng av laddaren helt
                        dec.enable = False
                        dec.current_a = 0
                        for p in active_phases:
                            loads[p] -= ev_phase_loads[i][p]
                            ev_phase_loads[i][p] = 0
                    else:
                        # Minska strömmen – påverkar alla bilens aktiva faser lika
                        reduce_a = min(max_reduce_a, over_w / self.voltage)
                        dec.current_a -= reduce_a
                        for p in active_phases:
                            delta = reduce_a * self.voltage
                            loads[p] -= delta
                            ev_phase_loads[i][p] -= delta
                    over_w = max(0, (loads[ph] / self.voltage - self.max_current_effective) * self.voltage)

                # Prio 2: batteriladdning
                if over_w > 0 and decision.battery_charge_power_w > 0:
                    reduce_w_total = min(over_w * 3, decision.battery_charge_power_w)
                    decision.battery_charge_power_w -= reduce_w_total
                    for p in PHASES:
                        loads[p] -= reduce_w_total / 3.0
                    over_w = max(0, (loads[ph] / self.voltage - self.max_current_effective) * self.voltage)

                # Prio 3: Extra VV, om den belastar den överbelastade fasen
                if over_w > 0 and decision.extra_hot_water and hw_contrib.get(ph, 0.0) > 0.0:
                    for pp, w in hw_contrib.items():
                        loads[pp] -= w
                    hw_contrib = {p: 0.0 for p in PHASES}
                    decision.extra_hot_water = False
                    decision.extra_hot_water_hard_stop = True
                    _LOGGER.warning("Stänger av extra varmvatten pga fasgräns på %s", ph)

            if not any_violation:
                break

        for ph in PHASES:
            remaining_a = abs(loads[ph]) / self.voltage
            if remaining_a > self.max_current_effective + 0.05:
                _LOGGER.log(
                    logging.WARNING if remaining_a > self.max_current else logging.DEBUG,
                    "Fas %s över reglergränsen efter fasskyddet: %.1fA (gräns %.1fA, reglerar mot %.1fA) – inget mer att strypa",
                    ph, remaining_a, self.max_current, self.max_current_effective,
                )

        # Separat exporttak – växelriktarens AC-exportgräns är en annan begränsning
        # än fasströmmen. Klämmer bara batteriurladdningen, aldrig solproduktionen
        # (den styr vi inte).
        max_batt_export_w = max(0.0, self.max_export_w - state.solar_power_w)
        if decision.battery_discharge_power_w > max_batt_export_w:
            _LOGGER.debug(
                "Exporttak: urladdning %.0fW → %.0fW (sol %.0fW, tak %.0fW)",
                decision.battery_discharge_power_w, max_batt_export_w,
                state.solar_power_w, self.max_export_w,
            )
            decision.battery_discharge_power_w = max_batt_export_w

        decision.phase_loads = PhaseLoad(
            L1=loads.get("L1", 0.0),
            L2=loads.get("L2", 0.0),
            L3=loads.get("L3", 0.0),
        )
        # Minnet uppdateras bara av cykelns slutgiltiga anrop (pendling 2026-09-14). Se docs/decisions.md C10.
        if update_memory:
            self._prev_battery_command_w = self._last_battery_command_w
            self._last_battery_command_w = decision.battery_charge_power_w - decision.battery_discharge_power_w
            self._prev_actual_charge_w = actual_charge_w
            if state.now is not None:
                self._last_phase_limit_at = state.now
        return decision

    # ── Hjälpare ──────────────────────────────────────────────────────

    def _max_soc(self, state: EnergyState) -> float:
        return 100.0 if state.battery_full_charge else self.battery_max_soc

    def _house_load(self, state: EnergyState) -> float:
        if state.house_load_w > 0:
            return state.house_load_w
        return max(0.0, (
            state.grid_power_l1 + state.grid_power_l2 + state.grid_power_l3
            + state.solar_power_w
            + max(0, -state.battery_power_w)
            - max(0, state.battery_power_w)
        ))


    def _hot_water_expected_load(self, state) -> tuple[float, list[str], bool]:
        """(effekt W, faser, är_patron) för Extra VV om det startas nu.

        Pannan tar kompressorn när tanken är svalare än
        DHW_COMPRESSOR_MAX_TANK_TEMP_C och annars patronen. Okänd tanktemperatur
        räknas som patron – den större lasten, säkrare för fasskyddet."""
        temp = state.hot_water_temp_c
        if temp is not None and temp < DHW_COMPRESSOR_MAX_TANK_TEMP_C:
            return DHW_COMPRESSOR_POWER_KW * 1000.0, [state.heat_pump_phase], False
        phases = list(state.heat_pump_patron_phases or DEFAULT_HEAT_PUMP_PATRON_PHASES)
        return state.heat_pump_patron_power_kw * 1000.0, phases, True

    def _hot_water_draw_w(self, state) -> dict[str, float]:
        """Vad värmepumpen drar per fas medan Extra VV är på: uppmätt om
        fasströmmar finns, annars den förväntade lasten."""
        if state.heat_pump_phase_current_a:
            return {
                ph: max(0.0, a) * self.voltage
                for ph, a in state.heat_pump_phase_current_a.items() if ph in PHASES
            }
        load_w, phases, _ = self._hot_water_expected_load(state)
        return {ph: load_w / len(phases) for ph in phases}

    def _dump_heat_value_sek_kwh(self, state, is_patron: bool) -> Optional[float]:
        """Värdet av en kWh el lagrad som varmvatten: värmen hade annars gjorts
        senare av kompressorn, till snittköppriset de kommande 24 h. Patronen
        ger 1 kWh värme per kWh el, kompressorn ~HEAT_PUMP_DHW_COP."""
        ps = state.price_schedule
        if not ps or not ps.slots:
            return None
        now = state.now or datetime.now().astimezone()
        future = [s.buy_sek for s in ps.slots if s.end > now][:96]
        if not future:
            return None
        mean_buy = sum(future) / len(future)
        return mean_buy / HEAT_PUMP_DHW_COP if is_patron else mean_buy

    def _can_start_extra_hot_water(self, state) -> bool:
        """Returnera True om extra varmvatten är tillåtet baserat på temperatur.

        Två gränser:
          min_temp: starta inte om tanken redan är varm (> min_temp)
          max_temp: stäng av om tanken är för het (> max_temp)
        """
        if state.hot_water_temp_c is None:
            return True  # Ingen sensor konfigurerad – tillåt alltid
        temp = state.hot_water_temp_c
        if temp >= state.extra_hot_water_max_temp:
            return False   # För varmt – stäng av
        if temp >= state.extra_hot_water_min_temp:
            return False   # Redan tillräckligt varmt – vänta
        return True

    def _surplus_to_current(self, surplus_w: float, phases: int) -> float:
        """Beräkna laddström från solöverskott baserat på antal faser.

        Returnerar 0 om överskottet inte räcker till minimiströmmen,
        så att anroparens `cur >= MIN_EV_CURRENT`-kontroll är meningsfull.
        """
        current = round(surplus_w / (self.voltage * phases))
        if current < MIN_EV_CURRENT:
            return 0.0
        return float(min(MAX_EV_CURRENT, current))

    def _charger_power(self, current_a: float, phases: int) -> float:
        """Total effekt för en laddare vid given ström och fasantal."""
        return current_a * self.voltage * phases

    def calculate_buy_price(self, spot: float, grid_fees: float, energy_tax: float, vat: float) -> float:
        return (spot + grid_fees + energy_tax) * (1 + vat)

    def calculate_sell_price(self, spot: float, extra_revenue: float) -> float:
        return spot + extra_revenue
