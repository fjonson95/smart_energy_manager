"""Laddrampen i fasskyddet (1 dec 2026).

00:41:10 släppte Sonnen laddningen till 0 W på egen hand medan kommandot var
3 036 W. Fasskyddet räknade med kommandot, såg låg ström på L2 och beordrade
5 934 W; Sonnen gick 0 → 5,9 kW i ett steg och L2 nådde 20,2 A.
"""
import logging
from datetime import datetime, timedelta, timezone

from custom_components.smart_energy_manager.energy_controller import (
    ControlDecision,
    EnergyController,
    EnergyState,
)

TZ = timezone(timedelta(hours=1))
T0 = datetime(2026, 12, 1, 0, 40, 54, tzinfo=TZ)


def _state(now, l2_a, battery_w, l1_a=3.0, l3_a=3.0, soc=30.0):
    return EnergyState(
        battery_soc_pct=soc, battery_capacity_kwh=30.69, battery_max_power_kw=8.0,
        battery_power_w=battery_w,
        grid_power_l1=l1_a * 230.0, grid_power_l2=l2_a * 230.0, grid_power_l3=l3_a * 230.0,
        grid_current_l1=l1_a, grid_current_l2=l2_a, grid_current_l3=l3_a, now=now,
    )


def _ctrl():
    return EnergyController(max_current_per_phase=17, battery_min_soc=8, battery_max_soc=99)


def _cycle(ctrl, now, l2_a, battery_w, want_w):
    return ctrl._apply_phase_limits(_state(now, l2_a, battery_w), ControlDecision(battery_charge_power_w=want_w))


def _charging_at_3kw():
    # Läget 00:40:54: två cykler i rad med ~3 kW kommando.
    ctrl = _ctrl()
    ctrl._prev_battery_command_w = 3036.0
    ctrl._last_battery_command_w = 2967.0
    ctrl._prev_actual_charge_w = 3008.0
    ctrl._last_phase_limit_at = T0
    return ctrl


def test_old_behaviour_would_have_jumped():
    # Utan rampen: kommandot räknas som pågående → 5,9–7,6 kW beordras trots att Sonnen står på 0.
    ctrl = _charging_at_3kw()
    ctrl._last_phase_limit_at = None
    out = _cycle(ctrl, T0 + timedelta(seconds=30), 10.7, 0.0, 7593.0)
    assert out.battery_charge_power_w > 5000.0


def test_dropout_does_not_jump_to_full_gap():
    ctrl = _charging_at_3kw()
    # Sonnen står på 0 W, L2 har fallit till 10,7 A, planen vill fortfarande 7,6 kW.
    out = _cycle(ctrl, T0 + timedelta(seconds=30), 10.7, 0.0, 7593.0)
    assert out.battery_charge_power_w <= 1500.0 + 1e-6


def _dropout_warnings(caplog):
    return [r for r in caplog.records
            if r.levelno == logging.WARNING and "Sonnen tappade laddningen" in r.getMessage()]


def test_dropout_is_warned_once(caplog):
    ctrl = _charging_at_3kw()
    with caplog.at_level(logging.WARNING):
        out = _cycle(ctrl, T0 + timedelta(seconds=30), 10.7, 0.0, 7593.0)
        # Sonnen står kvar på 0 W nästa cykel: samma tapp, ingen ny varning.
        _cycle(ctrl, T0 + timedelta(seconds=60), 10.7, 0.0, out.battery_charge_power_w + 1500.0)
    assert len(_dropout_warnings(caplog)) == 1


def test_stop_near_full_is_not_warned(caplog):
    # 19 dec 2026: Sonnen slutade ta emot laddning vid 95–96 % (max 99) – inget tapp.
    ctrl = _charging_at_3kw()
    with caplog.at_level(logging.WARNING):
        ctrl._apply_phase_limits(_state(T0 + timedelta(seconds=30), 10.7, 0.0, soc=95.0),
                                 ControlDecision(battery_charge_power_w=3000.0))
    assert _dropout_warnings(caplog) == []


def test_lagging_readback_at_start_is_not_warned(caplog):
    # Återläsningen står på 0 W de första cyklerna efter att laddningen beordrats.
    ctrl = _ctrl()
    now = T0
    with caplog.at_level(logging.WARNING):
        for _ in range(4):
            _cycle(ctrl, now, 3.0, 0.0, 7600.0)
            now += timedelta(seconds=30)
    assert _dropout_warnings(caplog) == []


def test_normal_ramp_reaches_full_power():
    ctrl = _ctrl()
    now = T0
    battery_w = 0.0
    out = None
    for _ in range(8):
        out = _cycle(ctrl, now, 3.0 + battery_w / 690.0, battery_w, 7600.0)
        battery_w = out.battery_charge_power_w
        now += timedelta(seconds=30)
    assert out.battery_charge_power_w == 7600.0


def test_first_call_is_not_ramped():
    out = _cycle(_ctrl(), T0, 3.0, 0.0, 7600.0)
    assert out.battery_charge_power_w == 7600.0


def test_reduction_is_immediate():
    ctrl = _ctrl()
    _cycle(ctrl, T0, 8.0, 6000.0, 6000.0)
    # Värmepumpen startar: L2 18 A med 6 kW laddning → laddningen ska ned direkt.
    out = _cycle(ctrl, T0 + timedelta(seconds=30), 18.0, 6000.0, 6000.0)
    assert out.battery_charge_power_w < 6000.0 - 1500.0
