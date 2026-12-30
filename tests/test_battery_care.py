"""Egen fulladdning före Sonnens underhållsladdning (26 dec 2026)."""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from custom_components.smart_energy_manager.battery_care import FullChargeScheduler
from custom_components.smart_energy_manager.const import (
    CONF_LEGIONELLA_ENABLED,
    CONF_LEGIONELLA_MAX_INTERVAL_DAYS,
    CONF_LEGIONELLA_MIN_INTERVAL_DAYS,
)
from custom_components.smart_energy_manager.dp_planner import DPPlanner
from custom_components.smart_energy_manager.energy_controller import (
    ControlDecision,
    EnergyController,
    EnergyState,
)
from custom_components.smart_energy_manager.legionella import LegionellaManager
from custom_components.smart_energy_manager.price_scheduler import PriceSchedule, PriceSlot

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 20, 16, 0, tzinfo=TZ)
CHEAP = (NOW + timedelta(hours=9), NOW + timedelta(hours=14))  # 01–06


def _slots(cheap_buy=0.5, buy=2.0, hours=32):
    out = []
    for q in range(hours * 4):
        start = NOW + timedelta(minutes=15 * q)
        b = cheap_buy if CHEAP[0] <= start < CHEAP[1] else buy
        out.append(PriceSlot(start=start, end=start + timedelta(minutes=15),
                             spot_sek=b / 1.25 - 0.75, buy_sek=b, sell_sek=b / 2))
    return out


def _deadline(days, slots, scheduler=None, soc=20.0, now=NOW):
    return (scheduler or FullChargeScheduler()).update(now, days, soc, slots, 26.0, 8.0)


def test_nothing_is_ordered_before_the_first_day():
    assert _deadline(22.9, _slots()) is None
    assert _deadline(None, _slots()) is None


def test_early_days_need_a_cheap_window():
    deadline = _deadline(23.0, _slots())
    assert CHEAP[0] < deadline <= CHEAP[1]
    assert _deadline(23.0, _slots(cheap_buy=1.95)) is None


def test_from_force_day_the_best_window_is_taken_at_any_price():
    deadline = _deadline(28.0, _slots(cheap_buy=1.95))
    assert CHEAP[0] < deadline <= CHEAP[1]


def test_window_ends_before_sonnen_takes_over_when_possible():
    # dag 29,3 + 9 h till det billiga fönstret passerar dag 29,5
    deadline = _deadline(29.3, _slots())
    assert deadline <= NOW + timedelta(days=0.2)


def test_deadline_is_kept_between_cycles():
    s = FullChargeScheduler()
    first = _deadline(24.0, _slots(), s)
    assert _deadline(24.1, _slots(cheap_buy=1.99), s, now=NOW + timedelta(hours=2)) == first


def test_full_battery_stops_retries_when_the_counter_does_not_reset():
    s = FullChargeScheduler()
    assert _deadline(28.0, _slots(), s)
    assert _deadline(28.1, _slots(), s, soc=100.0) is None
    assert _deadline(28.2, _slots(), s, now=NOW + timedelta(hours=1)) is None


def test_dp_fills_the_battery_in_the_cheap_window():
    deadline = CHEAP[1]
    plan = DPPlanner(battery_min_soc=8, battery_max_soc=99).build_plan(
        now=NOW, battery_soc_pct=20, battery_capacity_kwh=30.69, battery_max_power_kw=8,
        ps=PriceSchedule(slots=_slots()), predicted_daily_kwh=28.8, house_load_w=1200,
        full_charge_by=deadline,
    )
    at_deadline = next(p for p in plan.slots if p.start == deadline)
    assert at_deadline.battery_soc_est_pct >= 99.5
    grid = [p for p in plan.slots if p.action == "grid_charge"]
    assert grid and all(CHEAP[0] <= p.start < CHEAP[1] for p in grid)
    assert plan.full_charge_by == deadline
    assert plan.summary.startswith("Underhållsfulladdning")


def test_executor_leaves_the_battery_alone_during_sonnens_own_charge():
    ctrl = EnergyController(max_current_per_phase=17, battery_min_soc=8, battery_max_soc=99)
    state = EnergyState(battery_soc_pct=50.0, house_load_w=1300.0, battery_care_active=True, now=NOW)
    out = ctrl.apply_battery_plan(None, "auto", state, ControlDecision(battery_discharge_power_w=1300.0), NOW, 0.0)
    assert out.battery_charge_power_w == 0.0
    assert out.battery_discharge_power_w == 0.0
    assert "underhållsladdar" in out.reason


def test_full_charge_lifts_the_max_soc_ceiling():
    ctrl = EnergyController(max_current_per_phase=17, battery_min_soc=8, battery_max_soc=99)
    assert ctrl._max_soc(EnergyState()) == 99
    assert ctrl._max_soc(EnergyState(battery_full_charge=True)) == 100.0


def test_legionella_does_not_start_during_care_even_on_the_last_day():
    m = LegionellaManager(MagicMock(), {
        CONF_LEGIONELLA_ENABLED: True,
        CONF_LEGIONELLA_MIN_INTERVAL_DAYS: 5,
        CONF_LEGIONELLA_MAX_INTERVAL_DAYS: 9,
    })
    m._loaded = True
    m._last_run = NOW - timedelta(days=10)
    run, reason = m.should_run_now(NOW, 0.0, switch_is_on=False, water_temp=50.0,
                                   blocked_reason="Sonnen underhållsladdar")
    assert not run
    assert "underhållsladdar" in reason
    assert m.planned_window is None
