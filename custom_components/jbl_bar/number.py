"""Zahlen: Lautstärke, maximale Lautstärke des Mediaplayers, 7-Band-EQ, Audio-Sync."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import AUDIO_SYNC_MAX, CONF_MAX_VOLUME, DEFAULT_MAX_VOLUME, EQ_BANDS, VOLUME_STEP_POINTS
from .coordinator import JBLBarConfigEntry, JBLBarCoordinator
from .entity import JBLBarEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: JBLBarConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[NumberEntity] = [JBLBarVolume(coordinator), JBLBarMaxVolume(coordinator)]
    if coordinator.supports("getEQList") and coordinator.data.eq_presets:
        entities += [JBLBarEqBand(coordinator, index, hz) for index, hz in enumerate(EQ_BANDS)]
    if coordinator.supports("getAudioSync"):
        entities.append(JBLBarAudioSync(coordinator))
    async_add_entities(entities)


class JBLBarVolume(JBLBarEntity, NumberEntity):
    """Lautstärke als Regler (für Automationen, die eine Zahl setzen wollen)."""

    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = VOLUME_STEP_POINTS
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator: JBLBarCoordinator) -> None:
        super().__init__(coordinator, "volume", "number")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.volume

    async def async_set_native_value(self, value: float) -> None:
        await self._run(self.coordinator.async_set_volume(round(value)))


class JBLBarMaxVolume(JBLBarEntity, NumberEntity):
    """Bar volume at 100 % of the media player slider, on the device page.

    The same option as in the options flow (`entry.options`): setting it updates the entry, and the update listener
    redraws the entities without a reload. A setting of Home Assistant, so it stays available while the bar is not.
    """

    _attr_native_min_value = 1
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: JBLBarCoordinator) -> None:
        super().__init__(coordinator, "max_volume", "number")

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> float:
        return int(self.coordinator.config_entry.options.get(CONF_MAX_VOLUME, DEFAULT_MAX_VOLUME))

    async def async_set_native_value(self, value: float) -> None:
        entry = self.coordinator.config_entry
        self.hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_MAX_VOLUME: round(value)})


class JBLBarEqBand(JBLBarEntity, NumberEntity):
    """Ein EQ-Band. Zeigt das aktive Preset; Ändern legt die Werte ins eigene Preset."""

    # The range of the JBL One app (issue #14). The bar itself takes any value, so it cannot tell the limit.
    _attr_native_min_value = -12
    _attr_native_max_value = 12
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = "dB"
    _attr_mode = NumberMode.SLIDER
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: JBLBarCoordinator, index: int, hz: int) -> None:
        super().__init__(coordinator, f"eq_{hz}", "number", f"{hz}hz")
        self._index = index
        # Always in Hz: Home Assistant sorts a device's entities by name and compares numbers as numbers, so
        # "1 kHz" would land before "125 Hz".
        self._attr_translation_placeholders = {"band": f"{hz} Hz"}
        self._attr_translation_key = "eq_band"

    @property
    def native_value(self) -> float | None:
        gains = self.coordinator.data.eq_gains
        return gains[self._index] if self._index < len(gains) else None

    async def async_set_native_value(self, value: float) -> None:
        self._require_on()
        await self._run(self.coordinator.async_set_eq_band(self._index, value))


class JBLBarAudioSync(JBLBarEntity, NumberEntity):
    """Ton verzögern, wenn er dem Bild vorausläuft."""

    _attr_native_min_value = 0
    _attr_native_max_value = AUDIO_SYNC_MAX
    _attr_native_step = 10
    _attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
    _attr_mode = NumberMode.SLIDER
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: JBLBarCoordinator) -> None:
        super().__init__(coordinator, "audio_sync", "number")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.audio_sync

    async def async_set_native_value(self, value: float) -> None:
        await self._run(self.coordinator.async_set_audio_sync(round(value)))
