"""Batteriplan med dynamisk programmering över 48 h (fas B, HANDOFF.md 6B).

Löser hela horisonten på en gång: för varje kvart och lagrad energinivå väljs
den batterieffekt som minimerar nätkostnaden från och med nu, givet kända
priser, Solcast p50 och lastprognosen. Ersätter V-heuristiken (regel 1–4,
merit-order, öronmärkning), vars köp- och urladdningsbeslut inte löstes
tillsammans (HANDOFF.md 4.1–4.4).

Ensam planerare sedan fas B5.4.1 (V-planeraren borttagen). Ren logik utan
HA-beroenden.

Batterimodell (docs/decisions.md B1): η delas lika på laddning/urladdning,
konstant maxeffekt inom min–max SOC, cykelkostnad per urladdad kWh. Energin
diskretiseras i _STEP_KWH; en åtgärd flyttar ett helt antal steg per kvart.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Optional

import numpy as np

from .const import DP_LOAD_BALANCE_TEMP_C, DP_LOAD_K_KWH_DD
from .energy_planner import DayPlan, PlannedSlot, _PLAN_HORIZON_H

_STEP_KWH = 0.1
_FULL_CHARGE_PENALTY = 10.0   # kr per saknad kWh, över alla verkliga elpriser

# Planen får vara högst så här gammal innan exekutorn släpper den och
# styrningen faller tillbaka på kontrollerns regler utan plan. Den byggs var 15:e min; en
# kvart extra täcker en missad ombyggnad.
_PLAN_GRACE = timedelta(minutes=15)


def plan_if_fresh(plan: Optional[DayPlan], now: datetime) -> Optional[DayPlan]:
    """Planen exekutorn följer, eller None om den saknas eller är för gammal."""
    if plan is not None and now < plan.valid_until + _PLAN_GRACE:
        return plan
    return None


def calibrated_daily_levels(
    history: list[dict],
    today: date,
    forecast_mean_temp_by_date: Optional[dict] = None,
    days_ahead: int = 2,
) -> Optional[dict]:
    """Dygnsnivå (kWh) för idag och days_ahead dygn framåt.

    history: avslutade dygn, äldst först, med net_kwh och (valfritt)
    mean_temp_c. Nivå = snittet av de senaste 7 dygnens net_kwh +
    k × (graddagar för dygnet − snittgraddagar för de dygn som har
    temperatur). Dygnets temperatur tas ur prognosen, annars senast kända
    dygnsmedel (persistens – i backtesten lika bra som perfekt temperatur).
    """
    recent = [h for h in history[-7:] if h.get("net_kwh") is not None]
    if not recent:
        return None
    base = sum(float(h["net_kwh"]) for h in recent) / len(recent)
    temps = [float(h["mean_temp_c"]) for h in recent if h.get("mean_temp_c") is not None]

    def dd(temp_c: float) -> float:
        return max(0.0, DP_LOAD_BALANCE_TEMP_C - temp_c)

    forecast = forecast_mean_temp_by_date or {}
    out = {}
    for offset in range(days_ahead + 1):
        d = today + timedelta(days=offset)
        if not temps:
            out[d] = base
            continue
        dd_mean = sum(dd(t) for t in temps) / len(temps)
        temp_c = forecast.get(d, temps[-1])
        out[d] = max(0.0, base + DP_LOAD_K_KWH_DD * (dd(temp_c) - dd_mean))
    return out
# Prisskillnader under detta (kr/kWh) räknas som lika – annars väljer DP:n
# slumpmässiga små laddningar/urladdningar mellan nästan identiska kvartar.
_TIE_EPS = 1e-6


class DPPlanner:
    def __init__(
        self,
        battery_min_soc: float = 10.0,
        battery_max_soc: float = 95.0,
        eta_roundtrip: float = 0.87,
        cycle_cost_sek_kwh: float = 0.10,
        reserve_margin_kwh: float = 0.0,
        terminal_mode: str = "mean24",
        protect_unpublished: float = 1.0,
    ):
        """Standardvärden beslutade i B3 (docs/decisions.md): reserv 0 kWh över
        min-SOC (Sonnen stannar själv vid 8 %), cykelkostnad 0,10 kr/kWh.

        terminal_mode: "mean24" = kvarvarande energi till snittköp sista
        24 h; "repeat" = sista 24 h:s priser, sol och last upprepas ett dygn
        till innan snittvärdet sätts (syntetiskt tredje dygn)."""
        self.battery_min_soc = battery_min_soc
        self.battery_max_soc = battery_max_soc
        self.eta_roundtrip = eta_roundtrip
        self.cycle_cost_sek_kwh = cycle_cost_sek_kwh
        self.reserve_margin_kwh = reserve_margin_kwh
        self.terminal_mode = terminal_mode
        # 0 stänger av skyddet före prispubliceringen (P05) – för backtestens
        # jämförelse; float eftersom backtestens --dp läser tal.
        self.protect_unpublished = bool(protect_unpublished)

    def build_plan(self, *, ev_demand: Optional[dict] = None, **kwargs) -> DayPlan:
        """Batteriplanen plus bilens nätladdning (fas B5.2).

        ev_demand: {"energy_kwh", "deadline", "power_kw", "phases"} eller None.
        Bilen läggs i de billigaste kvartarna före deadline där batteriet inte
        laddar (som V:s P16). Räcker de inte tar bilen även batteriets
        laddkvartar och planen byggs om med bilen som fasbelastning – annars
        planerar DP laddning som fasskyddet stryper (15 nov 2026: Amina 8 A på
        L1, 11 kWh av planerad nattladdning ströps). Bilen ligger bara i
        fasgränsen, inte i energibalansen: exekutorn laddar aldrig ur till bilen.
        """
        plan = self._build_battery_plan(**kwargs)
        if not ev_demand or ev_demand.get("energy_kwh", 0.0) <= 0.01 or ev_demand.get("power_kw", 0.0) <= 0.01:
            return plan
        now = kwargs["now"]
        now_a = now if now.tzinfo else now.astimezone()
        ps = kwargs.get("ps")
        buy_by_start = {s.start: s.buy_sek for s in (ps.slots if ps else [])}
        deadline = ev_demand.get("deadline") or plan.valid_until
        power_kw = float(ev_demand["power_kw"])
        cands = [p for p in plan.slots if p.start < deadline and p.end > now_a]
        free = [p for p in cands if p.target_power_w <= 0]
        busy = [p for p in cands if p.target_power_w > 0]

        def allocate(pool, remaining):
            out = {}
            for p in sorted(pool, key=lambda p: (buy_by_start.get(p.start, float("inf")), p.start)):
                if remaining <= 0.01:
                    break
                h = (p.end - max(p.start, now_a)).total_seconds() / 3600.0
                if h <= 0:
                    continue
                kwh = min(power_kw * h, remaining)
                out[p.start] = (p.end, kwh / h)
                remaining -= kwh
            return out, remaining

        sched, remaining = allocate(free, float(ev_demand["energy_kwh"]))
        if remaining > 0.01 and busy:
            extra, remaining = allocate(busy, remaining)
            sched.update(extra)
            phases = tuple(ev_demand.get("phases") or ("L1",))
            cap_loads = [(start, end, kw, phases) for start, (end, kw) in sched.items()]
            plan = self._build_battery_plan(**kwargs, cap_only_loads=cap_loads)
        for p in plan.slots:
            if p.start in sched:
                p.ev_charge_w = sched[p.start][1] * 1000.0
        ev_kwh = sum(kw * (end - max(start, now_a)).total_seconds() / 3600.0 for start, (end, kw) in sched.items())
        plan.notes += f" | bil {ev_kwh:.1f}kWh i {len(sched)} kvartar"
        return plan

    def _build_battery_plan(
        self,
        now: datetime,
        battery_soc_pct: float,
        battery_capacity_kwh: float,
        battery_max_power_kw: float,
        ps,
        predicted_daily_kwh: float,
        solar_forecast_tomorrow_kwh: float = 0.0,
        solar_takeover_dt: Optional[datetime] = None,
        house_load_w: float = 0.0,
        pv_production_ratio: float = 1.0,
        yesterday_consumption_kwh: Optional[float] = None,
        house_load_avg_w: Optional[float] = None,
        rolling_consumption_kwh: Optional[float] = None,
        load_shape_p50: Optional[list] = None,
        daily_load_kwh_by_date: Optional[dict] = None,
        load_kw_by_start: Optional[dict] = None,
        known_loads: Optional[list] = None,
        cap_only_loads: Optional[list] = None,
        phase_limit_a: Optional[float] = None,
        grid_voltage: float = 230.0,
        solar_factor_by_date: Optional[dict] = None,
        full_charge_by: Optional[datetime] = None,
        **_unused,
    ) -> DayPlan:
        """load_kw_by_start: {slot-start: kW} som ersätter lastmodellen –
        bara för backtestens orakelkörning (perfekt lastprognos).

        known_loads: [(start, slut, kW, faser)] – schemalagda laster som
        lastmodellen inte ser (Legionella: ~6 kW på patronfaserna). Läggs på
        lasten och fasbelastningen för de kvartar de överlappar.

        phase_limit_a: effektiv fasgräns (A, efter marginal). Laddeffekten per
        kvart begränsas till det minsta utrymmet på någon fas: grundlasten
        (last − sol) antas jämnt fördelad, kända laster på sina faser. Utan den
        planerade DP 7,9 kW laddning rakt igenom Legionellans patron (26 okt
        2026) som exekutorns fasskydd sedan ströp – planen räknade med kvartar
        som inte gick att använda.

        solar_factor_by_date: {datum: faktor} för dygn med snötäckta paneler
        (solar_snow.solar_factors) – Solcasts sol × faktor.

        full_charge_by: batteriet ska vara på 100 % då (underhållsfulladdning,
        battery_care). Taket höjs från max-SOC och brist vid tidpunkten kostar
        _FULL_CHARGE_PENALTY, så DP väljer själv de billigaste kvartarna före."""
        now_a = now if now.tzinfo else now.astimezone()
        horizon_end = now_a + timedelta(hours=_PLAN_HORIZON_H)
        cap = battery_capacity_kwh
        e_min = cap * self.battery_min_soc / 100.0
        e_max = cap * (100.0 if full_charge_by else self.battery_max_soc) / 100.0
        e_now = min(max(cap * battery_soc_pct / 100.0, e_min), e_max)
        reserve_kwh = min(e_max, e_min + self.reserve_margin_kwh)

        floor_kwh = rolling_consumption_kwh or yesterday_consumption_kwh or 0.0
        eff_daily = max(predicted_daily_kwh, floor_kwh)
        projection_w = house_load_avg_w if house_load_avg_w is not None else house_load_w
        hourly_load_kw = max(eff_daily / 24.0, projection_w / 1000.0, 0.5)

        def level_on(dt: datetime) -> float:
            if daily_load_kwh_by_date:
                # Nivån per dygn är redan en kalibrerad prognos (7 dygns snitt +
                # temperaturdelta, docs/decisions.md B3); golvet max(gårdag, 7 d)
                # låg i snitt 3 kWh/dygn för högt och läggs inte ovanpå.
                level = daily_load_kwh_by_date.get(dt.astimezone().date())
                if level is not None:
                    return level
            return eff_daily

        def load_kw_at(dt: datetime) -> float:
            if load_kw_by_start is not None:
                key = dt.replace(minute=dt.minute - dt.minute % 15, second=0, microsecond=0)
                if key in load_kw_by_start:
                    return load_kw_by_start[key]
            if load_shape_p50 is not None:
                frac = load_shape_p50[dt.astimezone().hour]
                if frac is not None:
                    return level_on(dt) * frac
            return max(level_on(dt) / 24.0, hourly_load_kw)

        slots = [s for s in (ps.slots if ps else []) if s.end > now_a and s.start < horizon_end]
        if not slots:
            return DayPlan(
                generated_at=now_a, valid_until=now_a + timedelta(minutes=15),
                evening_target_soc_pct=reserve_kwh / cap * 100.0, export_floor_kwh=reserve_kwh,
                total_exportable_kwh=max(0.0, e_now - reserve_kwh), expected_revenue_sek=0.0,
                solar_takeover_dt=solar_takeover_dt, hourly_load_kw=hourly_load_kw,
                pv_production_ratio=pv_production_ratio, notes="DP: inga prisslots tillgängliga",
            )

        n = len(slots)
        hours = np.empty(n)
        net = np.empty(n)    # last − sol (kWh), positiv = underskott
        buy = np.empty(n)
        sell = np.empty(n)
        charge_cap_kw = np.full(n, float(battery_max_power_kw))
        phase_kw = phase_limit_a * grid_voltage / 1000.0 if phase_limit_a else None
        for t, s in enumerate(slots):
            start = max(s.start, now_a)
            h = max(1e-6, (s.end - start).total_seconds() / 3600.0)
            frac = h / max(1e-6, (s.end - s.start).total_seconds() / 3600.0)
            extra_ph = {"L1": 0.0, "L2": 0.0, "L3": 0.0}
            for k_start, k_end, k_kw, k_phases in (known_loads or ()):
                overlap_h = (min(s.end, k_end) - max(start, k_start)).total_seconds() / 3600.0
                if overlap_h <= 0 or not k_phases:
                    continue
                for ph in k_phases:
                    extra_ph[ph] = extra_ph.get(ph, 0.0) + k_kw / len(k_phases) * overlap_h / h
            cap_ph = dict(extra_ph)
            for k_start, k_end, k_kw, k_phases in (cap_only_loads or ()):
                overlap_h = (min(s.end, k_end) - max(start, k_start)).total_seconds() / 3600.0
                if overlap_h <= 0 or not k_phases:
                    continue
                for ph in k_phases:
                    cap_ph[ph] = cap_ph.get(ph, 0.0) + k_kw / len(k_phases) * overlap_h / h
            load_kw = load_kw_at(start)
            solar_kw = s.solar_kwh * frac / h
            if solar_factor_by_date:
                solar_kw *= solar_factor_by_date.get(s.start.astimezone().date(), 1.0)
            hours[t] = h
            net[t] = (load_kw + sum(extra_ph.values()) - solar_kw) * h
            buy[t] = s.buy_sek
            sell[t] = s.sell_sek
            if phase_kw is not None:
                base_ph = (load_kw - solar_kw) / 3.0
                room = min(phase_kw - base_ph - cap_ph.get(ph, 0.0) for ph in ("L1", "L2", "L3"))
                charge_cap_kw[t] = min(charge_cap_kw[t], max(0.0, 3.0 * room))

        n_real = n
        if self.terminal_mode == "repeat":
            tail_idx = [t for t, s in enumerate(slots) if s.start >= slots[-1].end - timedelta(hours=24)]
            hours = np.concatenate([hours, hours[tail_idx]])
            net = np.concatenate([net, net[tail_idx]])
            charge_cap_kw = np.concatenate([charge_cap_kw, charge_cap_kw[tail_idx]])
            buy = np.concatenate([buy, buy[tail_idx]])
            sell = np.concatenate([sell, sell[tail_idx]])
            n = len(hours)

        eta_leg = math.sqrt(self.eta_roundtrip)
        n_states = int(round((e_max - e_min) / _STEP_KWH)) + 1
        energies = e_min + np.arange(n_states) * _STEP_KWH
        i_reserve = int(math.ceil((reserve_kwh - e_min) / _STEP_KWH - 1e-9))
        i_now = int(round((e_now - e_min) / _STEP_KWH))

        # Slutvärde: energi kvar vid horisontens slut ersätter köp senare, till
        # snittköppriset de sista 24 h. Saknas morgondagens priser (horisonten
        # slutar vid midnatt) värderas energin upp till morgondagens väntade
        # underskott till dagens högsta köppris – samma skydd som V-planerarens
        # golv före prispubliceringen (docs/decisions.md P05).
        tail = [b for b, s in zip(buy[:n_real], slots) if s.start >= slots[-1].end - timedelta(hours=24)]
        ref_buy = float(np.mean(tail)) if tail else float(np.mean(buy))
        terminal = (energies - e_min) * ref_buy * eta_leg
        tomorrow_start = (now_a + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        protected_now_kwh = 0.0
        protect_price = 0.0
        if self.protect_unpublished and not any(s.start >= tomorrow_start for s in slots):
            tomorrow_need = max(0.0, level_on(tomorrow_start + timedelta(hours=12)) - solar_forecast_tomorrow_kwh)
            floor_e = min(e_max, e_min + tomorrow_need)
            protected = np.minimum(energies, floor_e) - e_min
            protect_price = float(np.max(buy))
            terminal += np.maximum(0.0, protected) * (protect_price - ref_buy) * eta_leg
            protected_now_kwh = max(0.0, min(e_now, floor_e) - e_min)
        cost_to_go = -terminal

        state_idx = np.arange(n_states)[:, None]
        policy = np.zeros((n, n_states), dtype=np.int16)
        values_t0 = None
        t_full = None
        if full_charge_by is not None:
            t_full = next((t for t, s in enumerate(slots) if s.end >= full_charge_by), None)
        for t in range(n - 1, -1, -1):
            if t == t_full:
                cost_to_go = cost_to_go + (energies[-1] - energies) * _FULL_CHARGE_PENALTY
            h = hours[t]
            k_up = int(math.floor(charge_cap_kw[t] * h * eta_leg / _STEP_KWH + 1e-9))
            k_dn = int(math.floor(battery_max_power_kw * h / eta_leg / _STEP_KWH + 1e-9))
            ks = np.arange(-k_dn, k_up + 1)
            ac = np.where(ks > 0, ks * _STEP_KWH / eta_leg, ks * _STEP_KWH * eta_leg)  # kWh från nätets sida
            grid = net[t] + ac
            step_cost = (np.where(grid > 0, grid * buy[t], grid * sell[t])
                         + np.where(ac < 0, -ac * self.cycle_cost_sek_kwh, 0.0))
            nxt = state_idx + ks[None, :]
            valid = (nxt >= 0) & (nxt < n_states)
            # Under reserven får batteriet bara laddas, aldrig tömmas vidare.
            valid &= ~((ks[None, :] < 0) & (nxt < i_reserve))
            total = step_cost[None, :] + cost_to_go[np.clip(nxt, 0, n_states - 1)]
            total = np.where(valid, total, np.inf)
            # Vid lika kostnad: välj den åtgärd som rör batteriet minst.
            total = total + _TIE_EPS * np.abs(ks)[None, :]
            best = np.argmin(total, axis=1)
            policy[t] = ks[best]
            cost_to_go = total[np.arange(n_states), best] - _TIE_EPS * np.abs(ks[best])
            if t == 0:
                values_t0 = cost_to_go

        # Marginalvärde vid nuvarande nivå (kr per lagrad kWh) – för kortet och
        # varmvattendumpen, som jämför V_charge (per AC-kWh in) med säljpriset.
        i_lo, i_hi = max(0, i_now - 1), min(n_states - 1, i_now + 1)
        v_stored = float((values_t0[i_lo] - values_t0[i_hi]) / max(_STEP_KWH, (i_hi - i_lo) * _STEP_KWH))

        planned: list[PlannedSlot] = []
        slot_buy: list[float] = []
        i = i_now
        exported_kwh = 0.0
        revenue = 0.0
        for t, s in enumerate(slots):
            k = int(policy[t][i])
            grid_part_w = 0.0
            h = hours[t]
            ac = k * _STEP_KWH / eta_leg if k > 0 else k * _STEP_KWH * eta_leg
            power_w = ac / h * 1000.0
            deficit = net[t]
            soc_pct = energies[i] / cap * 100.0
            if k > 0:
                # Ett energisteg (0,1 kWh) är ofta större än ett litet solöverskott;
                # kommer minst hälften ur solen är det solladdning, inte nätköp
                # (12 nov 2026: 434 W "nätladdning" 10:30 med 2 kW sol, köp 2,90 kr).
                solar_share = min(ac, max(0.0, -deficit)) / ac
                action = "solar_charge" if solar_share >= 0.5 else "grid_charge"
                grid_part_w = power_w * (1.0 - solar_share)
                reason = (f"DP: laddar {power_w:.0f}W, {solar_share * 100:.0f} % sol "
                          f"(köp {buy[t]:.2f}, sälj {sell[t]:.2f} kr)" if solar_share > 0 else
                          f"DP: laddar {power_w:.0f}W (köp {buy[t]:.2f}, sälj {sell[t]:.2f} kr)")
            elif k < 0:
                battery_export = max(0.0, -ac - max(deficit, 0.0))
                # Exekutorns export laddar ur |målvärde| + husets underskott, så
                # målvärdet är bara exportdelen. Ett överskott mindre än ett
                # energisteg är avrundning, inte en exportaffär.
                if battery_export > _STEP_KWH * eta_leg:
                    action = "export"
                    power_w = -battery_export / h * 1000.0
                    exported_kwh += battery_export
                    revenue += battery_export * sell[t]
                    reason = (f"DP: säljer {-power_w:.0f}W ur batteriet + täcker huset "
                              f"(sälj {sell[t]:.2f}, köp {buy[t]:.2f} kr)")
                else:
                    action = "cover_load"
                    reason = f"DP: laddar ur {-power_w:.0f}W (köp {buy[t]:.2f}, sälj {sell[t]:.2f} kr)"
            else:
                action = "idle"
                reason = (f"DP: håller batteriet, köper {deficit / h * 1000:.0f}W ({buy[t]:.2f} kr)"
                          if deficit > 0.01 else f"DP: vilar (sälj {sell[t]:.2f} kr)")
            planned.append(PlannedSlot(
                # float(): numpy-tal i slots gav np.float64 i sensorattributen och planloggen.
                start=s.start, end=s.end, action=action, target_power_w=float(power_w),
                battery_soc_est_pct=round(float(soc_pct), 1), reason=reason,
                # Laddslots håller också batteriet: när solen sviker ska exekutorn
                # köpa nätdelen, inte ladda ur (15 nov 2026 12:00–12:30, köp 1,55 kr).
                hold_battery=(k == 0 and deficit > 0.01) or k > 0,
                grid_charge_w=float(grid_part_w),
            ))
            slot_buy.append(float(buy[t]))
            i = min(max(i + k, 0), n_states - 1)

        notes = (f"DP: SOC {battery_soc_pct:.0f}% → {energies[i] / cap * 100:.0f}% | "
                 f"V={v_stored:.2f}kr/kWh lagrad | slutvärde {ref_buy * eta_leg:.2f}kr/kWh | "
                 f"reserv {reserve_kwh:.1f}kWh | export {exported_kwh:.1f}kWh")
        if solar_factor_by_date:
            days = ", ".join(f"{d:%d/%m} ×{f:.2f}" for d, f in sorted(solar_factor_by_date.items()))
            notes += f" | snö på panelerna: sol {days}"
        summary = plan_summary(planned, slot_buy, now_a, v_stored, protected_now_kwh, protect_price,
                               at_min=e_now <= reserve_kwh + _STEP_KWH)
        if full_charge_by:
            summary = (f"Underhållsfulladdning, fullt senast {full_charge_by.astimezone():%d/%m %H:%M}. "
                       + summary)
            notes += " | underhållsfulladdning"
        return DayPlan(
            generated_at=now_a,
            valid_until=now_a + timedelta(minutes=15),
            evening_target_soc_pct=reserve_kwh / cap * 100.0,
            export_floor_kwh=reserve_kwh,
            total_exportable_kwh=exported_kwh,
            expected_revenue_sek=revenue,
            solar_takeover_dt=solar_takeover_dt,
            hourly_load_kw=hourly_load_kw,
            pv_production_ratio=pv_production_ratio,
            marginal_value_sek_kwh=v_stored,
            marginal_value_charge_sek_kwh=v_stored * eta_leg,
            slots=planned,
            notes=notes,
            summary=summary,
            full_charge_by=full_charge_by,
            protected_kwh=protected_now_kwh,
            protect_price_sek=protect_price,
        )


_DISCHARGE = ("cover_load", "export")


def _windows(planned, slot_buy, actions):
    """Sammanhängande kvartar med någon av åtgärderna: [(första, sista, köppriser, kWh)]."""
    out = []
    for s, b in zip(planned, slot_buy):
        if s.action not in actions:
            continue
        kwh = abs(s.target_power_w) / 1000.0 * (s.end - s.start).total_seconds() / 3600.0
        if out and out[-1][1].end == s.start:
            first, _, prices, total = out[-1]
            out[-1] = (first, s, prices + [b], total + kwh)
        else:
            out.append((s, s, [b], kwh))
    return out


def plan_summary(planned, slot_buy, now, v_stored, protected_kwh, protect_price, at_min=False) -> str:
    """En–två meningar om vad planen gör härnäst och varför batteriet hålls."""
    if not planned:
        return "Ingen plan"

    def when(dt):
        prefix = "" if dt.astimezone().date() == now.astimezone().date() else "i morgon "
        return f"{prefix}{dt.astimezone():%H:%M}"

    def span(w):
        first, last, prices, kwh = w
        lo, hi = min(prices), max(prices)
        price = f"{lo:.2f} kr" if hi - lo < 0.01 else f"{lo:.2f}–{hi:.2f} kr"
        return f"{when(first.start)}–{last.end.astimezone():%H:%M} ({kwh:.1f} kWh, köp {price})"

    parts = []
    dis = _windows(planned, slot_buy, _DISCHARGE)
    chg = _windows(planned, slot_buy, ("grid_charge",))
    if dis:
        more = f" och {len(dis) - 1} fönster till" if len(dis) > 1 else ""
        parts.append(f"Laddar ur {span(dis[0])}{more}")
    if chg:
        parts.append(f"Nätladdar {span(chg[0])}")
    if protected_kwh > 0.05 and protect_price > 0:
        parts.append(f"Morgondagens priser saknas – {protected_kwh:.0f} kWh sparas till "
                     f"dagens högsta köppris {protect_price:.2f} kr tills de publiceras (~13)")
    elif not dis:
        if at_min:
            parts.append("Batteriet är på reserven – huset köper från nätet")
        else:
            peak = max(range(len(slot_buy)), key=slot_buy.__getitem__)
            parts.append(f"Håller batteriet: lagrad energi är värd {v_stored:.2f} kr/kWh, "
                         f"köppriset är högst {slot_buy[peak]:.2f} kr ({when(planned[peak].start)})")
    return ". ".join(parts) + "."
