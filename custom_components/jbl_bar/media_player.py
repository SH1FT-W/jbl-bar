"""Die Bar als Mediaplayer: an/aus, Lautstärke, Stumm, Quelle, Wiedergabe mit Titel und Cover, Ansagen."""

from __future__ import annotations

import mimetypes
from typing import Any

from homeassistant.components import media_source
from homeassistant.components.media_player import (
    ATTR_MEDIA_ANNOUNCE,
    ATTR_MEDIA_EXTRA,
    BrowseMedia,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    async_process_play_media_url,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import slugify

from .const import (
    CONF_ANNOUNCE_VOLUME,
    CONF_MAX_VOLUME,
    DEFAULT_MAX_VOLUME,
    DOMAIN,
    HDMI_INPUTS,
    SOURCES,
    VOLUME_STEP_POINTS,
)
from .coordinator import JBLBarConfigEntry, JBLBarCoordinator
from .entity import JBLBarEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: JBLBarConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([JBLBarMediaPlayer(entry.runtime_data)])


class JBLBarMediaPlayer(JBLBarEntity, MediaPlayerEntity):
    """Hauptentität ohne eigenen Namen – heißt wie die Bar."""

    _attr_name = None
    _attr_device_class = MediaPlayerDeviceClass.SPEAKER
    _attr_supported_features = (
        MediaPlayerEntityFeature.TURN_ON
        | MediaPlayerEntityFeature.TURN_OFF
        | MediaPlayerEntityFeature.VOLUME_SET
        | MediaPlayerEntityFeature.VOLUME_STEP
        | MediaPlayerEntityFeature.VOLUME_MUTE
        | MediaPlayerEntityFeature.SELECT_SOURCE
        | MediaPlayerEntityFeature.PLAY
        | MediaPlayerEntityFeature.PAUSE
        | MediaPlayerEntityFeature.NEXT_TRACK
        | MediaPlayerEntityFeature.PREVIOUS_TRACK
        | MediaPlayerEntityFeature.PLAY_MEDIA
        | MediaPlayerEntityFeature.BROWSE_MEDIA
        | MediaPlayerEntityFeature.MEDIA_ANNOUNCE
    )

    def __init__(self, coordinator: JBLBarCoordinator) -> None:
        # translation_key "bar" bleibt: darüber wird das Attribut audio_format übersetzt; den Namen
        # liefert _attr_name = None (Gerätename)
        super().__init__(coordinator, "bar", "media_player")
        self._attr_source_list = list(SOURCES.values())
        self.entity_id = f"media_player.{slugify(coordinator.device.get('name') or 'jbl_bar')}"

    @property
    def state(self) -> MediaPlayerState | None:
        data = self.coordinator.data
        if data.power is False:
            return MediaPlayerState.OFF
        if data.player_status == "play" or data.media.transport_state == "PLAYING" or data.streaming:
            return MediaPlayerState.PLAYING
        if data.player_status == "pause" or data.media.transport_state == "PAUSED_PLAYBACK":
            return MediaPlayerState.PAUSED
        return MediaPlayerState.IDLE if data.power else None

    @property
    def _max_volume(self) -> int:
        """Device volume at 100 % of the slider (option, read live); kept within 1 to 100, so it never divides by 0."""
        value = int(self.coordinator.config_entry.options.get(CONF_MAX_VOLUME, DEFAULT_MAX_VOLUME))
        return max(1, min(100, value))

    @property
    def volume_level(self) -> float | None:
        """The slider spans 0 to the maximum volume; above it (set in the app or by remote) it stays at 100 %."""
        volume = self.coordinator.data.volume
        return None if volume is None else min(1.0, volume / self._max_volume)

    @property
    def volume_step(self) -> float:
        """One step up or down moves the bar by the same points as before, whatever the maximum volume."""
        return VOLUME_STEP_POINTS / self._max_volume

    @property
    def is_volume_muted(self) -> bool | None:
        return self.coordinator.data.muted

    @property
    def source(self) -> str | None:
        return SOURCES.get(self.coordinator.data.source or "")

    @property
    def media_title(self) -> str | None:
        return self.coordinator.data.media.title

    @property
    def media_artist(self) -> str | None:
        return self.coordinator.data.media.artist

    @property
    def media_album_name(self) -> str | None:
        return self.coordinator.data.media.album

    @property
    def media_image_url(self) -> str | None:
        url = self.coordinator.data.media.image_url
        return url if url and url.startswith("http") else None

    @property
    def media_duration(self) -> int | None:
        return self.coordinator.data.media.duration

    @property
    def extra_state_attributes(self) -> dict[str, str | int | None]:
        return {
            "audio_format": self.coordinator.data.current_audio_format,
            "device_volume": self.coordinator.data.volume,
        }

    async def async_turn_on(self) -> None:
        await self._run(self.coordinator.async_set_power(True))

    async def async_turn_off(self) -> None:
        await self._run(self.coordinator.async_set_power(False))

    async def async_set_volume_level(self, volume: float) -> None:
        await self._run(self.coordinator.async_set_volume(round(volume * self._max_volume)))

    async def async_mute_volume(self, mute: bool) -> None:
        await self._run(self.coordinator.async_set_mute(mute))

    async def async_select_source(self, source: str) -> None:
        wanted = source.strip().upper()
        key = next((k for k, name in SOURCES.items() if wanted in (k, name.upper())), None)
        if key is None and wanted in HDMI_INPUTS:
            key = wanted  # a single input, as the bar names it
        if key is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_source",
                translation_placeholders={"source": source, "sources": ", ".join([*SOURCES.values(), *HDMI_INPUTS])},
            )
        await self._run(self.coordinator.async_set_source(key))

    async def async_media_play(self) -> None:
        if self.state != MediaPlayerState.PLAYING:
            await self._run(self.coordinator.async_press("musicPlayPause"))

    async def async_media_pause(self) -> None:
        if self.state == MediaPlayerState.PLAYING:
            await self._run(self.coordinator.async_press("musicPlayPause"))

    async def async_media_next_track(self) -> None:
        await self._run(self.coordinator.async_press("next"))

    async def async_media_previous_track(self) -> None:
        await self._run(self.coordinator.async_press("prev"))

    async def async_play_media(self, media_type: MediaType | str, media_id: str, **kwargs: Any) -> None:
        """Play a URL or a media source item (e.g. TTS); with announce, the previous state comes back afterwards."""
        mime = media_type if "/" in str(media_type) else None
        if media_source.is_media_source_id(media_id):
            item = await media_source.async_resolve_media(self.hass, media_id, self.entity_id)
            media_id, mime = item.url, item.mime_type
        # Relative URLs (media source, TTS) become absolute and signed URLs of this Home Assistant
        url = async_process_play_media_url(self.hass, media_id)
        mime = mime or mimetypes.guess_type(url.split("?", 1)[0])[0] or "audio/mpeg"
        title = str((kwargs.get(ATTR_MEDIA_EXTRA) or {}).get("title") or "Home Assistant")
        if kwargs.get(ATTR_MEDIA_ANNOUNCE):
            volume = int(self.coordinator.config_entry.options.get(CONF_ANNOUNCE_VOLUME, 0)) or None
            await self._run(self.coordinator.async_announce(url, mime, title, volume))
        else:
            await self._run(self.coordinator.async_play_url(url, mime, title))

    async def async_browse_media(
        self, media_content_type: MediaType | str | None = None, media_content_id: str | None = None
    ) -> BrowseMedia:
        """Media sources, audio only."""
        return await media_source.async_browse_media(
            self.hass,
            media_content_id,
            content_filter=lambda item: item.media_content_type.startswith("audio/"),
        )
