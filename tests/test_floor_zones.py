"""Golvvärmezoner (H1) och sänkningsvärdet (H0-sensorn), 2026-12-20."""
from datetime import datetime, timedelta, timezone

from custom_components.smart_energy_manager.floor_zones import (
    WRITE_GRACE,
    FloorZoneManager,
    HeatShareTracker,
    HourRow,
    SetbackValueTracker,
    best_setback,
    parse_areas,
    target_setpoint,
)

TZ = timezone(timedelta(hours=1))
T0 = datetime(2026, 12, 20, 12, 0, tzinfo=TZ)
ALLRUM, BADRUM = "climate.allrum", "climate.badrum"


def _mgr():
    return FloorZoneManager({"rare": [ALLRUM], "wet": [BADRUM]}, {"rare": 17.0, "wet": 20.0})


def test_target_respects_floor_and_normal():
    assert target_setpoint(22.0, 2.0, 17.0) == 20.0
    assert target_setpoint(22.0, 4.0, 19.5) == 19.5
    # Ett rum som redan står under golvet höjs aldrig.
    assert target_setpoint(16.0, 2.0, 17.0) == 16.0
    assert target_setpoint(22.0, 0.0, 17.0) == 22.0


def test_nothing_is_written_while_disabled_or_zero():
    m = _mgr()
    assert m.update(T0, {ALLRUM: 22.0, BADRUM: 22.0}) == []
    m.enabled = True
    assert m.update(T0, {ALLRUM: 22.0, BADRUM: 22.0}) == []


def test_setback_is_written_and_restored():
    m = _mgr()
    m.enabled, m.setbacks["rare"] = True, 2.0
    assert m.update(T0, {ALLRUM: 22.0, BADRUM: 22.0}) == [(ALLRUM, 20.0)]
    # Termostaten har inte hunnit rapportera: ingen ny skrivning, normalvärdet ligger kvar.
    assert m.update(T0 + timedelta(seconds=30), {ALLRUM: 22.0, BADRUM: 22.0}) == []
    assert m.update(T0 + timedelta(seconds=60), {ALLRUM: 20.0, BADRUM: 22.0}) == []
    assert m.rooms[ALLRUM].normal == 22.0
    m.enabled = False
    assert m.update(T0 + timedelta(seconds=90), {ALLRUM: 20.0, BADRUM: 22.0}) == [(ALLRUM, 22.0)]
    # Återställningen syns med fördröjning – det gamla värdet får inte bli nytt normalvärde.
    assert m.update(T0 + timedelta(seconds=120), {ALLRUM: 20.0, BADRUM: 22.0}) == []
    m.update(T0 + timedelta(seconds=150), {ALLRUM: 22.0, BADRUM: 22.0})
    assert m.rooms[ALLRUM].normal == 22.0 and m.rooms[ALLRUM].written is None


def test_manual_change_while_set_back_becomes_new_normal():
    m = _mgr()
    m.enabled, m.setbacks["rare"] = True, 2.0
    m.update(T0, {ALLRUM: 22.0})
    m.update(T0 + timedelta(seconds=30), {ALLRUM: 20.0})
    later = T0 + WRITE_GRACE + timedelta(minutes=1)
    # Användaren sätter 21 i Uponor: det blir rummets vanliga värde, sänkningen gäller från det.
    assert m.update(later, {ALLRUM: 21.0}) == [(ALLRUM, 19.0)]
    assert m.rooms[ALLRUM].normal == 21.0


def test_manual_mode_restores_like_off():
    m = _mgr()
    m.enabled, m.setbacks["rare"] = True, 2.0
    m.update(T0, {ALLRUM: 22.0})
    m.update(T0 + timedelta(seconds=30), {ALLRUM: 20.0})
    assert m.update(T0 + timedelta(seconds=60), {ALLRUM: 20.0}, active=False) == [(ALLRUM, 22.0)]
    assert m.enabled


def test_follows_manual_changes_when_not_controlled():
    m = _mgr()
    m.update(T0, {ALLRUM: 22.0})
    m.update(T0 + timedelta(seconds=30), {ALLRUM: 21.0})
    assert m.rooms[ALLRUM].normal == 21.0


def test_unavailable_room_is_left_alone_and_restore_all():
    m = _mgr()
    m.enabled, m.setbacks["rare"], m.setbacks["wet"] = True, 3.0, 1.0
    assert sorted(m.update(T0, {ALLRUM: 22.0, BADRUM: None})) == [(ALLRUM, 19.0)]
    m.update(T0 + timedelta(seconds=30), {ALLRUM: 19.0, BADRUM: 22.0})
    assert m.restore_all(T0 + timedelta(minutes=1), {ALLRUM: 19.0, BADRUM: 21.0}) == [
        (ALLRUM, 22.0), (BADRUM, 22.0)]


