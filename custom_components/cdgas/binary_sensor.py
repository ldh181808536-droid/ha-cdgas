"""成都燃气二进制传感器。"""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME
from .coordinator import CdgasCoordinator


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value or "").strip().lower()
    return text in {"1", "true", "yes", "y", "是", "on"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: CdgasCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities([CdgasHeatingUserBinarySensor(coordinator, entry)])


class CdgasHeatingUserBinarySensor(CoordinatorEntity[CdgasCoordinator], BinarySensorEntity):
    """是否为采暖用户。"""

    _attr_has_entity_name = True
    _attr_name = "采暖用户"

    def __init__(self, coordinator: CdgasCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_heating_user"
        self._attr_icon = "mdi:radiator"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title or NAME,
            manufacturer="成都燃气",
            model="微网厅",
            configuration_url="https://m.cdgas.com/page/index.html",
        )

    @property
    def suggested_object_id(self) -> str | None:
        """固定生成 binary_sensor.cdgas_heating_user 实体 ID。"""
        return "cdgas_heating_user"

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data or {}
        account = data.get("account") or {}
        arrears = data.get("arrearage") or {}
        if "heating" in account and account.get("heating") not in (None, ""):
            return _truthy(account.get("heating"))
        if "heating" in arrears and arrears.get("heating") not in (None, ""):
            return _truthy(arrears.get("heating"))
        return None