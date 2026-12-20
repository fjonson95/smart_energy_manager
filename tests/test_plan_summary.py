"""Planens sammanfattning i klartext (20 dec 2026).

09:30 visade planeringskortet ett helt dygn "idle" med batteriet på 98 % och
köppris 2,9–3,36 kr. Skälet – morgondagens priser saknades, så hela batteriet
värderades till dagens högsta köppris (P05) – syntes ingenstans.
"""
from datetime import datetime, timedelta, timezone

from custom_components.smart_energy_manager.dp_planner import DPPlanner, plan_summary
from custom_components.smart_energy_manager.energy_planner import PlannedSlot
from custom_components.smart_energy_manager.price_scheduler import PriceSchedule, PriceSlot

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 20, 9, 30, tzinfo=TZ)


def _buy_20_dec(t):
    # Köppriset 20 dec: ~2,9 kr på förmiddagen, 3,2–3,36 kr 15–20, 2,8–3,0 kr sent.
    h = t.hour + t.minute / 60
    if h < 12:
        return 2.92
    if h < 15:
        return 3.05
    if h < 20:
        return 3.33
    return 2.95


def _schedule(hours, buy_at):
    slots = []
    for q in range(int(hours * 4)):
        start = NOW + timedelta(minutes=15 * q)
        b = buy_at(start)
        slots.append(PriceSlot(start=start, end=start + timedelta(minutes=15), spot_sek=b / 1.25 - 0.749,
                               buy_sek=b, sell_sek=b / 1.25 - 0.749 + 0.065))
    return PriceSchedule(slots=slots)


def _plan(ps):
    return DPPlanner(battery_min_soc=8, battery_max_soc=99).build_plan(
        now=NOW, battery_soc_pct=98, battery_capacity_kwh=30.69, battery_max_power_kw=8,
        ps=ps, predicted_daily_kwh=42.7, house_load_w=2800,
    )


def test_without_tomorrow_prices_the_hold_is_explained():
    plan = _plan(_schedule(14.5, _buy_20_dec))
    assert not any(s.action in ("cover_load", "export") for s in plan.slots)
    assert plan.protected_kwh > 25
    assert abs(plan.protect_price_sek - 3.33) < 1e-6
    assert "Morgondagens priser saknas" in plan.summary
    assert "3.33 kr" in plan.summary


def test_with_cheap_tomorrow_the_evening_discharge_is_named():
    def buy(t):
        return _buy_20_dec(t) if t.date() == NOW.date() else 1.60
    plan = _plan(_schedule(38.5, buy))
    assert plan.protected_kwh == 0.0
    assert plan.summary.startswith("Laddar ur ")
    assert "Morgondagens" not in plan.summary


def _slot(h, m, action, w):
    start = NOW.replace(hour=h, minute=m)
    return PlannedSlot(start=start, end=start + timedelta(minutes=15), action=action,
                       target_power_w=w, battery_soc_est_pct=50.0, reason="")


def test_windows_are_merged_and_priced():
    planned = [_slot(16, 0, "cover_load", -4000), _slot(16, 15, "export", -2000),
               _slot(16, 30, "idle", 0), _slot(23, 45, "grid_charge", 4000)]
    text = plan_summary(planned, [3.2, 3.4, 3.0, 2.8], NOW, 3.0, 0.0, 0.0)
    assert text == ("Laddar ur 16:00–16:30 (1.5 kWh, köp 3.20–3.40 kr). "
                    "Nätladdar 23:45–00:00 (1.0 kWh, köp 2.80 kr).")


def test_plain_hold_names_the_value():
    planned = [_slot(10, 0, "idle", 0), _slot(10, 15, "idle", 0)]
    text = plan_summary(planned, [2.0, 2.1], NOW, 2.5, 0.0, 0.0)
    assert text == "Håller batteriet: lagrad energi är värd 2.50 kr/kWh, köppriset är högst 2.10 kr (10:15)."
