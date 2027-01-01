"""Manual refresh button for Chengdu Gas."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME
from .coordinator import CdgasCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: CdgasCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities([CdgasRefreshButton(coordinator, entry)])


class CdgasRefreshButton(CoordinatorEntity[CdgasCoordinator], ButtonEntity):
    """Trigger an immediate poll of Chengdu Gas."""

    _attr_has_entity_name = True
    _attr_name = "立即刷新"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: CdgasCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_manual_refresh"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title or NAME,
            manufacturer="成都燃气",
            model="微网厅",
            configuration_url="https://m.cdgas.com/page/index.html",
        )

    async def async_press(self) -> None:
        await self.coordinator.async_manual_refresh()
