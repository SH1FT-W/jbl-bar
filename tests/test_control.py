"""Bedienen: jede Aktion schickt den richtigen Befehl und der Zustand stimmt danach."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

from homeassistant.const import CONF_HOST, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from common import HOST, FakeBar
from custom_components.jbl_bar.api import JBLBarError
from custom_components.jbl_bar.const import CONF_MAX_VOLUME, DOMAIN, EQ_SETTLE


async def call(hass: HomeAssistant, domain: str, service: str, entity_id: str, **data) -> None:
    await hass.services.async_call(domain, service, {"entity_id": entity_id, **data}, blocking=True)
    await hass.async_block_till_done()


PLAYER = "media_player.jbl_bar_1000"


async def test_media_player(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    await call(hass, "media_player", "volume_set", PLAYER, volume_level=0.3)
    assert ("soap", "SetVolume") in bar.calls
    assert hass.states.get(PLAYER).attributes["volume_level"] == 0.3
    assert hass.states.get("number.jbl_bar_1000_volume").state == "30"

    await call(hass, "media_player", "volume_mute", PLAYER, is_volume_muted=True)
    assert hass.states.get(PLAYER).attributes["is_volume_muted"] is True

    await call(hass, "media_player", "select_source", PLAYER, source="Bluetooth")
    assert bar.commands("setMediaSource") == [{"media_source": "BT"}]
    assert hass.states.get(PLAYER).attributes["source"] == "Bluetooth"

    await call(hass, "media_player", "turn_off", PLAYER)
    assert bar.commands("setPowerState")[-1] == {"power_state": "1"}
    assert hass.states.get(PLAYER).state == "off"
    assert hass.states.get("switch.jbl_bar_1000_power").state == "off"
    await call(hass, "media_player", "turn_on", PLAYER)
    assert bar.commands("setPowerState")[-1] == {"power_state": "0"}
    assert hass.states.get(PLAYER).state == "playing"

    await call(hass, "media_player", "media_next_track", PLAYER)
    await call(hass, "media_player", "media_previous_track", PLAYER)
    assert bar.commands("sendAppController")[-2:] == [{"key_pressed": "next"}, {"key_pressed": "prev"}]

    # Spielt (TV streamt) → Pause drückt Play/Pause, Play nicht
    await call(hass, "media_player", "media_play", PLAYER)
    assert bar.commands("sendAppController")[-1] == {"key_pressed": "prev"}
    await call(hass, "media_player", "media_pause", PLAYER)
    assert bar.commands("sendAppController")[-1] == {"key_pressed": "musicPlayPause"}


async def test_source_select(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    entity = "select.jbl_bar_1000_source"
    state = hass.states.get(entity)
    assert state.state == "tv"
    assert state.attributes["options"] == ["tv", "hdmi", "bluetooth"]

    await call(hass, "select", "select_option", entity, option="bluetooth")
    assert bar.commands("setMediaSource") == [{"media_source": "BT"}]
    assert hass.states.get(entity).state == "bluetooth"
    assert hass.states.get(PLAYER).attributes["source"] == "Bluetooth"

    # Media player and select stay in step.
    await call(hass, "media_player", "select_source", PLAYER, source="HDMI")
    assert hass.states.get(entity).state == "hdmi"

    # Idle or network streaming has no option: unknown, not an error.
    bar.state.update(source="IDLE", selected="IDLE")
    await hass.config_entries.async_reload(next(iter(hass.config_entries.async_entries(DOMAIN))).entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == "unknown"


async def test_media_metadata(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    bar.state.update(transport="PLAYING", is_streaming="false", source="IDLE", selected="IDLE")
    await setup.runtime_data.async_refresh()
    player = hass.states.get(PLAYER)
    assert player.state == "playing"
    assert player.attributes["media_title"] == "Song"
    assert player.attributes["media_artist"] == "Testband"
    assert player.attributes["media_album_name"] == "Testalbum"
    assert player.attributes["media_duration"] == 210
    assert player.attributes["entity_picture"]
    assert hass.states.get("sensor.jbl_bar_1000_source").state == "idle"

    # Nichts läuft, TV-Eingang gewählt: Quelle bleibt TV
    bar.state.update(transport="STOPPED", selected="TV")
    await setup.runtime_data.async_refresh()
    assert hass.states.get(PLAYER).state == "idle"
    assert hass.states.get(PLAYER).attributes["source"] == "TV"


async def test_switches(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    await call(hass, "switch", "turn_on", "switch.jbl_bar_1000_nightmode")
    assert bar.commands("setPersonalListeningMode") == [{"status": "on"}]
    assert hass.states.get("switch.jbl_bar_1000_nightmode").state == "on"
    await call(hass, "switch", "turn_on", "switch.jbl_bar_1000_pure_voice")
    assert bar.commands("setPureVoiceState") == [{"purevoice_state": "1"}]
    await call(hass, "switch", "turn_off", "switch.jbl_bar_1000_smart_mode")
    assert bar.commands("setSmartMode") == [{"status": "off"}]
    await call(hass, "switch", "turn_off", "switch.jbl_bar_1000_feedback_tone")
    assert bar.commands("setFeedbackToneConfig") == [{"status": "off"}]
    assert hass.states.get("switch.jbl_bar_1000_feedback_tone").state == "off"
    await call(hass, "switch", "turn_off", "switch.jbl_bar_1000_power")
    assert bar.commands("setPowerState") == [{"power_state": "1"}]


async def test_smart_mode_full_payload(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    """Bar 1300 MK2 (#9): setSmartMode needs auto_mode_switch, manual_mode and status, manual_mode stays."""
    bar.smart_manual = 3
    setup.runtime_data._slow_due = True  # settings are read in the slow round
    await setup.runtime_data.async_refresh()
    await call(hass, "switch", "turn_off", "switch.jbl_bar_1000_smart_mode")
    assert bar.commands("setSmartMode") == [{"auto_mode_switch": 0, "manual_mode": 3, "status": "off"}]
    assert bar.state["smart"] == "off"
    assert hass.states.get("switch.jbl_bar_1000_smart_mode").state == "off"
    await call(hass, "switch", "turn_on", "switch.jbl_bar_1000_smart_mode")
    assert bar.commands("setSmartMode")[-1] == {"auto_mode_switch": 1, "manual_mode": 3, "status": "on"}
    assert hass.states.get("switch.jbl_bar_1000_smart_mode").state == "on"


async def test_eq(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    await call(hass, "select", "select_option", "select.jbl_bar_1000_eq_preset", option="VOCAL")
    sent = bar.commands("setActiveEQ")[-1]
    assert sent["active_eq_id"] == "2"
    assert sent["eq_payload"]["gain"] == [-5, 0, 0, 4, -2, 4, 0]
    assert hass.states.get("number.jbl_bar_1000_1000hz").state == "4.0"

    # Band ändern: übernimmt VOCAL ins eigene Preset und aktiviert es
    await call(hass, "number", "set_value", "number.jbl_bar_1000_125hz", value=-7.5)
    sent = bar.commands("setActiveEQ")[-1]
    assert sent["active_eq_id"] == "0"
    assert sent["eq_payload"]["gain"] == [-7.5, 0, 0, 4, -2, 4, 0]
    assert sent["eq_payload"]["fs"] == [125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0]
    assert hass.states.get("select.jbl_bar_1000_eq_preset").state == "CUSTOMIZE"
    assert hass.states.get("number.jbl_bar_1000_125hz").state == "-7.5"


EQ_HZ = (125, 250, 500, 1000, 2000, 4000, 8000)


async def test_scene_sets_all_eq_bands(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    """A scene sets all bands at the same moment: every band arrives, in one command."""
    assert await async_setup_component(hass, "homeassistant", {}) and await async_setup_component(hass, "scene", {})
    bar.answer_delay = 0.01
    goal = [1, 2, 3, 4, 5, 6, 7]
    states = {f"number.jbl_bar_1000_{hz}hz": {"state": str(gain)} for hz, gain in zip(EQ_HZ, goal, strict=True)}
    await hass.services.async_call("scene", "apply", {"entities": states}, blocking=True)
    await hass.async_block_till_done()
    sent = bar.commands("setActiveEQ")
    assert sent[-1]["eq_payload"]["gain"] == goal
    assert len(sent) == 1
    assert [hass.states.get(entity).state for entity in states] == [f"{gain:.1f}" for gain in goal]


async def test_scene_eq_bands_report_a_failure(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    """Every band of a failed common command reports the error, and the next command works."""
    bar.dropping = {"setActiveEQ"}
    calls = (call(hass, "number", "set_value", f"number.jbl_bar_1000_{hz}hz", value=3) for hz in EQ_HZ[:3])
    results = await asyncio.gather(*calls, return_exceptions=True)
    assert [type(result) for result in results] == [HomeAssistantError] * 3
    bar.dropping = set()
    await call(hass, "number", "set_value", "number.jbl_bar_1000_250hz", value=3)
    assert bar.commands("setActiveEQ")[-1]["eq_payload"]["gain"] == [0, 3, 0, 0, 0, 0, 0]


async def test_eq_change_survives_a_stale_read(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    """The bar shows a new EQ only about 4 s later: an earlier read neither undoes it nor loses it for the next band."""
    coordinator = setup.runtime_data
    bar.eq_stale_reads = 1
    await call(hass, "number", "set_value", "number.jbl_bar_1000_125hz", value=-7.5)
    await coordinator.async_refresh()  # settings read right after the change: the bar still reports the old EQ
    assert hass.states.get("number.jbl_bar_1000_125hz").state == "-7.5"
    assert hass.states.get("select.jbl_bar_1000_eq_preset").state == "CUSTOMIZE"

    # A second band builds on the first one, not on the stale answer
    await call(hass, "number", "set_value", "number.jbl_bar_1000_250hz", value=3)
    assert bar.commands("setActiveEQ")[-1]["eq_payload"]["gain"][:2] == [-7.5, 3]
    await coordinator.async_refresh()  # stale again
    assert hass.states.get("number.jbl_bar_1000_250hz").state == "3.0"
    await coordinator.async_refresh()  # the bar confirms
    assert hass.states.get("number.jbl_bar_1000_125hz").state == "-7.5"
    assert hass.states.get("number.jbl_bar_1000_250hz").state == "3.0"


async def test_eq_held_only_for_a_while(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    """If the bar still shows the old EQ after the settle time, the integration believes the bar."""
    coordinator = setup.runtime_data
    bar.eq_stale_reads = 5
    with patch("custom_components.jbl_bar.coordinator.time.monotonic", return_value=1000.0):
        await call(hass, "number", "set_value", "number.jbl_bar_1000_125hz", value=-7.5)
    with patch("custom_components.jbl_bar.coordinator.time.monotonic", return_value=1000.0 + EQ_SETTLE + 1):
        await coordinator.async_refresh()
    assert hass.states.get("select.jbl_bar_1000_eq_preset").state == "JBL SIGNATURE"
    assert hass.states.get("number.jbl_bar_1000_125hz").state == "0.0"


async def test_settings_ignored_in_standby(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    """In standby the bar answers setActiveEQ and setSleepTimer with success but keeps nothing: say so instead."""
    await call(hass, "switch", "turn_off", "switch.jbl_bar_1000_power")
    for domain, entity_id, data in (
        ("number", "number.jbl_bar_1000_125hz", {"value": 3}),
        ("select", "select.jbl_bar_1000_eq_preset", {"option": "VOCAL"}),
        ("select", "select.jbl_bar_1000_sleep_timer", {"option": "30"}),
    ):
        service = "set_value" if domain == "number" else "select_option"
        with pytest.raises(ServiceValidationError) as err:
            await call(hass, domain, service, entity_id, **data)
        assert err.value.translation_key == "standby"
    assert bar.commands("setActiveEQ") == []
    assert bar.commands("setSleepTimer") == []
    # Turning the sleep timer off asks nothing of the bar that it would ignore
    await call(hass, "select", "select_option", "select.jbl_bar_1000_sleep_timer", option="0")


async def test_eq_bands_share_the_app_range(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    """Every band goes from -12 to +12 dB like in the JBL One app, 125 Hz included (issue #14)."""
    for hz in (125, 250, 500, 1000, 2000, 4000, 8000):
        attributes = hass.states.get(f"number.jbl_bar_1000_{hz}hz").attributes
        assert (attributes["min"], attributes["max"]) == (-12, 12), hz
    await call(hass, "number", "set_value", "number.jbl_bar_1000_8000hz", value=12)
    assert bar.commands("setActiveEQ")[-1]["eq_payload"]["gain"][-1] == 12


async def test_settings(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    await call(hass, "number", "set_value", "number.jbl_bar_1000_audio_sync", value=120)
    assert bar.commands("setAudioSync") == [{"audio_sync": "120"}]
    assert hass.states.get("number.jbl_bar_1000_audio_sync").state == "120"

    await call(hass, "select", "select_option", "select.jbl_bar_1000_sleep_timer", option="30")
    assert bar.commands("setSleepTimer") == [{"sleep_timer": 1800}]
    state = hass.states.get("select.jbl_bar_1000_sleep_timer")
    assert state.state == "30"
    assert state.attributes["remaining_minutes"] == 30

    await call(hass, "button", "press", "button.jbl_bar_1000_atmos")
    assert bar.commands("sendAppController")[-1] == {"key_pressed": "keyAtmosLevel"}
    await call(hass, "button", "press", "button.jbl_bar_1000_moment")
    assert bar.commands("sendAppController")[-1] == {"key_pressed": "smart_triger"}
    await call(hass, "button", "press", "button.jbl_bar_1000_hdmi")
    assert bar.commands("sendAppController")[-1] == {"key_pressed": "source-hdmi-switch"}


async def test_hdmi_inputs(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    """One button per HDMI input (disabled by default); the source select keeps showing them as "hdmi"."""
    registry = er.async_get(hass)
    for number in (1, 2, 3):
        entity_id = f"button.jbl_bar_1000_hdmi_{number}"
        assert registry.async_get(entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION
        registry.async_update_entity(entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload(setup.entry_id)
    await hass.async_block_till_done()

    await call(hass, "button", "press", "button.jbl_bar_1000_hdmi_2")
    assert bar.commands("setMediaSource") == [{"media_source": "HDMI2"}]
    assert hass.states.get("select.jbl_bar_1000_source").state == "hdmi"
    assert hass.states.get("sensor.jbl_bar_1000_source").state == "hdmi_2"
    await setup.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("select.jbl_bar_1000_source").state == "hdmi"
    assert hass.states.get("sensor.jbl_bar_1000_source").state == "hdmi_2"


async def test_source_sensor_names_the_hdmi_input(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    """#7: the source sensor shows which HDMI input is selected; without a number from the bar it stays "hdmi"."""
    sensor = "sensor.jbl_bar_1000_source"
    assert hass.states.get(sensor).attributes["options"] == [
        "tv",
        "hdmi",
        "hdmi_1",
        "hdmi_2",
        "hdmi_3",
        "bluetooth",
        "idle",
        "other",
    ]
    bar.state["source"] = bar.state["selected"] = "HDMI3"
    await setup.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(sensor).state == "hdmi_3"
    # The select's HDMI goes to the last used input: the number is unknown until the bar reports it
    await call(hass, "select", "select_option", "select.jbl_bar_1000_source", option="hdmi")
    assert bar.commands("setMediaSource")[-1] == {"media_source": "HDMI"}
    assert hass.states.get(sensor).state == "hdmi"
    bar.state["source"] = bar.state["selected"] = "HDMI1"
    await setup.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(sensor).state == "hdmi_1"
    # A bar that reports plain HDMI
    bar.state["source"] = bar.state["selected"] = "HDMI"
    await setup.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(sensor).state == "hdmi"
    # Leaving HDMI forgets the number
    await call(hass, "select", "select_option", "select.jbl_bar_1000_source", option="tv")
    assert hass.states.get(sensor).state == "tv"


async def test_error_is_readable(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    bar.unknown.add("setPersonalListeningMode")
    with pytest.raises(HomeAssistantError, match="did not accept") as err:
        await call(hass, "switch", "turn_on", "switch.jbl_bar_1000_nightmode")
    assert err.value.translation_key == "command_failed"
    assert hass.states.get("switch.jbl_bar_1000_nightmode").state == "off"


async def test_eq_band_out_of_range(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    """Ein Band, das die Bar nicht hat, darf keinen IndexError werfen."""
    with pytest.raises(JBLBarError, match="no band 8"):
        await setup.runtime_data.async_set_eq_band(7, 1.0)
    with pytest.raises(JBLBarError, match="no band 0"):
        await setup.runtime_data.async_set_eq_band(-1, 1.0)
    assert bar.commands("setActiveEQ") == []


async def test_start_in_standby_reads_settings(hass: HomeAssistant, bar: FakeBar) -> None:
    """Startet HA, während die Bar im Standby ist, sind Einstellungen und Rear-Akkus trotzdem da."""
    bar.state["power"] = "1"
    entry = MockConfigEntry(domain=DOMAIN, unique_id="02:00:00:00:00:01", data={CONF_HOST: HOST}, title="JBL BAR 1000")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(PLAYER).state == "off"
    assert hass.states.get("sensor.jbl_bar_1000_left_battery").state not in ("unavailable", "unknown")


async def test_standby_polls_only_power(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    """Im Standby fragt HA meist nur den Ein/Aus-Zustand; nach dem Einschalten sofort alles inkl. Einstellungen."""
    coordinator = setup.runtime_data
    bar.state["power"] = "1"
    await coordinator.async_refresh()
    assert hass.states.get(PLAYER).state == "off"
    coordinator._cycle = 1  # zwischen zwei langsamen Runden
    bar.calls.clear()
    await coordinator.async_refresh()
    assert [name for name, _ in bar.calls] == ["getPowerState"]
    bar.state["power"] = "0"
    bar.calls.clear()
    await coordinator.async_refresh()
    names = [name for name, _ in bar.calls]
    assert "getPlayerStatus" in names and ("soap", "GetInfoEx") in bar.calls
    assert "getSmartMode" in names  # Einstellungen gleich mit
    assert hass.states.get(PLAYER).state == "playing"


async def test_select_source_by_name(hass: HomeAssistant, bar: FakeBar, setup) -> None:
    """Upper or lower case does not matter, single HDMI inputs work, a source the bar does not have is an error."""
    player = "media_player.jbl_bar_1000"
    for source in ("bluetooth", "hdmi", "HDMI2", "TV"):
        await hass.services.async_call(
            "media_player", "select_source", {"entity_id": player, "source": source}, blocking=True
        )
    sent = [{"media_source": key} for key in ("BT", "HDMI", "HDMI2", "TV")]
    assert bar.commands("setMediaSource") == sent
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            "media_player", "select_source", {"entity_id": player, "source": "Radio"}, blocking=True
        )
    assert err.value.translation_key == "unknown_source"
    assert bar.commands("setMediaSource") == sent
    assert hass.states.get(player).attributes["source"] == "TV"


async def test_max_volume_rescales_media_player(hass: HomeAssistant, bar: FakeBar, setup: MockConfigEntry) -> None:
    """With a maximum volume the player's slider spans 0 to it; the number entity stays in device percent."""
    hass.config_entries.async_update_entry(setup, options={CONF_MAX_VOLUME: 40})
    await hass.async_block_till_done()

    await call(hass, "media_player", "volume_set", PLAYER, volume_level=0.5)
    assert "<DesiredVolume>20</DesiredVolume>" in bar.soap_bodies["SetVolume"]
    state = hass.states.get(PLAYER)
    assert state.attributes["volume_level"] == 0.5
    assert state.attributes["device_volume"] == 20
    assert hass.states.get("number.jbl_bar_1000_volume").state == "20"

    # One step is still 3 points of the bar, as one press on the remote
    await call(hass, "media_player", "volume_up", PLAYER)
    assert "<DesiredVolume>23</DesiredVolume>" in bar.soap_bodies["SetVolume"]
    await call(hass, "media_player", "volume_down", PLAYER)
    await call(hass, "media_player", "volume_down", PLAYER)
    assert "<DesiredVolume>17</DesiredVolume>" in bar.soap_bodies["SetVolume"]

    # The number entity sets device percent, not the rescaled value
    await call(hass, "number", "set_value", "number.jbl_bar_1000_volume", value=30)
    assert "<DesiredVolume>30</DesiredVolume>" in bar.soap_bodies["SetVolume"]
    assert hass.states.get(PLAYER).attributes["volume_level"] == 0.75


async def test_volume_above_max_is_left_alone(hass: HomeAssistant, bar: FakeBar, setup: MockConfigEntry) -> None:
    """Set louder in the app or by remote: the slider shows 100 %, the bar keeps its volume."""
    hass.config_entries.async_update_entry(setup, options={CONF_MAX_VOLUME: 40})
    bar.state["vol"] = 60
    await setup.runtime_data.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(PLAYER)
    assert state.attributes["volume_level"] == 1.0
    assert state.attributes["device_volume"] == 60
    assert ("soap", "SetVolume") not in bar.calls


async def test_full_range_step(hass: HomeAssistant, bar: FakeBar, setup: MockConfigEntry) -> None:
    """Without the option nothing changes: 3 points per step."""
    assert hass.states.get(PLAYER).attributes["volume_level"] == 0.48
    await call(hass, "media_player", "volume_up", PLAYER)
    assert "<DesiredVolume>51</DesiredVolume>" in bar.soap_bodies["SetVolume"]


async def test_new_max_volume_redraws_without_reload(hass: HomeAssistant, bar: FakeBar, setup: MockConfigEntry) -> None:
    coordinator = setup.runtime_data
    assert hass.states.get(PLAYER).attributes["volume_level"] == 0.48
    calls = len(bar.calls)
    hass.config_entries.async_update_entry(setup, options={CONF_MAX_VOLUME: 50})
    await hass.async_block_till_done()
    assert hass.states.get(PLAYER).attributes["volume_level"] == 0.96
    assert setup.runtime_data is coordinator
    assert len(bar.calls) == calls  # redrawn from the known state, nothing asked


async def test_max_volume_entity(hass: HomeAssistant, bar: FakeBar, setup: MockConfigEntry) -> None:
    """The maximum volume on the device page (Configuration) is the option itself, without a reload."""
    entity_id = "number.jbl_bar_1000_max_volume"
    entry = er.async_get(hass).async_get(entity_id)
    assert entry is not None and entry.entity_category is EntityCategory.CONFIG
    state = hass.states.get(entity_id)
    assert state.state == "100"
    assert (state.attributes["min"], state.attributes["max"], state.attributes["step"]) == (1, 100, 1)

    coordinator = setup.runtime_data
    calls = len(bar.calls)
    await call(hass, "number", "set_value", entity_id, value=50)
    assert setup.options[CONF_MAX_VOLUME] == 50
    assert setup.runtime_data is coordinator
    assert len(bar.calls) == calls
    assert hass.states.get(entity_id).state == "50"
    assert hass.states.get(PLAYER).attributes["volume_level"] == 0.96

    # Set in the options flow: the entity follows; other options stay
    hass.config_entries.async_update_entry(setup, options={**setup.options, CONF_MAX_VOLUME: 40})
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "40"


async def test_max_volume_entity_keeps_other_options(hass: HomeAssistant, setup: MockConfigEntry) -> None:
    hass.config_entries.async_update_entry(setup, options={"announce_volume": 25})
    await call(hass, "number", "set_value", "number.jbl_bar_1000_max_volume", value=60)
    assert setup.options == {"announce_volume": 25, CONF_MAX_VOLUME: 60}


async def test_max_volume_entity_available_while_bar_is_not(
    hass: HomeAssistant, bar: FakeBar, setup: MockConfigEntry
) -> None:
    bar.reachable = False
    for _ in range(3):
        await setup.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(PLAYER).state == "unavailable"
    assert hass.states.get("number.jbl_bar_1000_max_volume").state == "100"
