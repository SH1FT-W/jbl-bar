"""Daten der Bar sammeln: schneller Zustand alle 10 s, Einstellungen jede Minute, Ereignisse per UPnP."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
import logging
import re
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    JBLBarClient,
    JBLBarCommandError,
    JBLBarConnectionError,
    JBLBarError,
    MediaInfo,
    format_stream_info,
    parse_harman_state,
)
from .const import (
    ANNOUNCE_MAX,
    ANNOUNCE_POLL,
    ANNOUNCE_SOURCE_TIMEOUT,
    ANNOUNCE_START_TIMEOUT,
    BATTERY_MODELS,
    DOMAIN,
    EQ_CUSTOM_ID,
    EQ_SETTLE,
    EVENT_RETRY,
    EVENT_TIMEOUT,
    MAX_MISSES,
    PLAY_MEDIUM,
    SCAN_INTERVAL,
    SLOW_EVERY,
    SOURCE_ALIASES,
    SOURCES,
)

_LOGGER = logging.getLogger(__name__)

type JBLBarConfigEntry = ConfigEntry[JBLBarCoordinator]


@dataclass(slots=True)
class EqPreset:
    """Ein EQ-Preset der Bar (`eq_id` "0" = eigenes)."""

    eq_id: str
    name: str
    band: int
    payload: dict[str, Any]

    @property
    def gains(self) -> list[float]:
        return [float(g) for g in self.payload.get("gain", [])]


@dataclass(slots=True)
class JBLBarState:
    """Alles, was die Entitäten zeigen. Felder bleiben None, solange die Bar nichts dazu gesagt hat."""

    power: bool | None = None
    volume: int | None = None
    muted: bool | None = None
    player_status: str | None = None
    source: str | None = None
    # Number of the selected HDMI input (1-3) while the source is HDMI and the bar names it, else None
    hdmi_input: int | None = None
    streaming: bool | None = None
    atmos_active: bool | None = None
    media: MediaInfo = field(default_factory=MediaInfo)
    eq_presets: dict[str, EqPreset] = field(default_factory=dict)
    eq_active_id: str | None = None
    night_mode: bool | None = None
    smart_mode: bool | None = None
    # Manual sound mode (1 Standard, 2 Music, 3 Movie) on bars whose getSmartMode reports it (bar 1300 MK2), else None
    smart_manual_mode: int | None = None
    smart_manual_modes: list[int] = field(default_factory=list)
    pure_voice: bool | None = None
    feedback_tone: bool | None = None
    audio_sync: int | None = None
    atmos_level: int | None = None
    broadcast: str | None = None
    deep_sleep: bool | None = None
    power_on_minutes: int | None = None
    playback_minutes: int | None = None
    rears: dict[str, dict[str, Any]] = field(default_factory=dict)
    rear_volume: int | None = None
    sleep_timer: int | None = None
    sleep_remaining: int | None = None
    audio_format: str | None = None
    stream_info: dict[str, Any] = field(default_factory=dict)

    @property
    def current_audio_format(self) -> str | None:
        """Incoming audio format; none in standby. The last one is kept, the bar only reports it when it changes."""
        return None if self.power is False else self.audio_format

    @property
    def eq_gains(self) -> list[float]:
        """Verstärkung der Bänder des aktiven Presets."""
        preset = self.eq_presets.get(self.eq_active_id or "")
        return preset.gains if preset else []


@dataclass(slots=True)
class EqBatch:
    """EQ bands set at the same moment (a scene, several entities as target): one common command."""

    gains: dict[int, float] = field(default_factory=dict)
    waiting: int = 0
    sent: bool = False
    error: JBLBarError | None = None


@dataclass(slots=True)
class AnnounceRestore:
    """What an announcement changed and has to put back afterwards."""

    power_off: bool = False
    source: str | None = None
    volume: int | None = None
    mute: bool = False


def _on(value: Any) -> bool:
    return str(value).lower() in ("on", "1", "true")


def _int(value: Any) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _dicts(value: Any) -> list[dict[str, Any]]:
    """Liste aus einer Antwort der Bar; fehlt sie oder enthält sie Fremdes, zählen nur die Objekte darin."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _prod_value(answer: dict[str, Any], key: str) -> str | None:
    """One value of getProdSetting: the app reads it from the top level, group notifications nest it in prod_setting."""
    nested = answer.get("prod_setting")
    value = (nested if isinstance(nested, dict) else answer).get(key)
    return None if value in (None, "") else str(value)


