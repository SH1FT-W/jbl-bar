"""JBL Bar – Soundbars mit JBL One (Bar 300/500/700/800/1000/1300) lokal steuern."""

from __future__ import annotations

from ipaddress import ip_address
import logging
import socket
import time

from aiohttp import web
from homeassistant.components.http import KEY_HASS
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.typing import ConfigType

from .api import UPNP_PORT, JBLBarClient, JBLBarError, create_ssl_context, create_upnp_session
from .const import CONF_CALLBACK_URL, DOMAIN
from .coordinator import JBLBarConfigEntry, JBLBarCoordinator
from .entity import bar_device_fields

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
NOTIFY_PATH = f"/api/{DOMAIN}/notify/{{entry_id}}"
MAX_NOTIFY_BYTES = 64 * 1024
# Shortest gap between two lookups of the bar's host name triggered by NOTIFYs from an unknown IP
RESOLVE_INTERVAL = 60.0


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """NOTIFY-Route einmal anlegen (UPnP schickt ohne Anmeldung – geprüft wird die Absender-IP)."""
    hass.http.app.router.add_route("NOTIFY", NOTIFY_PATH, _handle_notify)
    return True


async def _handle_notify(request: web.Request) -> web.Response:
    hass = request.app[KEY_HASS]
    entry = hass.config_entries.async_get_entry(request.match_info["entry_id"])
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        return web.Response(status=404)
    coordinator: JBLBarCoordinator = entry.runtime_data
    if request.remote not in coordinator.host_ips and request.remote not in await _async_refresh_host_ips(
        hass, coordinator
    ):
        return web.Response(status=403)
    if (request.content_length or 0) > MAX_NOTIFY_BYTES:
        return web.Response(status=413)
    # Ohne Content-Length (chunked) greift die Prüfung oben nicht: höchstens ein Byte über der Grenze lesen
    body = await request.content.read(MAX_NOTIFY_BYTES + 1)
    if len(body) > MAX_NOTIFY_BYTES:
        return web.Response(status=413)
    coordinator.handle_notify(body.decode(request.charset or "utf-8", errors="replace"))
    return web.Response(status=200)


async def async_setup_entry(hass: HomeAssistant, entry: JBLBarConfigEntry) -> bool:
    """Bar verbinden, erste Abfrage, Plattformen, Ereignis-Abo im Hintergrund."""
    host: str = entry.data[CONF_HOST]
    upnp_session = create_upnp_session()
    entry.async_on_unload(upnp_session.close)  # also runs when setup fails
    client = JBLBarClient(
        host,
        async_get_clientsession(hass, verify_ssl=False),
        await hass.async_add_executor_job(create_ssl_context),
        upnp_session,
    )
    try:
        device = (await client.command("getDeviceInfo")).get("device_info", {})
    except JBLBarError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="not_ready",
            translation_placeholders={"host": host, "error": str(err)},
        ) from err

    coordinator = JBLBarCoordinator(hass, entry, client, device)
    await coordinator.async_config_entry_first_refresh()
    # Ist der Host ein Name statt einer IP, kommen die NOTIFYs trotzdem von einer IP: die merken wir uns
    coordinator.host_ips_resolved = time.monotonic()
    coordinator.host_ips = await hass.async_add_executor_job(_resolve_ips, host)
    entry.runtime_data = coordinator
    coordinator.device_id = (
        dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, **bar_device_fields(coordinator)).id
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    callback_option = str(entry.options.get(CONF_CALLBACK_URL, ""))

    async def reload_on_change(hass: HomeAssistant, changed: JBLBarConfigEntry) -> None:
        """Reload only for a new address or callback URL: client and subscription carry them. Other options (volumes)
        are read live, so the entities are only redrawn, for example the slider after a new maximum volume.

        The config flow leaves reloading to this listener: Home Assistant 2026.12 no longer lets a flow reload an
        entry that has an update listener.
        """
        if changed.data[CONF_HOST] != host or str(changed.options.get(CONF_CALLBACK_URL, "")) != callback_option:
            hass.config_entries.async_schedule_reload(changed.entry_id)
        else:
            coordinator.async_update_listeners()

    entry.async_on_unload(entry.add_update_listener(reload_on_change))
    # Hintergrund-Task: HA wartet beim Start nicht darauf (die alte Integration hing hier 5 Minuten).
    callback_url = await _callback_url(hass, host, entry.entry_id, callback_option)
    entry.async_create_background_task(hass, coordinator.async_run_events(callback_url), f"{DOMAIN}_events_{host}")
    return True


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: JBLBarConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Löschen nur für Rear-Speaker, die die Bar nicht mehr meldet; die Bar selbst geht über den Eintrag."""
    coordinator = entry.runtime_data
    prefix = f"{coordinator.unique_id}_rear_"
    for domain, identifier in device.identifiers:
        if domain == DOMAIN and identifier.startswith(prefix):
            return identifier.removeprefix(prefix) not in coordinator.data.rears
    return False


async def async_unload_entry(hass: HomeAssistant, entry: JBLBarConfigEntry) -> bool:
    """Plattformen abbauen; der Ereignis-Task wird von HA beendet und meldet das Abo ab."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


