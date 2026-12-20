"""Golvvärmezoner (H1) och värdet av en prisstyrd sänkning (H0-sensorn).

Ren logik utan Home Assistant. Bakgrund i docs/golvvarme_styrning.md 4.6–4.8
och 7: permanenta sänkningar per zon via rumstermostaternas börvärden, och en
daglig uppskattning av vad en sänkning hade sparat de timmar batteriet var slut.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Optional

ZONES = ("rare", "living", "office", "wet", "bedroom")
DEFAULT_ZONE_FLOOR_C = {"rare": 17.0, "living": 19.5, "office": 19.5, "wet": 20.0, "bedroom": 17.5}
MAX_SETBACK_K = 4.0
# Uponor-termostaterna rapporterar ett skrivet börvärde med fördröjning; inom
# fönstret är ett avvikande värde vår egen skrivning på väg, inte användarens.
WRITE_GRACE = timedelta(minutes=3)
_EPS = 0.05


def parse_areas(text: Optional[str]) -> dict[str, float]:
    """"climate.allrum=33.6, tv_rum=13.9" → {"climate.allrum": 33.6, "climate.tv_rum": 13.9}."""
    out: dict[str, float] = {}
    for part in (text or "").replace(";", ",").split(","):
        name, sep, value = part.partition("=")
        name = name.strip()
        if not sep or not name:
            continue
        try:
            area = float(value.strip().replace(",", "."))
        except ValueError:
            continue
        if area > 0:
            out[name if "." in name else f"climate.{name}"] = area
    return out


def target_setpoint(normal: float, setback: float, floor: float) -> float:
    """Normalvärdet minus sänkningen, aldrig under golvet och aldrig över normalvärdet."""
    if setback <= 0:
        return normal
    return round(max(min(normal, floor), normal - setback), 1)


@dataclass
class RoomState:
    normal: float
    written: Optional[float] = None
    written_at: Optional[datetime] = None


class FloorZoneManager:
    """Håller varje rums vanliga börvärde och räknar ut vad som ska skrivas."""

    def __init__(self, rooms_by_zone: dict[str, list[str]], floors: dict[str, float]):
        self.rooms_by_zone = {z: list(rooms_by_zone.get(z) or []) for z in ZONES}
        self.floors = {z: float(floors.get(z, DEFAULT_ZONE_FLOOR_C[z])) for z in ZONES}
        self.enabled = False
        self.setbacks = {z: 0.0 for z in ZONES}
        self.rooms: dict[str, RoomState] = {}

    def zone_of(self, entity_id: str) -> Optional[str]:
        for zone, ents in self.rooms_by_zone.items():
            if entity_id in ents:
                return zone
        return None

    def update(self, now: datetime, setpoints: dict[str, Optional[float]],
               active: bool = True) -> list[tuple[str, float]]:
        """setpoints: rummens nuvarande börvärde (None = otillgängligt). active=False
        (driftläge manual) återställer som avstängt. Returnerar skrivningar."""
        writes: list[tuple[str, float]] = []
        for zone in ZONES:
            setback = self.setbacks[zone] if self.enabled and active else 0.0
            for ent in self.rooms_by_zone[zone]:
                cur = setpoints.get(ent)
                if cur is None:
                    continue
                r = self.rooms.get(ent)
                if r is None:
                    r = self.rooms[ent] = RoomState(normal=cur)
                if r.written is not None and abs(cur - r.written) > _EPS:
                    if r.written_at is not None and now - r.written_at <= WRITE_GRACE:
                        continue
                    # Ändrat i Uponor eller HA medan SEM styrde: det är rummets nya vanliga värde.
                    r.normal, r.written, r.written_at = cur, None, None
                elif r.written is None:
                    r.normal = cur
                want = target_setpoint(r.normal, setback, self.floors[zone])
                if abs(cur - want) > _EPS:
                    r.written, r.written_at = want, now
                    writes.append((ent, want))
                elif abs(want - r.normal) <= _EPS:
                    r.written, r.written_at = None, None
        return writes

    def restore_all(self, now: datetime, setpoints: dict[str, Optional[float]]) -> list[tuple[str, float]]:
        """Skrivningar som återställer alla rum SEM har ändrat (avstängning, urladdning)."""
        writes = []
        for ent, r in self.rooms.items():
            cur = setpoints.get(ent)
            if r.written is None or cur is None:
                continue
            if abs(cur - r.normal) > _EPS:
                writes.append((ent, r.normal))
            r.written, r.written_at = r.normal, now
        return writes

    def to_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "setbacks": dict(self.setbacks),
            "rooms": {
                e: {"normal": r.normal, "written": r.written,
                    "written_at": r.written_at.isoformat() if r.written_at else None}
                for e, r in self.rooms.items()
            },
        }

    def load(self, data: dict) -> None:
        self.enabled = bool(data.get("enabled", False))
        for z, v in (data.get("setbacks") or {}).items():
            if z in self.setbacks:
                self.setbacks[z] = min(MAX_SETBACK_K, max(0.0, float(v)))
        for e, r in (data.get("rooms") or {}).items():
            at = r.get("written_at")
            self.rooms[e] = RoomState(
                normal=float(r["normal"]),
                written=None if r.get("written") is None else float(r["written"]),
                written_at=datetime.fromisoformat(at) if at else None,
            )


class HeatShareTracker:
    """Andel av tiden varje rum värmt (hvac_action = heating), i timhinkar för 24 h."""

    MAX_GAP_S = 120.0

    def __init__(self):
        self.buckets: dict[str, dict[str, list[float]]] = {}
        self._last: Optional[datetime] = None

    def update(self, now: datetime, heating: dict[str, Optional[bool]]) -> None:
        if self._last is None:
            self._last = now
            return
        dt = min(self.MAX_GAP_S, max(0.0, (now - self._last).total_seconds()))
        self._last = now
        if dt <= 0:
            return
        key = now.replace(minute=0, second=0, microsecond=0).isoformat()
        bucket = self.buckets.setdefault(key, {})
        for ent, on in heating.items():
            if on is None:
                continue
            row = bucket.setdefault(ent, [0.0, 0.0])
            row[0] += dt if on else 0.0
            row[1] += dt
        cutoff = (now - timedelta(hours=25)).isoformat()
        for k in [k for k in self.buckets if k < cutoff]:
            del self.buckets[k]

    def room_shares(self, now: datetime) -> dict[str, float]:
        cutoff = (now - timedelta(hours=24)).replace(minute=0, second=0, microsecond=0).isoformat()
        tot: dict[str, list[float]] = {}
        for k, bucket in self.buckets.items():
            if k < cutoff:
                continue
            for ent, (heat_s, seen_s) in bucket.items():
                row = tot.setdefault(ent, [0.0, 0.0])
                row[0] += heat_s
                row[1] += seen_s
        return {e: h / s for e, (h, s) in tot.items() if s > 0}

    @staticmethod
    def zone_share(room_shares: dict[str, float], rooms: list[str], areas: dict[str, float]) -> Optional[float]:
        """Ytviktad andel; rum utan angiven yta väger som snittet av de angivna ytorna."""
        known = [r for r in rooms if r in room_shares]
        if not known:
            return None
        default_area = (sum(areas.values()) / len(areas)) if areas else 1.0
        w = {r: areas.get(r, default_area) for r in known}
        return sum(room_shares[r] * w[r] for r in known) / sum(w.values())

    def to_dict(self) -> dict:
        return {"buckets": self.buckets}

    def load(self, data: dict) -> None:
        self.buckets = {k: {e: list(v) for e, v in b.items()} for k, b in (data.get("buckets") or {}).items()}


# ── Värdet av en sänkning (H0) ──────────────────────────────────────────────

# Modellen från G0 och stegtestet (golvvarme_styrning.md 4.6–4.8):
SHED_FRACTION = 0.6        # sänkningen tar bort 60 % av värmepumpens el
SHED_MAX_KWH = 3.0         # högst 3 kWh el per tillfälle
SHED_MAX_HOURS = 6
RECOVERY_FACTOR = 1.1      # återhämtningen kostar samma el + 10 %
RECOVERY_WINDOW_H = 6
RECOVERY_MAX_KW = 1.5
UNCOVERED_IMPORT_KWH = 0.5  # timmen köper minst så mycket …
UNCOVERED_SOC_MARGIN = 2.0  # … med batteriet högst så här nära min-SOC
EVALUATE_AT_HOUR = 6       # gårdagen räknas när återhämtningsnatten är slut


@dataclass
class HourRow:
    buy: float
    import_kwh: float
    hp_kwh: float
    soc_min: float
    seen_s: float = 3600.0


def best_setback(hours: dict[datetime, HourRow], starts: list[datetime], min_soc: float) -> Optional[dict]:
    """Bästa sänkningen som börjar i någon av `starts`, bara i timmar då batteriet är slut."""
    def uncovered(h: HourRow) -> bool:
        return h.import_kwh >= UNCOVERED_IMPORT_KWH and h.soc_min <= min_soc + UNCOVERED_SOC_MARGIN

    best = None
    for t0 in starts:
        shed = saved = 0.0
        win: list[datetime] = []
        for k in range(SHED_MAX_HOURS):
            t = t0 + timedelta(hours=k)
            h = hours.get(t)
            if h is None or not uncovered(h):
                break
            d = min(SHED_FRACTION * h.hp_kwh, h.import_kwh, SHED_MAX_KWH - shed)
            if d <= 0:
                break
            shed += d
            saved += d * h.buy
            win.append(t)
            rec = sorted(r.buy for r in (hours.get(win[-1] + timedelta(hours=j))
                                         for j in range(1, RECOVERY_WINDOW_H + 1)) if r is not None)
            if len(rec) < 3:
                continue
            need = left = shed * RECOVERY_FACTOR
            cost = 0.0
            for p in rec:
                take = min(RECOVERY_MAX_KW, left)
                cost += take * p
                left -= take
                if left <= 1e-9:
                    break
            if left > 1e-9:
                continue
            val = saved - cost
            if best is None or val > best["value_sek"]:
                best = {"value_sek": val, "start": win[0], "end": win[-1] + timedelta(hours=1),
                        "kwh": shed, "avg_buy": saved / shed, "recovery_buy": cost / need}
    return best


class SetbackValueTracker:
    """Samlar timrader och räknar varje morgon fram gårdagens möjliga besparing."""

    KEEP_HOURS = 54
    KEEP_DAYS = 250  # en hel eldningssäsong, för säsongssumman

    def __init__(self):
        self.hours: dict[datetime, HourRow] = {}
        self.days: dict[str, dict] = {}
        self._last: Optional[datetime] = None

    def add_sample(self, now: datetime, buy: float, import_w: float, hp_w: float, soc: float) -> None:
        if self._last is None:
            self._last = now
            return
        dt = min(120.0, max(0.0, (now - self._last).total_seconds()))
        self._last = now
        if dt <= 0:
            return
        key = now.replace(minute=0, second=0, microsecond=0)
        h = self.hours.get(key)
        if h is None:
            h = self.hours[key] = HourRow(buy=buy, import_kwh=0.0, hp_kwh=0.0, soc_min=soc, seen_s=0.0)
        h.buy = (h.buy * h.seen_s + buy * dt) / (h.seen_s + dt)
        h.seen_s += dt
        h.import_kwh += max(0.0, import_w) * dt / 3.6e6
        h.hp_kwh += max(0.0, hp_w) * dt / 3.6e6
        h.soc_min = min(h.soc_min, soc)
        cutoff = now - timedelta(hours=self.KEEP_HOURS)
        for k in [k for k in self.hours if k < cutoff]:
            del self.hours[k]

    def evaluate(self, now: datetime, min_soc: float) -> Optional[str]:
        """Räknar gårdagen efter kl 06. Returnerar datumet som räknades, annars None."""
        if now.hour < EVALUATE_AT_HOUR:
            return None
        day = (now - timedelta(days=1)).date()
        key = day.isoformat()
        if key in self.days:
            return None
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        starts = [midnight - timedelta(days=1) + timedelta(hours=i) for i in range(24)]
        # Ett dygn utan mätningar (SEM avstängt) räknas inte som 0 kr.
        observed = sum(1 for t in starts if t in self.hours)
        if observed < 20:
            self.days[key] = {"value_sek": None, "hours": observed}
        else:
            ev = best_setback(self.hours, starts, min_soc)
            self.days[key] = {"value_sek": round(max(0.0, ev["value_sek"]), 2) if ev else 0.0, "hours": observed,
                              **({"start": ev["start"].strftime("%H:%M"), "end": ev["end"].strftime("%H:%M"),
                                  "kwh": round(ev["kwh"], 2), "avg_buy": round(ev["avg_buy"], 2),
                                  "recovery_buy": round(ev["recovery_buy"], 2)}
                                 if ev and ev["value_sek"] > 0 else {})}
        for k in sorted(self.days)[:-self.KEEP_DAYS]:
            del self.days[k]
        return key

    def total(self, since: date) -> float:
        return round(sum(d["value_sek"] or 0.0 for k, d in self.days.items() if k >= since.isoformat()), 2)

    def to_dict(self) -> dict:
        return {
            "hours": {k.isoformat(): [h.buy, h.import_kwh, h.hp_kwh, h.soc_min, h.seen_s] for k, h in self.hours.items()},
            "days": self.days,
        }

    def load(self, data: dict) -> None:
        self.hours = {datetime.fromisoformat(k): HourRow(*v) for k, v in (data.get("hours") or {}).items()}
        self.days = dict(data.get("days") or {})