def _hdmi_input(raw: Any) -> int | None:
    """HDMI1/HDMI2/HDMI3 → 1/2/3; plain HDMI (the last used input) and everything else → None."""
    match = re.fullmatch(r"HDMI([1-3])", str(raw or "").upper())
    return int(match.group(1)) if match else None


def _source(raw: Any) -> str | None:
    if not raw:
        return None
    value = str(raw).upper()
    return SOURCE_ALIASES.get(value, value)


class JBLBarCoordinator(DataUpdateCoordinator[JBLBarState]):
    """Fragt die Bar ab und schickt Änderungen hin."""

    config_entry: JBLBarConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: JBLBarConfigEntry, client: JBLBarClient, device: dict[str, Any]
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL,
            request_refresh_debouncer=Debouncer(hass, _LOGGER, cooldown=1.0, immediate=False),
        )
        self.client = client
        self.device = device
        # Befehle, die diese Bar nicht kennt – werden nicht mehr gefragt, ihre Entitäten nicht angelegt.
        self.unsupported: set[str] = set()
        # What the bar reports in getFeatureSupport (raw, also part of the diagnostics).
        self.features: dict[str, Any] = {}
        # Model from the UPnP device description; None until it could be read.
        self.model: str | None = None
        self._cycle = 0
        self._slow_due = True
        self._standby = False
        self._sid: str | None = None
        self._misses = 0
        self._settings_failed = False
        # Registry-ID der Bar – die Rear-Speaker hängen daran.
        self.device_id: str | None = None
        # IP-Adressen, von denen NOTIFYs der Bar angenommen werden (der Host kann auch ein Name sein).
        self.host_ips: frozenset[str] = frozenset({client.host})
        # Monotonic time of the last lookup of host_ips (limits lookups triggered by NOTIFYs from unknown IPs).
        self.host_ips_resolved = 0.0
        # One playback at a time: held from the start of an announcement until its restore is done.
        self._playback_lock = asyncio.Lock()
        # Last EQ sent (monotonic deadline, active ID, gains): reads that still show an older EQ are skipped until then
        self._eq_sent: tuple[float, str, list[float]] | None = None
        self._eq_batch: EqBatch | None = None  # bands waiting to be sent
        self._eq_lock = asyncio.Lock()

    @property
    def unique_id(self) -> str:
        return str(self.config_entry.unique_id)

    def supports(self, command: str) -> bool:
        return command not in self.unsupported

    def has_feature(self, name: str) -> bool:
        """Whether getFeatureSupport lists a feature; the app shows Broadcast and Deep Sleep only then."""
        feature = self.features.get(name)
        return isinstance(feature, dict) and str(feature.get("support")).lower() == "true"

    @property
    def has_rears(self) -> bool:
        """Whether the bar comes with detachable rear speakers.

        A bar without them (bar 300, issue #14) still answers getRearSpeakerStatus (no rears) and
        getRearSpeakerVolume (a level that means nothing), so the commands alone do not tell. Bars with rears report
        the feature `rear_speaker_status` (bar 1000, 1000 MK2, 1300 MK2); a listed rear counts as well, in case a
        firmware leaves the feature out.
        """
        return self.has_feature("rear_speaker_status") or bool(self.data and self.data.rears)

    @property
    def events_subscribed(self) -> bool:
        return self._sid is not None

    # ---------- Abfragen ----------

    async def _ask(self, command: str, payload: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Ein Lese-Befehl; None bei unbekanntem Befehl oder kurzem Fehler (alter Wert bleibt dann stehen)."""
        if command in self.unsupported:
            return None
        try:
            return await self.client.command(command, payload)
        except JBLBarCommandError as err:
            if "unknown command" in str(err):
                _LOGGER.debug("%s: the bar does not know %s", self.client.host, command)
                self.unsupported.add(command)
            else:
                _LOGGER.debug("%s", err)
            return None

    async def _async_update_data(self) -> JBLBarState:
        state = replace(self.data) if self.data else JBLBarState()
        slow = self._slow_due or self._cycle % SLOW_EVERY == 0
        self._cycle += 1
        self._slow_due = False
        try:
            power = await self.client.command("getPowerState")
            # Achtung, verdreht: "0" = an, "1" = Standby (an der Bar 1000 ausprobiert, 07.10.2026).
            state.power = str(power.get("power_state")) == "0"
            if not state.power:
                # Standby: keine Wiedergabe abfragen, Einstellungen (u. a. Rear-Akkus) nur im langsamen Takt –
                # sonst bleiben sie nach einem HA-Neustart im Standby „nicht verfügbar“.
                self._misses = 0
                self._standby = True
                # Nothing plays in standby; the bar is not asked, so the last answer would stay forever
                state.streaming = state.atmos_active = False
                if slow:
                    await self._refresh_settings(state)
                return state
            if self._standby:
                # Gerade eingeschaltet: Einstellungen sofort lesen
                self._standby = False
                slow = True
            player, streaming, selected = await asyncio.gather(
                self.client.command("getPlayerStatus"),
                self._ask("getStreamingStatus"),
                self._ask("getMediaSourceStatus"),
            )
            if slow:
                await self._refresh_settings(state)
        except JBLBarError as err:
            self._slow_due = self._slow_due or slow
            # Beim Wechsel in den Standby bricht die Bar gern eine Verbindung ab – ein Aussetzer zählt nicht,
            # erst der zweite in Folge macht die Entitäten „nicht verfügbar“.
            if self.data is not None and self._misses < MAX_MISSES:
                self._misses += 1
                _LOGGER.debug("%s: dropout %s, keeping the last state: %s", self.client.host, self._misses, err)
                return self.data
            # A battery powered speaker that does not answer is asleep: off, like a bar in standby
            if self.data is not None and isinstance(err, JBLBarConnectionError) and self.model in BATTERY_MODELS:
                self._standby = True
                state.power = state.streaming = state.atmos_active = False
                return state
            key = "unreachable" if isinstance(err, JBLBarConnectionError) else "update_failed"
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key=key, translation_placeholders={"error": str(err)}
            ) from err
        self._misses = 0

        state.volume = _int(player.get("vol"))
        state.muted = _on(player.get("mute"))
        state.player_status = player.get("status")
        if streaming and isinstance(streaming.get("status"), dict):
            info = streaming["status"]
            state.source = _source(info.get("source"))
            state.hdmi_input = _hdmi_input(info.get("source"))
            state.streaming = _on(info.get("is_streaming"))
            state.atmos_active = _on(info.get("is_atmos"))
        # Gewählter Eingang – auch wenn gerade nichts ankommt (dann meldet getStreamingStatus nur IDLE).
        if selected and selected.get("media_source"):
            state.source = _source(selected["media_source"])
            state.hdmi_input = _hdmi_input(selected["media_source"])
        try:
            state.media = await self.client.media_info()
        except JBLBarError as err:
            _LOGGER.debug("GetInfoEx: %s", err)
        return state

    async def _refresh_settings(self, state: JBLBarState) -> None:
        """Read the settings. The bar answered the state just before, so a dropout here keeps the last settings.

        Not at the first read: entities are created from what the bar reports, so setup has to try again instead.
        """
        try:
            await self._update_settings(state)
        except JBLBarConnectionError as err:
            if self.data is None:
                raise
            _LOGGER.debug("%s: settings not read, keeping the last ones: %s", self.client.host, err)
            # Once more at the next poll, after that at the usual pace
            self._slow_due = not self._settings_failed
            self._settings_failed = True
        else:
            self._settings_failed = False

    async def _update_settings(self, state: JBLBarState) -> None:
        if not self.features and (answer := await self._ask("getFeatureSupport")):
            features = answer.get("feature_support")
            self.features = features if isinstance(features, dict) else {}
        if self.model is None:
            # Setup does not depend on it: unread, the device is treated like a bar and asked again next time
            try:
                self.model = await self.client.model_name()
            except JBLBarError as err:
                _LOGGER.debug("%s: model not read: %s", self.client.host, err)
        if self.has_feature("flex_listening") and (flex := await self._ask("getProdSetting", {"FlexListening": ""})):
            state.broadcast = _prod_value(flex, "FlexListening")
        if self.has_feature("deep_sleep") and (sleep := await self._ask("getProdSetting", {"DeepSleep": ""})):
            value = _prod_value(sleep, "DeepSleep")
            state.deep_sleep = None if value is None else value == "1"
        if self.has_feature("product_usage_time") and (answer := await self._ask("getProductUsage")):
            usage = answer.get("product_usage")
            if isinstance(usage, dict):
                state.power_on_minutes = _int(usage.get("power_on_duration"))
                state.playback_minutes = _int(usage.get("playback_duration"))
        commands = (
            "getEQList",
            "getPersonalListeningMode",
            "getSmartMode",
            "getPureVoiceState",
            "getFeedbackToneConfig",
            "getAudioSync",
            "getAtmosLevel",
            "getRearSpeakerStatus",
            "getRearSpeakerVolume",
            "getSleepTimer",
        )
        answers = dict(zip(commands, await asyncio.gather(*(self._ask(c) for c in commands)), strict=True))

        if (eq := answers["getEQList"]) is not None:
            presets = {
                str(item.get("eq_id")): EqPreset(
                    eq_id=str(item.get("eq_id")),
                    name=str(item.get("eq_name") or f"Preset {item.get('eq_id')}"),
                    band=_int(item.get("band")) or 7,
                    payload=dict(item["eq_payload"]) if isinstance(item.get("eq_payload"), dict) else {},
                )
                for item in _dicts(eq.get("eq_list"))
                if item.get("eq_id") is not None
            }
            active_id = str(eq.get("active_eq_id", EQ_CUSTOM_ID))
            if self._eq_still_settling(presets, active_id):
                # Keep what was sent and read again at the next poll
                self._slow_due = True
            else:
                self._eq_sent = None
                state.eq_presets = presets
                state.eq_active_id = active_id
        if (night := answers["getPersonalListeningMode"]) is not None:
            state.night_mode = _on(night.get("status"))
        if (smart := answers["getSmartMode"]) is not None:
            state.smart_mode = _on(smart.get("status"))
            state.smart_manual_mode = _int(smart.get("manual_mode"))
            modes = smart.get("support_manual_modes")
            state.smart_manual_modes = [m for m in map(_int, modes) if m is not None] if isinstance(modes, list) else []
        if (voice := answers["getPureVoiceState"]) is not None:
            state.pure_voice = _on(voice.get("purevoice_state"))
        if (tone := answers["getFeedbackToneConfig"]) is not None:
            state.feedback_tone = _on(tone.get("status"))
        if (sync := answers["getAudioSync"]) is not None:
            state.audio_sync = _int(sync.get("audio_sync"))
        if (atmos := answers["getAtmosLevel"]) is not None:
            state.atmos_level = _int(atmos.get("atmos_level")) if _on(atmos.get("status")) else 0
        if (rears := answers["getRearSpeakerStatus"]) is not None:
            state.rears = {str(r.get("channel")): r for r in _dicts(rears.get("rears")) if r.get("channel")}
        if (rear_volume := answers["getRearSpeakerVolume"]) is not None:
            state.rear_volume = _int(rear_volume.get("volume"))
        if (sleep := answers["getSleepTimer"]) is not None:
            state.sleep_timer = _int(sleep.get("sleep_timer"))
            state.sleep_remaining = _int(sleep.get("remain_time"))

    def _eq_still_settling(self, presets: dict[str, EqPreset], active_id: str) -> bool:
        """Whether a read shows an older EQ than the one just sent: the bar reports a new EQ only ~4 s later."""
        if self._eq_sent is None or time.monotonic() >= self._eq_sent[0]:
            return False
        _deadline, sent_id, sent_gains = self._eq_sent
        preset = presets.get(active_id)
        return active_id != sent_id or preset is None or preset.gains != sent_gains

    def _remember_eq(self, eq_id: str, gains: list[float]) -> None:
        self._eq_sent = (time.monotonic() + EQ_SETTLE, eq_id, [float(gain) for gain in gains])

    # ---------- Schreiben ----------

    async def _write(self, action: Callable[[], Awaitable[Any]], change: Callable[[JBLBarState], None]) -> None:
        """Befehl schicken, Zustand sofort anpassen und gleich danach frisch lesen (inkl. Einstellungen)."""
        await action()
        if self.data is not None:
            state = replace(self.data)
            change(state)
            self.async_set_updated_data(state)
        self._slow_due = True
        await self.async_request_refresh()

    def _set(self, **values: Any) -> Callable[[JBLBarState], None]:
        def apply(state: JBLBarState) -> None:
            for key, value in values.items():
                setattr(state, key, value)

        return apply

    async def async_set_power(self, on: bool) -> None:
        async def action() -> None:
            await self.client.command("setPowerState", {"power_state": "0" if on else "1"})

        await self._write(action, self._set(power=on))

    async def async_set_volume(self, percent: int) -> None:
        await self._write(lambda: self.client.set_volume(percent), self._set(volume=percent))

    async def async_set_mute(self, mute: bool) -> None:
        await self._write(lambda: self.client.set_mute(mute), self._set(muted=mute))

    async def async_set_source(self, source: str) -> None:
        await self._write(
            lambda: self.client.command("setMediaSource", {"media_source": source}),
            self._set(source=_source(source), hdmi_input=_hdmi_input(source)),
        )

    async def async_press(self, key: str) -> None:
        await self._write(lambda: self.client.key(key), lambda _state: None)

    async def async_set_switch(self, key: str, on: bool) -> None:
        """Nachtmodus, Smart Mode, PureVoice, Bestätigungstöne."""
        commands: dict[str, tuple[str, dict[str, Any]]] = {
            "night_mode": ("setPersonalListeningMode", {"status": "on" if on else "off"}),
            "smart_mode": ("setSmartMode", {"status": "on" if on else "off"}),
            "pure_voice": ("setPureVoiceState", {"purevoice_state": "1" if on else "0"}),
            "feedback_tone": ("setFeedbackToneConfig", {"status": "on" if on else "off"}),
            "deep_sleep": ("setProdSetting", {"DeepSleep": "1" if on else "0"}),
        }
        if key == "smart_mode" and self.data is not None and self.data.smart_manual_mode is not None:
            # Bar 1300 MK2 (#9): rejects setSmartMode as "unknown command" unless all three fields are sent
            payload = {"auto_mode_switch": int(on), "manual_mode": self.data.smart_manual_mode}
            commands[key] = ("setSmartMode", payload | {"status": "on" if on else "off"})
        command, payload = commands[key]
        await self._write(lambda: self.client.command(command, payload), self._set(**{key: on}))

    async def async_set_sound_mode(self, mode: int) -> None:
        """Manual sound mode (bar 1300 MK2): a manual mode only plays with smart mode off, so this turns it off."""
        payload = {"auto_mode_switch": 0, "manual_mode": mode, "status": "off"}
        await self._write(
            lambda: self.client.command("setSmartMode", payload), self._set(smart_mode=False, smart_manual_mode=mode)
        )

    async def async_set_audio_sync(self, value: int) -> None:
        await self._write(
            lambda: self.client.command("setAudioSync", {"audio_sync": str(value)}), self._set(audio_sync=value)
        )

    async def async_set_rear_volume(self, value: int) -> None:
        await self._write(
            lambda: self.client.command("setRearSpeakerVolume", {"volume": str(value)}),
            self._set(rear_volume=value),
        )

    async def async_set_sleep_timer(self, minutes: int) -> None:
        await self._write(
            lambda: self.client.command("setSleepTimer", {"sleep_timer": minutes * 60}),
            self._set(sleep_timer=minutes * 60, sleep_remaining=minutes * 60),
        )

    async def async_set_broadcast(self, value: str) -> None:
        """Broadcast of detached rear speakers: "0" off, "1" mono, "2" stereo."""
        await self._write(
            lambda: self.client.command("setProdSetting", {"FlexListening": value}), self._set(broadcast=value)
        )

    async def async_set_eq_preset(self, eq_id: str) -> None:
        preset = self.data.eq_presets.get(eq_id) if self.data else None
        if preset is None:
            raise JBLBarError(f"EQ preset {eq_id} not found on the bar")
        payload = {"active_eq_id": eq_id, "band": preset.band, "eq_payload": preset.payload}

        async def action() -> None:
            await self.client.command("setActiveEQ", payload)
            self._remember_eq(eq_id, preset.gains)

        await self._write(action, self._set(eq_active_id=eq_id))

    async def async_set_eq_band(self, index: int, gain: float) -> None:
        """One band. The bar only takes all bands at once, so bands set at the same moment share a command.

        Each on its own would send the others' old values, and only the last band of a scene would arrive.
        """
        if (batch := self._eq_batch) is None:
            batch = self._eq_batch = EqBatch()
        batch.gains[index] = gain
        batch.waiting += 1
        try:
            await asyncio.sleep(0)  # let the other bands of the same scene join
            async with self._eq_lock:
                await self._send_eq_batch(batch)
        finally:
            batch.waiting -= 1
            if not batch.waiting and self._eq_batch is batch:
                self._eq_batch = None  # cancelled before sending: nothing may be left for a later band

    async def _send_eq_batch(self, batch: EqBatch) -> None:
        """Send the common command once; every band of the batch gets its result."""
        if batch.sent:
            if batch.error is not None:
                raise batch.error
            return
        if self._eq_batch is batch:
            self._eq_batch = None
        try:
            await self._set_eq_bands(batch.gains)
        except JBLBarError as err:
            batch.error = err
            batch.sent = True
            raise
        batch.sent = True  # not when cancelled: then the next band of the batch sends it

    async def _set_eq_bands(self, changes: dict[int, float]) -> None:
        """Copy the bands of the active preset into the custom one, change some of them and activate it."""
        if self.data is None:
            return
        source = self.data.eq_presets.get(self.data.eq_active_id or "")
        custom = self.data.eq_presets.get(EQ_CUSTOM_ID)
        base = source or custom
        if base is None:
            raise JBLBarError("the bar reported no EQ data")
        gains = base.gains
        for index, gain in changes.items():
            if not 0 <= index < len(gains):
                raise JBLBarError(f"the bar's EQ has {len(gains)} bands, no band {index + 1}")
            gains[index] = gain
        frequencies = list((custom or base).payload.get("fs") or [125, 250, 500, 1000, 2000, 4000, 8000])
        eq_payload = {"fs": [float(f) for f in frequencies], "gain": gains}
        payload = {"active_eq_id": EQ_CUSTOM_ID, "band": len(gains), "eq_payload": eq_payload}

        def change(state: JBLBarState) -> None:
            presets = dict(state.eq_presets)
            name = custom.name if custom else "CUSTOMIZE"
            presets[EQ_CUSTOM_ID] = EqPreset(EQ_CUSTOM_ID, name, len(gains), eq_payload)
            state.eq_presets = presets
            state.eq_active_id = EQ_CUSTOM_ID

        async def action() -> None:
            await self.client.command("setActiveEQ", payload)
            self._remember_eq(EQ_CUSTOM_ID, gains)

        await self._write(action, change)

    # ---------- Playback and announcements (UPnP AVTransport) ----------

    async def async_play_url(self, url: str, mime: str, title: str) -> None:
        """Play a URL; the bar switches to network playback and stays there."""
        async with self._playback_lock:
            await self._write(lambda: self.client.play_url(url, mime, title), lambda _state: None)

    async def async_announce(self, url: str, mime: str, title: str, volume: int | None) -> None:
        """Play an announcement, then put source, volume, mute and standby back in the background.

        Returns once the bar accepted the announcement, so errors reach the caller. The restore runs as a
        background task and holds the playback lock until it is done, so a second announcement waits for it.
        """
        await self._playback_lock.acquire()
        restore = AnnounceRestore()
        try:
            restore = await self._announce_restore()
            await self._start_announcement(restore, url, mime, title, volume)
        except BaseException:
            try:
                await self._restore_after_announcement(restore)
            finally:
                self._playback_lock.release()
            raise
        self.config_entry.async_create_background_task(
            self.hass, self._finish_announcement(restore), f"{DOMAIN}_announce_{self.client.host}"
        )

    async def _announce_restore(self) -> AnnounceRestore:
        """What to put back after an announcement: power and source read fresh from the bar (volume and mute follow
        at start). The polled state may still show a previous announcement; it only counts if a read fails."""
        power, source = self.data.power, self.data.source
        try:
            power = str((await self.client.command("getPowerState")).get("power_state")) == "0"
        except JBLBarError as err:
            _LOGGER.debug("Announcement on %s: power state not read: %s", self.client.host, err)
        if selected := await self._ask("getMediaSourceStatus"):
            source = _source(selected.get("media_source")) or source
        return AnnounceRestore(
            power_off=power is False,
            # Only TV, HDMI and Bluetooth can be selected again with setMediaSource
            source=source if source in SOURCES else None,
        )

    async def _start_announcement(
        self, restore: AnnounceRestore, url: str, mime: str, title: str, volume: int | None
    ) -> None:
        """Wake the bar, read volume and mute fresh, unmute, set the announcement volume and start playback.

        Volume and mute are read now and not taken from the polled state: in standby they are never polled (after
        a restart they are unknown), and during a previous announcement the poll may have seen its values.
        """
        if restore.power_off:
            await self.client.command("setPowerState", {"power_state": "0"})
        current_volume, current_mute = self.data.volume, self.data.muted
        try:
            player = await self.client.command("getPlayerStatus")
        except JBLBarError as err:
            _LOGGER.debug("Announcement on %s: volume not read: %s", self.client.host, err)
        else:
            current_volume, current_mute = _int(player.get("vol")), _on(player.get("mute"))
        if current_mute:
            restore.mute = True
            await self.client.set_mute(False)
        # Unknown volume (read failed after a restart in standby): keep it, it could not be put back afterwards
        if volume is not None and current_volume is not None and volume != current_volume:
            restore.volume = current_volume
            await self.client.set_volume(volume)
        await self.client.play_url(url, mime, title)

    async def _finish_announcement(self, restore: AnnounceRestore) -> None:
        try:
            await self._wait_for_announcement_end()
            await self._restore_after_announcement(restore)
        finally:
            self._playback_lock.release()

    async def _wait_for_announcement_end(self) -> None:
        """Wait until the bar has played the announcement (transport leaves PLAYING) or a timeout hits."""
        loop = self.hass.loop
        start = loop.time()
        started = False
        while True:
            await asyncio.sleep(ANNOUNCE_POLL)
            elapsed = loop.time() - start
            try:
                transport = (await self.client.media_info()).transport_state
            except JBLBarError as err:
                _LOGGER.debug("Announcement on %s: %s", self.client.host, err)
                transport = None
            if transport in ("PLAYING", "TRANSITIONING"):
                started = True
            elif started and transport is not None:
                return
            if elapsed >= ANNOUNCE_MAX or (not started and elapsed >= ANNOUNCE_START_TIMEOUT):
                _LOGGER.debug("Announcement on %s: no end seen after %.0f s", self.client.host, elapsed)
                return

    async def _wait_for_source(self, source: str) -> None:
        """Wait until the bar has switched to `source` (or a timeout hits); else that switch wakes it from standby."""
        loop = self.hass.loop
        start = loop.time()
        while loop.time() - start < ANNOUNCE_SOURCE_TIMEOUT:
            try:
                if (await self.client.media_info()).play_medium == PLAY_MEDIUM.get(source):
                    return
            except JBLBarError as err:
                _LOGGER.debug("Announcement on %s: %s", self.client.host, err)
            await asyncio.sleep(ANNOUNCE_POLL)
        _LOGGER.debug(
            "Announcement on %s: source %s not seen after %.0f s", self.client.host, source, ANNOUNCE_SOURCE_TIMEOUT
        )

    async def _restore_after_announcement(self, restore: AnnounceRestore) -> None:
        """Put back source, volume, mute and standby; each step on its own, a failed one does not stop the rest."""
        steps: list[tuple[str, Callable[[], Awaitable[Any]]]] = []
        if restore.source:
            source = restore.source
            steps.append(("source", lambda: self.client.command("setMediaSource", {"media_source": source})))
        if restore.volume is not None:
            volume = restore.volume
            steps.append(("volume", lambda: self.client.set_volume(volume)))
        if restore.mute:
            steps.append(("mute", lambda: self.client.set_mute(True)))
        if restore.power_off:
            if restore.source:
                steps.append(("source", lambda: self._wait_for_source(source)))
            steps.append(("standby", lambda: self.client.command("setPowerState", {"power_state": "1"})))
        restored: dict[str, Any] = {}
        values: dict[str, dict[str, Any]] = {
            "source": {"source": restore.source},
            "volume": {"volume": restore.volume},
            "mute": {"muted": True},
            "standby": {"power": False},
        }
        for name, step in steps:
            try:
                await step()
            except JBLBarError as err:
                _LOGGER.warning(
                    "After the announcement the %s of %s could not be restored: %s", name, self.client.host, err
                )
            else:
                restored.update(values[name])
        # Show the restored state right away: the refresh below is debounced, and the next announcement takes its
        # starting point (power, source) from this state
        if restored and self.data is not None:
            state = replace(self.data)
            self._set(**restored)(state)
            self.async_set_updated_data(state)
        self._slow_due = True
        await self.async_request_refresh()

    # ---------- Ereignisse (UPnP GENA) ----------

    async def async_run_events(self, callback_url: str) -> None:
        """Hold the subscription while the entry lives.

        Renewed a minute before the timeout the bar granted (at half of it for short ones). On errors there is
        no subscription left, so its timeout does not matter: retry after EVENT_RETRY (polling keeps running).
        """
        try:
            while True:
                try:
                    if self._sid is None:
                        self._sid, timeout = await self.client.subscribe(callback_url, EVENT_TIMEOUT)
                        _LOGGER.debug("Subscribed to events of %s (%s)", self.client.host, callback_url)
                    else:
                        self._sid, timeout = await self.client.renew(self._sid, EVENT_TIMEOUT)
                except JBLBarError as err:
                    _LOGGER.debug("Event subscription at %s: %s", self.client.host, err)
                    self._sid = None
                    delay = EVENT_RETRY
                else:
                    # Floor of 5 s: a bar granting 0 or less must not cause a renewal every second
                    delay = max(5, timeout - min(60, timeout // 2))
                await asyncio.sleep(delay)
        finally:
            if self._sid:
                sid, self._sid = self._sid, None
                await self.client.unsubscribe(sid)

    @callback
    def restore_audio_format(self, audio_format: str) -> None:
        """Last audio format from before a restart (#13): the bar only reports it when it changes.

        Only while the bar is on and nothing newer has arrived; in standby nothing plays, so it would be stale.
        """
        if self.data is None or not self.data.power or self.data.audio_format is not None:
            return
        self.data = replace(self.data, audio_format=audio_format)
        self.async_update_listeners()

    def handle_notify(self, body: str) -> None:
        """Ein NOTIFY der Bar: Audioformat übernehmen und den Rest gleich neu lesen."""
        state = parse_harman_state(body)
        if state and isinstance(info := state.get("tv_stream_info"), dict) and self.data is not None:
            data = replace(self.data)
            data.stream_info = info
            data.audio_format = format_stream_info(info)
            self.async_set_updated_data(data)
        self.hass.async_create_task(self.async_request_refresh(), eager_start=True)
