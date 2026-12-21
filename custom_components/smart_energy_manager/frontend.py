"""Serverar Lovelace-korten från integrationen och håller resursen aktuell."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

CARDS_FILE = "smart-energy-manager-cards.js"
URL_BASE = f"/{DOMAIN}"
CARDS_URL = f"{URL_BASE}/{CARDS_FILE}"
_REGISTERED = f"{DOMAIN}_frontend_registered"


def _version() -> str:
    manifest = Path(__file__).parent / "manifest.json"
    return json.loads(manifest.read_text(encoding="utf-8"))["version"]


async def async_register_cards(hass: HomeAssistant) -> None:
    # Routen kan inte registreras om i samma HA-körning; omladdning av
    # integrationen ska bara uppdatera resursen.
    if not hass.data.get(_REGISTERED):
        await hass.http.async_register_static_paths(
            [StaticPathConfig(URL_BASE, str(Path(__file__).parent / "frontend"), False)]
        )
        hass.data[_REGISTERED] = True

    version = await hass.async_add_executor_job(_version)
    url = f"{CARDS_URL}?v={version}"

    lovelace = hass.data.get("lovelace")
    resources = getattr(lovelace, "resources", None)
    if resources is None and isinstance(lovelace, dict):
        resources = lovelace.get("resources")
    # YAML-läge saknar create/update; där lägger användaren resursen själv.
    if resources is None or not hasattr(resources, "async_create_item"):
        _LOGGER.info("Lovelace-resurser hanteras i YAML – lägg till %s själv", url)
        return
    if not getattr(resources, "loaded", True):
        await resources.async_load()
        resources.loaded = True

    for item in resources.async_items():
        if not item.get("url", "").startswith(CARDS_URL):
            continue
        if item["url"] != url:
            await resources.async_update_item(
                item["id"], {"res_type": "module", "url": url}
            )
            _LOGGER.info("Uppdaterade Lovelace-resursen till %s", url)
        return
    await resources.async_create_item({"res_type": "module", "url": url})
    _LOGGER.info("La till Lovelace-resursen %s", url)
