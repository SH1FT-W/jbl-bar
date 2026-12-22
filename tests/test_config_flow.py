"""Einrichtung per IP, per Zeroconf und neue IP-Adresse."""

from __future__ import annotations

from collections.abc import Iterator
from ipaddress import ip_address
from unittest.mock import MagicMock, patch

from homeassistant import config_entries
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from common import HOST, MAC, FakeBar

DOMAIN = "jbl_bar"
NEW_HOST = "192.0.2.77"


@pytest.fixture(name="report_usage")
def report_usage_fixture() -> Iterator[MagicMock]:
    """Home Assistant's deprecation report ("has an update listener and should use it for scheduling a reload").

    Caught by patching instead of caplog, which the CI turns off with `-p no:logging`.
    """
    with patch("homeassistant.config_entries.report_usage") as report:
        yield report


def _update_listener_reports(report_usage: MagicMock) -> list[str]:
    """Only the report about reloading from the flow; newer HA versions report other things through it too."""
    return [str(c.args[0]) for c in report_usage.call_args_list if "update listener" in str(c.args[0])]


def zeroconf(host: str = HOST, mac: str | None = MAC) -> ZeroconfServiceInfo:
    return ZeroconfServiceInfo(
        ip_address=ip_address(host),
        ip_addresses=[ip_address(host)],
        hostname="jbl.local.",
        name="JBL BAR 1000._jbl-product._tcp.local.",
        port=59152,
        type="_jbl-product._tcp.local.",
        properties={"MAC": mac} if mac else {},
    )


async def test_user(hass: HomeAssistant, bar: FakeBar) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: f" {HOST} "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "JBL BAR 1000"
    assert result["data"] == {CONF_HOST: HOST}
    assert result["result"].unique_id == "02:00:00:00:00:01"
    await hass.async_block_till_done()

    # Zweites Mal → schon eingerichtet
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_errors(hass: HomeAssistant, bar: FakeBar) -> None:
    bar.reachable = False
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["errors"] == {"base": "cannot_connect"}

    bar.reachable = True
    bar.unknown.add("getDeviceInfo")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["errors"] == {"base": "not_jbl"}


async def test_zeroconf(hass: HomeAssistant, bar: FakeBar) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"] == {"name": "JBL BAR 1000", "host": HOST}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_zeroconf_updates_host_and_aborts(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf(host="192.0.2.77")
    )
    assert result["reason"] == "already_configured"
    assert setup.data[CONF_HOST] == "192.0.2.77"


async def test_new_address_reloads_through_the_update_listener(
    hass: HomeAssistant, bar: FakeBar, setup, aioclient_mock: AiohttpClientMocker, report_usage: MagicMock
) -> None:
    """HA 2026.12 refuses a flow reload of an entry with an update listener: the listener reloads instead."""
    bar.install(aioclient_mock, NEW_HOST)
    reload = hass.config_entries.async_schedule_reload
    with patch.object(hass.config_entries, "async_schedule_reload", wraps=reload) as scheduled:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf()
        )
        assert result["reason"] == "already_configured"
        await hass.async_block_till_done()
        scheduled.assert_not_called()  # same address: nothing to reload

        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf(host=NEW_HOST)
        )
        assert result["reason"] == "already_configured"
        await hass.async_block_till_done()
        scheduled.assert_called_once_with(setup.entry_id)
    assert setup.data[CONF_HOST] == NEW_HOST
    assert setup.state is config_entries.ConfigEntryState.LOADED
    assert not _update_listener_reports(report_usage)


async def test_zeroconf_without_mac_in_txt(hass: HomeAssistant, bar: FakeBar) -> None:
    """Not every bar puts its MAC into the TXT record (issue #2): the MAC then comes from getDeviceInfo."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf(mac=None)
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "02:00:00:00:00:01"
    await hass.async_block_till_done()

    # Already set up with an old IP: the discovered IP is taken over, no second entry
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    hass.config_entries.async_update_entry(entry, data={CONF_HOST: "192.0.2.77"})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf(mac=None)
    )
    assert result["reason"] == "already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
    assert entry.data[CONF_HOST] == HOST
    await hass.async_block_till_done()


async def test_zeroconf_not_jbl_or_offline(hass: HomeAssistant, bar: FakeBar) -> None:
    bar.unknown.add("getDeviceInfo")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf(mac=None)
    )
    assert result["reason"] == "not_jbl"
    bar.unknown.discard("getDeviceInfo")
    bar.reachable = False
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf()
    )
    assert result["reason"] == "cannot_connect"


async def test_reconfigure(
    hass: HomeAssistant, bar: FakeBar, setup, aioclient_mock: AiohttpClientMocker, report_usage: MagicMock
) -> None:
    result = await setup.start_reconfigure_flow(hass)
    bar.reachable = False
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["errors"] == {"base": "cannot_connect"}
    bar.reachable = True
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["reason"] == "reconfigure_successful"
    assert not _update_listener_reports(report_usage)

    # A new address is saved, and the entry reloads with it through the update listener
    bar.install(aioclient_mock, NEW_HOST)
    reload = hass.config_entries.async_schedule_reload
    with patch.object(hass.config_entries, "async_schedule_reload", wraps=reload) as scheduled:
        result = await setup.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: NEW_HOST})
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        scheduled.assert_called_once_with(setup.entry_id)
    assert setup.data[CONF_HOST] == NEW_HOST
    assert setup.state is config_entries.ConfigEntryState.LOADED
    assert not _update_listener_reports(report_usage)


async def test_reconfigure_device_without_mac_is_not_jbl(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    """A device that answers without a MAC is no JBL bar (as in the user step), not a different bar."""
    result = await setup.start_reconfigure_flow(hass)
    with patch.dict("common.DEVICE_INFO", {"wlan0_mac": ""}):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "not_jbl"}


async def test_reconfigure_starts_an_entry_waiting_for_the_bar(
    hass: HomeAssistant, bar: FakeBar, aioclient_mock: AiohttpClientMocker, report_usage: MagicMock
) -> None:
    """Old address unreachable: the entry waits for a retry and has no update listener, so the flow reloads it."""
    bar.reachable = False
    entry = MockConfigEntry(domain=DOMAIN, unique_id="02:00:00:00:00:01", data={CONF_HOST: HOST}, title="JBL BAR 1000")
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is config_entries.ConfigEntryState.SETUP_RETRY

    other = FakeBar()
    other.install(aioclient_mock, NEW_HOST)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: NEW_HOST})
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.data[CONF_HOST] == NEW_HOST
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert not _update_listener_reports(report_usage)


def suggested(result) -> dict:
    """What the form shows after an error (suggested values win over defaults in the frontend)."""
    return {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description and "suggested_value" in key.description
    }


async def test_errors_keep_the_address(
    hass: HomeAssistant, bar: FakeBar, setup, aioclient_mock: AiohttpClientMocker
) -> None:
    """After an error the typed address stays in the form, so a typo can be corrected."""
    bar.install(aioclient_mock, NEW_HOST)
    bar.reachable = False
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: NEW_HOST})
    assert result["errors"] == {"base": "cannot_connect"}
    assert suggested(result) == {CONF_HOST: NEW_HOST}
    result = await setup.start_reconfigure_flow(hass)
    assert suggested(result) == {}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: NEW_HOST})
    assert suggested(result) == {CONF_HOST: NEW_HOST}


async def test_add_by_hand_while_discovered(hass: HomeAssistant, bar: FakeBar) -> None:
    """A discovered bar that is not confirmed yet does not block adding it by its address."""
    await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf()
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert not hass.config_entries.flow.async_progress()
