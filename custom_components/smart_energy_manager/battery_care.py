"""Egen fulladdning före Sonnens underhållsladdning.

Sonnen underhållsladdar själv efter ungefär 30 dagar utan full laddning, med
full effekt och utan att lyda SEM (26 dec 2026: 37 A på L1). SEM fulladdar
därför i god tid, så att tidpunkten väljs efter pris och fasskyddet kan strypa.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta
from typing import Optional

_LOGGER = logging.getLogger(__name__)

FIRST_DAY = 23          # härifrån fulladdas om det finns ett billigt fönster
FORCE_DAY = 28          # härifrån tas billigaste kända fönstret oavsett pris
LATEST_DAY = 29.5       # fönstret ska helst vara slut innan Sonnen tar över
CHEAP_FACTOR = 0.9      # "billigt" = fönstrets snitt ≤ 90 % av snittet i det kända
FULL_SOC_PCT = 99.5
_MARGIN = 1.25          # fönstret görs längre än nödvändigt: fasskyddet kan strypa
_RETRY = timedelta(days=3)


class FullChargeScheduler:
    def __init__(self) -> None:
        self._deadline: Optional[datetime] = None
        self._retry_after: Optional[datetime] = None

    def update(
        self,
        now: datetime,
        days_since_full: Optional[float],
        soc_pct: float,
        slots: list,
        energy_needed_kwh: float,
        charge_power_kw: float,
    ) -> Optional[datetime]:
        """Tidpunkten batteriet ska vara fullt, eller None om ingen fulladdning är beställd.

        energy_needed_kwh är AC-energin från nuvarande nivå till 100 %.
        """
        if days_since_full is None or days_since_full < FIRST_DAY:
            self._deadline = None
            self._retry_after = None
            return None

        if soc_pct >= FULL_SOC_PCT:
            # Räknaren borde nollställas nu. Gör den inte det ska SEM inte
            # ladda om till 100 % dygn efter dygn.
            if self._deadline is not None:
                self._retry_after = now + _RETRY
                _LOGGER.info(
                    "Underhållsfulladdningen klar (dag %.0f sedan förra enligt Sonnen)", days_since_full,
                )
            self._deadline = None
            return None
        if self._retry_after is not None and now < self._retry_after:
            return None
        if self._deadline is not None and now < self._deadline:
            return self._deadline
        self._deadline = None

        future = [s for s in slots if s.end > now]
        if not future or charge_power_kw <= 0:
            return None
        slot_h = (future[-1].end - future[-1].start).total_seconds() / 3600.0
        n = min(len(future), max(1, math.ceil(energy_needed_kwh * _MARGIN / charge_power_kw / slot_h)))
        cost = [sum(s.buy_sek for s in future[i:i + n]) / n for i in range(len(future) - n + 1)]
        latest = now + timedelta(days=max(0.0, LATEST_DAY - days_since_full))
        allowed = [i for i in range(len(cost)) if future[i + n - 1].end <= latest] or [0]
        best = min(allowed, key=lambda i: cost[i])

        if days_since_full < FORCE_DAY:
            mean = sum(s.buy_sek for s in future) / len(future)
            if cost[best] > CHEAP_FACTOR * mean:
                return None

        self._deadline = future[best + n - 1].end
        _LOGGER.info(
            "Underhållsfulladdning planerad: fullt senast %s (dag %.1f, fönsterpris %.2f kr/kWh)",
            self._deadline.astimezone().strftime("%d/%m %H:%M"), days_since_full, cost[best],
        )
        return self._deadline
