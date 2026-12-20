"""Client ohne HA: Fehlerfälle, Zeitangaben, Rückruf-Adresse."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from common import HOST
from custom_components.jbl_bar import _LOGGER, _callback_url, api
from custom_components.jbl_bar.api import (
    JBLBarClient,
    JBLBarCommandError,
    _seconds,
    create_ssl_context,
    parse_info_ex,
)

URL = f"https://{HOST}/httpapi.asp"


@pytest.fixture
async def client(hass: HomeAssistant) -> JBLBarClient:
    return JBLBarClient(HOST, async_get_clientsession(hass), await hass.async_add_executor_job(create_ssl_context))


@pytest.mark.parametrize(
    ("text", "status", "message"),
    [
        ("unknown command", 200, "unknown command"),
        ("<html>", 200, "no JSON answer"),
        ("[1]", 200, "unexpected answer"),
        ('{"error_code":"1"}', 200, "error_code 1"),
        ("", 500, "HTTP 500"),
    ],
)
async def test_command_errors(
    aioclient_mock: AiohttpClientMocker, client: JBLBarClient, text: str, status: int, message: str
) -> None:
    aioclient_mock.post(URL, text=text, status=status)
    with pytest.raises(JBLBarCommandError, match=message):
        await client.command("getX")


async def test_media_info_without_xml(aioclient_mock: AiohttpClientMocker, client: JBLBarClient) -> None:
    """The message reaches the UI through the `{error}` placeholder, so it is English like the rest."""
    aioclient_mock.post(f"http://{HOST}:{api.UPNP_PORT}/upnp/control/rendertransport1", text="<html")
    with pytest.raises(JBLBarCommandError, match="GetInfoEx: no XML answer"):
        await client.media_info()


async def test_status_without_error_code(aioclient_mock: AiohttpClientMocker, client: JBLBarClient) -> None:
    aioclient_mock.post(URL, text='{"vol":"48"}')
    assert await client.command("getPlayerStatus") == {"vol": "48"}
    assert aioclient_mock.mock_calls[-1][2] == "command=getPlayerStatus"


async def test_subscribe_refused(aioclient_mock: AiohttpClientMocker, client: JBLBarClient) -> None:
    aioclient_mock.request("subscribe", f"http://{HOST}:49152/upnp/event/rendercontrol1", status=412)
    with pytest.raises(JBLBarCommandError, match="412"):
        await client.subscribe("http://x/y", 300)


def test_seconds() -> None:
    assert _seconds("0:03:30") == 210
    assert _seconds("1:00:00.000") == 3600
    assert _seconds("NOT_IMPLEMENTED") is None
    assert _seconds("0:00:00") is None
    assert _seconds("a:b:c") is None


def test_info_ex_without_metadata() -> None:
    info = parse_info_ex("<a><CurrentTransportState>PAUSED_PLAYBACK</CurrentTransportState></a>")
    assert info.transport_state == "PAUSED_PLAYBACK"
    assert info.title is None


class FakeSocket:
    def __init__(self, *args: object) -> None:
        pass

    def __enter__(self) -> FakeSocket:
        return self

    def __exit__(self, *args: object) -> None:
        pass

    def connect(self, address: tuple[str, int]) -> None:
        pass

    def getsockname(self) -> tuple[str, int]:
        return ("192.0.2.99", 0)


async def test_callback_url(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("custom_components.jbl_bar.socket.socket", FakeSocket)
    await async_process_ha_core_config(hass, {"internal_url": "http://192.0.2.30:8123"})
    assert await _callback_url(hass, HOST, "abc") == "http://192.0.2.30:8123/api/jbl_bar/notify/abc"
    # Hostname statt IP: die Bar löst kein mDNS auf → eigene IP auf dem Weg zur Bar
    await async_process_ha_core_config(hass, {"internal_url": "http://homeassistant.local:8123"})
    assert (await _callback_url(hass, HOST, "abc")).startswith("http://192.0.2.99:")


async def test_callback_url_option(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> None:
    """The callback URL from the options wins over the internal URL; a trailing slash is dropped, empty = automatic."""
    monkeypatch.setattr("custom_components.jbl_bar.socket.socket", FakeSocket)
    await async_process_ha_core_config(hass, {"internal_url": "http://192.0.2.30:8123"})
    assert (
        await _callback_url(hass, HOST, "abc", "http://192.0.2.20:8080/")
        == "http://192.0.2.20:8080/api/jbl_bar/notify/abc"
    )
    assert await _callback_url(hass, HOST, "abc", "") == "http://192.0.2.30:8123/api/jbl_bar/notify/abc"


async def test_callback_url_warns_when_ha_serves_only_https(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With its own certificate HA answers nothing on plain http: the automatic address cannot work, say so."""
    monkeypatch.setattr("custom_components.jbl_bar.socket.socket", FakeSocket)
    warnings: list[str] = []
    monkeypatch.setattr(_LOGGER, "warning", lambda message, *args: warnings.append(message % args))
    # A host name as internal URL is not handed to the bar: the own IP address is used
    await async_process_ha_core_config(hass, {"internal_url": "http://homeassistant.local:8123"})
    monkeypatch.setattr(hass.config, "api", SimpleNamespace(use_ssl=False))
    assert (await _callback_url(hass, HOST, "abc")).startswith("http://192.0.2.99:")
    assert warnings == []
    monkeypatch.setattr(hass.config, "api", SimpleNamespace(use_ssl=True))
    assert (await _callback_url(hass, HOST, "abc")).startswith("http://192.0.2.99:")
    assert len(warnings) == 1
    assert "http://192.0.2.99:" in warnings[0]
    assert "callback URL" in warnings[0]
    # With a callback URL there is nothing to warn about
    warnings.clear()
    await _callback_url(hass, HOST, "abc", "http://192.0.2.20:8080")
    assert warnings == []


