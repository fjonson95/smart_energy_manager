"""Värmepumpens kompressorlarm (3–16 dec 2026).

H01(5293) stod från 3 dec 13:00 till 16 dec 20:49 utan att någon märkte det;
patronen värmde ensam. 20:51 kom H01(5445) med kompressorn igång.
"""
from datetime import datetime, timedelta, timezone

from custom_components.smart_energy_manager.heat_pump_alarm import (
    SOURCE_ALARM,
    SOURCE_ENERGY,
    HeatPumpAlarmMonitor,
    parse_active_code,
)

TZ = timezone(timedelta(hours=1))
T0 = datetime(2026, 12, 3, 13, 0, tzinfo=TZ)
CODE_5293 = "H01(5293) 03.12.2026 13:00 - now"


def _run(m, start, minutes, activity, code, comp, aux, aux_per_h=0.0, comp_per_h=0.0, step=1):
    events = []
    for i in range(0, minutes, step):
        t = start + timedelta(minutes=i)
        h = i / 60.0
        c = None if comp is None else float(int(comp + comp_per_h * h))
        a = None if aux is None else float(int(aux + aux_per_h * h))
        ev = m.update(t, activity, code, c, a)
        if ev:
            events.append((t, ev))
    return events


def test_parse_active_code():
    c = parse_active_code(CODE_5293, TZ)
    assert c.code == "H01(5293)" and c.since == T0
    assert parse_active_code("H01(5293) 03.12.2026 13:00 - 16.12.2026 20:49", TZ) is None
    assert parse_active_code("unavailable", TZ) is None
    assert parse_active_code(None, TZ) is None


def test_compressor_alarm_starts_after_ten_minutes_with_code_time():
    m = HeatPumpAlarmMonitor()
    events = _run(m, T0, 15, "compressor alarm", CODE_5293, 36000, 3000)
    assert [e for _, e in events] == ["started"]
    assert events[0][0] == T0 + timedelta(minutes=10)
    assert m.source == SOURCE_ALARM and m.code == "H01(5293)" and m.since == T0


def test_short_alarm_blip_is_ignored():
    m = HeatPumpAlarmMonitor()
    assert _run(m, T0, 5, "compressor alarm", None, 36000, 3000) == []
    assert _run(m, T0 + timedelta(minutes=5), 20, "heating", None, 36000, 3000) == []
    assert not m.active


def test_unavailable_does_not_end_alarm_and_reset_does():
    m = HeatPumpAlarmMonitor()
    _run(m, T0, 15, "compressor alarm", CODE_5293, 36000, 3000)
    assert _run(m, T0 + timedelta(minutes=15), 5, "unavailable", "unavailable", None, None) == []
    assert m.active
    reset = datetime(2026, 12, 16, 20, 49, 58, tzinfo=TZ)
    assert m.update(reset, "off", "H01(5293) 03.12.2026 13:00 - 16.12.2026 20:49", 36000, 3421) == "ended"
    assert not m.active


def test_new_code_while_compressor_runs_is_only_information():
    m = HeatPumpAlarmMonitor()
    t = datetime(2026, 12, 16, 20, 52, tzinfo=TZ)
    events = _run(m, t, 60, "heating", "H01(5445) 16.12.2026 20:51 - now", 36381, 3421, comp_per_h=2.0)
    assert events == []
    assert m.active_code.code == "H01(5445)"


def test_energy_check_catches_silent_compressor_stop():
    m = HeatPumpAlarmMonitor()
    events = _run(m, T0, 7 * 60, "off", None, 36000, 3000, aux_per_h=3.0)
    assert [e for _, e in events] == ["started"]
    assert m.source == SOURCE_ENERGY
    assert events[0][0] >= T0 + timedelta(hours=6)
    ev = m.update(T0 + timedelta(hours=7, minutes=1), "heating", None, 36000, 3021)
    assert ev == "ended"


def test_energy_alarm_upgrades_to_compressor_alarm():
    m = HeatPumpAlarmMonitor()
    _run(m, T0, 7 * 60, "off", None, 36000, 3000, aux_per_h=3.0)
    assert m.source == SOURCE_ENERGY
    _run(m, T0 + timedelta(hours=7), 15, "compressor alarm", CODE_5293, 36000, 3021)
    assert m.active and m.source == SOURCE_ALARM and m.code == "H01(5293)"


def test_patron_together_with_running_compressor_is_not_alarm():
    # 1 dec: patronen upp till 66 % medan kompressorn gick, ingen kod.
    m = HeatPumpAlarmMonitor()
    events = _run(m, T0, 8 * 60, "heating", None, 36000, 3000, aux_per_h=3.0, comp_per_h=2.0)
    assert events == []


def test_patron_with_idle_compressor_needs_six_hours_of_data():
    m = HeatPumpAlarmMonitor()
    assert _run(m, T0, 5 * 60, "off", None, 36000, 3000, aux_per_h=5.0) == []


def test_store_roundtrip_keeps_alarm_and_samples():
    m = HeatPumpAlarmMonitor()
    _run(m, T0, 15, "compressor alarm", CODE_5293, 36000, 3000)
    m2 = HeatPumpAlarmMonitor.from_dict(m.to_dict())
    assert m2.active and m2.source == SOURCE_ALARM and m2.since == T0 and m2.samples == m.samples
    # Efter omstart: larmet står kvar, ingen ny start-notis.
    assert _run(m2, T0 + timedelta(minutes=20), 15, "compressor alarm", CODE_5293, 36000, 3000) == []
    assert m2.active


def test_aux_heating_last_24h_and_extra_cost():
    m = HeatPumpAlarmMonitor()
    _run(m, T0, 25 * 60, "compressor alarm", CODE_5293, 36000, 3000, aux_per_h=2.0, step=5)
    now = T0 + timedelta(hours=25)
    assert 46.0 <= m.aux_heating_kwh(now, timedelta(hours=24)) <= 50.0
    cost = m.extra_cost_per_day_sek(now, 3.0)
    assert 85.0 <= cost <= 100.0  # ~12 kWh/6 h × 4 × 2/3 × 3 kr