def test_state_round_trip():
    m = _mgr()
    m.enabled, m.setbacks["rare"] = True, 2.0
    m.update(T0, {ALLRUM: 22.0})
    n = _mgr()
    n.load(m.to_dict())
    assert n.enabled and n.setbacks["rare"] == 2.0
    assert n.rooms[ALLRUM].normal == 22.0 and n.rooms[ALLRUM].written == 20.0
    # Efter omstart står termostaten på SEM:s värde: ingen skrivning, normalvärdet kvar.
    assert n.update(T0 + timedelta(minutes=10), {ALLRUM: 20.0}) == []


def test_parse_areas():
    assert parse_areas("allrum=33.6, x=, =4, bad=y") == {"climate.allrum": 33.6}
    assert parse_areas("allrum=33.6; tv_rum=13.87") == {"climate.allrum": 33.6, "climate.tv_rum": 13.87}
    assert parse_areas(None) == {}


def test_heat_share_is_time_and_area_weighted():
    t = HeatShareTracker()
    now = T0
    t.update(now, {})
    for i in range(120):  # 1 h
        now += timedelta(seconds=30)
        t.update(now, {ALLRUM: i < 90, BADRUM: i < 30, "climate.koket": None})
    shares = t.room_shares(now)
    assert abs(shares[ALLRUM] - 0.75) < 1e-9 and abs(shares[BADRUM] - 0.25) < 1e-9
    assert "climate.koket" not in shares
    z = HeatShareTracker.zone_share(shares, [ALLRUM, BADRUM], {ALLRUM: 30.0, BADRUM: 10.0})
    assert abs(z - (0.75 * 30 + 0.25 * 10) / 40) < 1e-9


def _dec4_hours():
    # 4 dec: batteriet slut 17–20 till 6,24 kr, sedan ~3,07 kr; värmepumpen 2 kW.
    start = datetime(2026, 12, 4, 0, 0, tzinfo=TZ)
    hours = {}
    for i in range(30):
        t = start + timedelta(hours=i)
        peak = 17 <= i < 20
        hours[t] = HourRow(buy=6.24 if peak else 3.07, import_kwh=3.0 if peak else 1.0,
                           hp_kwh=2.0, soc_min=8.0 if 15 <= i < 30 else 60.0)
    return start, hours


def test_best_setback_matches_h0_on_4_dec():
    start, hours = _dec4_hours()
    ev = best_setback(hours, [start + timedelta(hours=i) for i in range(24)], min_soc=8.0)
    # 3 × 1,2 kWh capas till 3 kWh à 6,24 kr; återhämtning 3,3 kWh à 3,07 kr.
    assert abs(ev["value_sek"] - (3.0 * 6.24 - 3.3 * 3.07)) < 1e-6
    assert ev["start"].hour == 17 and ev["end"].hour == 20


def test_no_value_while_the_battery_covers():
    start, hours = _dec4_hours()
    for h in hours.values():
        h.soc_min = 50.0
    assert best_setback(hours, [start + timedelta(hours=i) for i in range(24)], min_soc=8.0) is None


def test_tracker_evaluates_yesterday_once_after_six():
    _, hours = _dec4_hours()
    tr = SetbackValueTracker()
    tr.hours = dict(hours)
    morning = datetime(2026, 12, 5, 5, 59, tzinfo=TZ)
    assert tr.evaluate(morning, 8.0) is None
    assert tr.evaluate(morning + timedelta(minutes=1), 8.0) == "2026-12-04"
    assert tr.days["2026-12-04"]["value_sek"] == round(3.0 * 6.24 - 3.3 * 3.07, 2)
    assert tr.days["2026-12-04"]["start"] == "17:00"
    assert tr.evaluate(morning + timedelta(hours=1), 8.0) is None
    n = SetbackValueTracker()
    n.load(tr.to_dict())
    assert n.days == tr.days and len(n.hours) == len(tr.hours)


def test_day_without_data_is_not_counted_as_zero():
    tr = SetbackValueTracker()
    tr.evaluate(datetime(2026, 12, 5, 7, 0, tzinfo=TZ), 8.0)
    assert tr.days["2026-12-04"]["value_sek"] is None


def test_samples_build_hour_rows():
    tr = SetbackValueTracker()
    now = T0
    tr.add_sample(now, 3.0, 0.0, 0.0, 50.0)
    for _ in range(120):
        now += timedelta(seconds=30)
        tr.add_sample(now, 3.0, 2000.0, 1000.0, 9.0)
    h = tr.hours[T0]
    assert abs(h.import_kwh - 2.0 * 119 / 120) < 1e-6 or abs(h.import_kwh - 2.0) < 0.05
    assert h.soc_min == 9.0 and abs(h.buy - 3.0) < 1e-9