def test_ssl_context_is_shared() -> None:
    assert create_ssl_context() is create_ssl_context()


async def test_unsubscribe_releases_response(aioclient_mock: AiohttpClientMocker, client: JBLBarClient) -> None:
    aioclient_mock.request("unsubscribe", f"http://{HOST}:49152/upnp/event/rendercontrol1", text="")
    await client.unsubscribe("uuid:abc")
    assert aioclient_mock.mock_calls[-1][0] == "UNSUBSCRIBE"
    aioclient_mock.clear_requests()
    aioclient_mock.request("unsubscribe", f"http://{HOST}:49152/upnp/event/rendercontrol1", exc=TimeoutError())
    await client.unsubscribe("uuid:abc")  # Fehler egal
    aioclient_mock.clear_requests()
    aioclient_mock.request("unsubscribe", f"http://{HOST}:49152/upnp/event/rendercontrol1", exc=OSError("Netz weg"))
    await client.unsubscribe("uuid:abc")  # auch OSError bleibt still


class _OneRequestPerConnection(asyncio.Protocol):
    """Like the bar's UPnP server: HTTP/1.1 answer without a Connection header, yet a second request on the same
    connection is dropped without an answer."""

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport
        self.buffer = b""
        self.answered = False

    def data_received(self, data: bytes) -> None:
        if self.answered:
            self.transport.close()
            return
        self.buffer += data
        head, sep, body = self.buffer.partition(b"\r\n\r\n")
        lines = head.split(b"\r\n")
        length = next((int(line.split(b":", 1)[1]) for line in lines if line.lower().startswith(b"content-length:")), 0)
        if not sep or len(body) < length:
            return
        self.answered = True
        answer = b"<ok/>"
        self.transport.write(  # type: ignore[attr-defined]
            b"HTTP/1.1 200 OK\r\nCONTENT-LENGTH: %d\r\nCONTENT-TYPE: text/xml\r\n\r\n%s" % (len(answer), answer)
        )


async def test_upnp_does_not_reuse_connections(socket_enabled: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """play_media failed with "Server disconnected": the bar drops a second request on a kept-alive connection,
    and a SOAP call right after another one (e.g. the poll's GetInfoEx) reused it."""
    server = await asyncio.get_running_loop().create_server(_OneRequestPerConnection, "127.0.0.1", 0)
    monkeypatch.setattr(api, "UPNP_PORT", server.sockets[0].getsockname()[1])
    try:
        async with aiohttp.ClientSession() as session, api.create_upnp_session() as upnp_session:
            bar = JBLBarClient("127.0.0.1", session, create_ssl_context(), upnp_session)
            await bar.soap("AVTransport", "GetInfoEx")
            await bar.play_url("http://192.0.2.99:8123/api/tts_proxy/abc.mp3", "audio/mpeg", "Test")
    finally:
        server.close()
        await server.wait_closed()