def _resolve_ips(host: str) -> frozenset[str]:
    """IP-Adressen des Hosts (blockiert bei Namen: im Executor rufen). Eine IP bleibt, wie sie ist."""
    try:
        ip_address(host)
    except ValueError:
        pass
    else:
        return frozenset({host})
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        _LOGGER.warning("%s cannot be resolved; events from the bar are refused until it can", host)
        return frozenset()
    return frozenset(str(info[4][0]) for info in infos)


async def _async_refresh_host_ips(hass: HomeAssistant, coordinator: JBLBarCoordinator) -> frozenset[str]:
    """Resolve a host name again (its IP may have changed via DHCP), at most once per RESOLVE_INTERVAL.

    An IP entry needs no lookup: if the bar's IP changes, zeroconf updates the entry and HA reloads it.
    """
    host = coordinator.client.host
    now = time.monotonic()
    if host in coordinator.host_ips or now - coordinator.host_ips_resolved < RESOLVE_INTERVAL:
        return coordinator.host_ips
    # Set before the lookup so that concurrent NOTIFYs do not start more lookups
    coordinator.host_ips_resolved = now
    # A failed lookup (empty result) keeps the known addresses, otherwise the bar itself would be locked out
    if ips := await hass.async_add_executor_job(_resolve_ips, host):
        coordinator.host_ips = ips
    return coordinator.host_ips


def _own_ip(host: str) -> str:
    """Eigene IP auf dem Weg zur Bar (UDP-connect schickt nichts, kann aber blockieren: im Executor rufen)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((host, UPNP_PORT))
            return str(sock.getsockname()[0])
    except OSError:
        return "127.0.0.1"


async def _callback_url(hass: HomeAssistant, host: str, entry_id: str, override: str = "") -> str:
    """Address under which the bar reaches HA: the callback URL option, else the internal URL, else our own IP."""
    path = NOTIFY_PATH.format(entry_id=entry_id)
    if override:
        return override.rstrip("/") + path
    try:
        base = get_url(hass, allow_external=False, allow_cloud=False, prefer_external=False)
        url_host = base.split("://", 1)[1].split(":", 1)[0].split("/", 1)[0]
        ip_address(url_host)
    except (NoURLAvailableError, ValueError, IndexError) as err:
        # The bar does not resolve host names (no mDNS), so only an IP address is handed to it
        _LOGGER.debug("The internal URL cannot be used for the callback (%s: %s)", type(err).__name__, err)
    else:
        return base.rstrip("/") + path
    own_ip = await hass.async_add_executor_job(_own_ip, host)
    port = getattr(hass.http, "server_port", None) or 8123
    url = f"http://{own_ip}:{port}{path}"
    if getattr(hass.config.api, "use_ssl", False):
        _LOGGER.warning(
            "Home Assistant only serves HTTPS, but the bar is given the plain http address %s, which does not answer: "
            "the audio format will stay unknown. Set a callback URL in the options of the JBL Bar integration, for "
            "example the address of a reverse proxy that accepts plain http and forwards to Home Assistant",
            url.removesuffix(path),
        )
    return url
