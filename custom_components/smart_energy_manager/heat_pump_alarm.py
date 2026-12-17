"""Bevakning av värmepumpens kompressor (docs/decisions.md 2026-12-16).

Kompressorlarmet H01(5293) stod 3–16 dec 2026 utan att någon märkte det;
patronen värmde ensam och kostade ~1 500–2 000 kr extra. Två vägar till larm:
pannans egen kompressoraktivitet ("compressor alarm") och en energikontroll som
fångar fall där pannan inte säger något: patronen har värmt huset i 6 h medan
kompressorns elräknare stått still. Räknarna är pannans uppvärmningsräknare
(inte varmvatten), så Legionella och varmvattnets patrondrift räknas inte.

En tredje väg kom efter natten 17 dec: kompressorn löste ut 11 gånger 01:54–05:40
(A01(5514), 30–40 s larm, omstart efter ~6 min). Inget enskilt larm nådde 10 min
och kompressorns räknare steg hela tiden, så återkommande larm räknas för sig.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

ALARM_CONFIRM = timedelta(minutes=10)
ENERGY_WINDOW = timedelta(hours=6)
# Räknarna har hel-kWh-upplösning. 5 kWh på 6 h är ~10 % patronnivå i snitt;
# larmet i december gav 13–28 kWh per 6 h.
ENERGY_MIN_AUX_KWH = 5.0
ENERGY_MAX_COMP_KWH = 0.5
SAMPLE_INTERVAL = timedelta(minutes=15)
SAMPLE_KEEP = timedelta(hours=25)
COMPRESSOR_COP = 3.0
REPEAT_WINDOW = timedelta(hours=2)
REPEAT_MIN_TRIPS = 3

SOURCE_ALARM = "larm"
SOURCE_REPEAT = "återkommande"
SOURCE_ENERGY = "energi"

_UNKNOWN = ("", "unavailable", "unknown", "none")
_IDLE = ("off", "standby")
_CODE_RE = re.compile(
    r"^\s*(?P<disp>[^\s(]+)\((?P<num>\d+)\)\s+(?P<ts>\d{2}\.\d{2}\.\d{4} \d{2}:\d{2})\s*-\s*(?P<end>.+?)\s*$"
)


@dataclass(frozen=True)
class ActiveCode:
    code: str
    since: datetime


def parse_active_code(text: Optional[str], tz) -> Optional[ActiveCode]:
    """EMS-ESP:s lastcode, t.ex. 'H01(5293) 03.12.2026 13:00 - now'. Bara en
    kod som fortfarande pågår ('- now') räknas."""
    m = _CODE_RE.match(text or "")
    if not m or m.group("end").lower() != "now":
        return None
    try:
        since = datetime.strptime(m.group("ts"), "%d.%m.%Y %H:%M").replace(tzinfo=tz)
    except ValueError:
        return None
    return ActiveCode(f"{m.group('disp')}({m.group('num')})", since)


class HeatPumpAlarmMonitor:
    def __init__(self) -> None:
        self.active = False
        self.source: Optional[str] = None
        self.since: Optional[datetime] = None
        self.code: Optional[str] = None
        self.active_code: Optional[ActiveCode] = None
        self._alarm_seen_at: Optional[datetime] = None
        self._comp_at_start: Optional[float] = None
        self.samples: list[tuple[datetime, float, float]] = []
        self.trips: list[datetime] = []
        self.trip_codes: list[str] = []

    def update(
        self,
        now: datetime,
        activity: Optional[str],
        last_code: Optional[str],
        comp_kwh: Optional[float],
        aux_kwh: Optional[float],
    ) -> Optional[str]:
        """Returnerar 'started', 'ended' eller None."""
        self._add_sample(now, comp_kwh, aux_kwh)
        self.active_code = parse_active_code(last_code, now.tzinfo)

        act = (activity or "").strip().lower()
        known = act not in _UNKNOWN
        alarm_now = known and "alarm" in act
        running = known and not alarm_now and act not in _IDLE
        if alarm_now:
            if self._alarm_seen_at is None:
                self._alarm_seen_at = now
                self.trips.append(now)
            if self.active_code is not None and self.active_code.code not in self.trip_codes:
                self.trip_codes.append(self.active_code.code)
        elif known:
            self._alarm_seen_at = None
        self.trips = [t for t in self.trips if now - t < REPEAT_WINDOW]
        if not self.trips:
            self.trip_codes = []
        activity_alarm = self._alarm_seen_at is not None and now - self._alarm_seen_at >= ALARM_CONFIRM
        repeat_alarm = len(self.trips) >= REPEAT_MIN_TRIPS

        if not self.active:
            if activity_alarm:
                source, since = SOURCE_ALARM, self._alarm_seen_at
            elif repeat_alarm:
                source, since = SOURCE_REPEAT, self.trips[0]
            elif not running and self._energy_alarm(now, comp_kwh, aux_kwh):
                source, since = SOURCE_ENERGY, now - ENERGY_WINDOW
            else:
                return None
            if self.active_code is not None:
                since = min(since, self.active_code.since)
            self.active, self.source, self.since = True, source, since
            self.code = self.active_code.code if self.active_code else (
                self.trip_codes[-1] if self.trip_codes else None
            )
            self._comp_at_start = comp_kwh
            return "started"

        if self.active_code is not None and self.code is None:
            self.code = self.active_code.code
        if activity_alarm:
            self.source = SOURCE_ALARM
            return None
        if repeat_alarm and self.source == SOURCE_ENERGY:
            self.source = SOURCE_REPEAT
        if self.source == SOURCE_ALARM:
            # Ett kort glapp mot EMS-ESP (unavailable) är inte en återställning.
            ended = known and not alarm_now
            if ended and repeat_alarm:
                self.source = SOURCE_REPEAT
                return None
        elif self.source == SOURCE_REPEAT:
            ended = not alarm_now and not self.trips
        else:
            comp_moved = (
                comp_kwh is not None and self._comp_at_start is not None and comp_kwh > self._comp_at_start
            )
            ended = running or comp_moved
        if not ended:
            return None
        self.active, self.source, self.since, self.code = False, None, None, None
        self._comp_at_start = None
        return "ended"

    def _add_sample(self, now: datetime, comp_kwh: Optional[float], aux_kwh: Optional[float]) -> None:
        if comp_kwh is None or aux_kwh is None:
            return
        if self.samples:
            _, last_comp, last_aux = self.samples[-1]
            if comp_kwh < last_comp or aux_kwh < last_aux:
                self.samples = []
        if self.samples and now - self.samples[-1][0] < SAMPLE_INTERVAL:
            return
        self.samples.append((now, comp_kwh, aux_kwh))
        self.samples = [s for s in self.samples if now - s[0] <= SAMPLE_KEEP]

    def _delta(self, now: datetime, span: timedelta, comp_kwh, aux_kwh) -> Optional[tuple[float, float]]:
        if comp_kwh is None or aux_kwh is None:
            return None
        older = [s for s in self.samples if s[0] <= now - span]
        if not older:
            return None
        _, comp0, aux0 = older[-1]
        return comp_kwh - comp0, aux_kwh - aux0

    def _energy_alarm(self, now: datetime, comp_kwh, aux_kwh) -> bool:
        d = self._delta(now, ENERGY_WINDOW, comp_kwh, aux_kwh)
        return d is not None and d[1] >= ENERGY_MIN_AUX_KWH and d[0] < ENERGY_MAX_COMP_KWH

    def aux_heating_kwh(self, now: datetime, span: timedelta) -> Optional[float]:
        if not self.samples:
            return None
        _, comp_now, aux_now = self.samples[-1]
        d = self._delta(now, span, comp_now, aux_now)
        return d[1] if d else None

    def compressor_kwh(self, now: datetime, span: timedelta) -> Optional[float]:
        if not self.samples:
            return None
        _, comp_now, aux_now = self.samples[-1]
        d = self._delta(now, span, comp_now, aux_now)
        return d[0] if d else None

    def extra_cost_per_day_sek(self, now: datetime, buy_price_sek_kwh: float) -> Optional[float]:
        """Patronens värme hade kostat 1/COP med kompressorn; skillnaden per dygn."""
        aux = self.aux_heating_kwh(now, ENERGY_WINDOW)
        if aux is None:
            return None
        return aux * (24.0 * 3600.0 / ENERGY_WINDOW.total_seconds()) * (1.0 - 1.0 / COMPRESSOR_COP) * buy_price_sek_kwh

    def to_dict(self) -> dict:
        return {
            "active": self.active,
            "source": self.source,
            "since": self.since.isoformat() if self.since else None,
            "code": self.code,
            "comp_at_start": self._comp_at_start,
            "samples": [[t.isoformat(), c, a] for t, c, a in self.samples],
            "trips": [t.isoformat() for t in self.trips],
            "trip_codes": list(self.trip_codes),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "HeatPumpAlarmMonitor":
        m = cls()
        try:
            m.active = bool(data.get("active", False))
            m.source = data.get("source")
            m.since = datetime.fromisoformat(data["since"]) if data.get("since") else None
            m.code = data.get("code")
            m._comp_at_start = data.get("comp_at_start")
            m.samples = [(datetime.fromisoformat(t), float(c), float(a)) for t, c, a in data.get("samples", [])]
            m.trips = [datetime.fromisoformat(t) for t in data.get("trips", [])]
            m.trip_codes = [str(c) for c in data.get("trip_codes", [])]
        except (TypeError, ValueError, KeyError):
            return cls()
        return m
