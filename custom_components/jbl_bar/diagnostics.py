"""Diagnose-Download: Geräteinfo und Zustand der Bar, ohne Adresse, MAC und Seriennummer."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .const import CONF_CALLBACK_URL
from .coordinator import JBLBarConfigEntry

TO_REDACT = {
    CONF_HOST,
    CONF_CALLBACK_URL,
    "wlan0_mac",
    "eth0_mac",
    "bt_mac",
    "mac",
    "serial_number",
    "uuid",
    "ssid",
    "ip",
    "ip_address",
}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: JBLBarConfigEntry) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        # Whether a callback URL is set matters for missing audio formats; the address itself stays out
        "options": async_redact_data(dict(entry.options), TO_REDACT),
        "device": async_redact_data(coordinator.device, TO_REDACT),
        "model": coordinator.model,
        "unsupported_commands": sorted(coordinator.unsupported),
        "feature_support": coordinator.features,
        "last_update_success": coordinator.last_update_success,
        "events_subscribed": coordinator.events_subscribed,
        "state": async_redact_data(asdict(coordinator.data), TO_REDACT),
    }
