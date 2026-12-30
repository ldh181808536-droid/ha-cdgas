"""成都燃气传感器实体。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME
from .coordinator import CdgasCoordinator


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text or text in {"--", "-", "null", "None"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _to_int(value: Any) -> int | None:
    number = _to_float(value)
    return int(number) if number is not None else None


def _first(records: list[dict[str, Any]]) -> dict[str, Any]:
    return records[0] if records else {}


def _default_card(data: dict[str, Any]) -> dict[str, Any]:
    return data.get("default") or {}


def _account(data: dict[str, Any]) -> dict[str, Any]:
    return data.get("account") or {}


def _prepay(data: dict[str, Any]) -> dict[str, Any]:
    return data.get("prepay") or {}


def _arrearage(data: dict[str, Any]) -> dict[str, Any]:
    return data.get("arrearage") or {}


def _fee_records(data: dict[str, Any]) -> list[dict[str, Any]]:
    return data.get("fee_records") or []


def _meter_records(data: dict[str, Any]) -> list[dict[str, Any]]:
    return data.get("meter_records") or []


def _balance_value(data: dict[str, Any]) -> Any:
    account = _account(data)
    if "balance" in account:
        return _to_float(account.get("balance"))
    return _to_float(account.get("accountBalance"))


def _balance_attrs(data: dict[str, Any]) -> dict[str, Any]:
    account = _account(data)
    prepay = _prepay(data)
    attrs: dict[str, Any] = {
        "heating": account.get("heating"),
        "usable_days_raw": prepay.get("USABLE_DAY"),
    }
    meters = prepay.get("METER_LIST")
    if isinstance(meters, list):
        attrs["meters"] = meters
    return attrs


def _arrears_value(data: dict[str, Any]) -> float | None:
    arrears = _arrearage(data)
    if "amt" in arrears:
        return _to_float(arrears.get("amt"))
    return _to_float(arrears.get("gasFee"))


def _arrears_attrs(data: dict[str, Any]) -> dict[str, Any]:
    arrears = _arrearage(data)
    return {
        "heating": arrears.get("heating"),
        "result_code": arrears.get("resultCode"),
    }


def _usable_days_value(data: dict[str, Any]) -> int | None:
    raw = _prepay(data).get("USABLE_DAY")
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    # 前端约定："7-" 表示不足 7 天，"+60" 表示超过 60 天
    if text.startswith("+"):
        return _to_int(text[1:])
    if text.endswith("-"):
        return _to_int(text[:-1])
    return _to_int(text)


def _usable_days_attrs(data: dict[str, Any]) -> dict[str, Any]:
    raw = _prepay(data).get("USABLE_DAY")
    return {"raw": raw}


def _latest_fee(data: dict[str, Any]) -> dict[str, Any]:
    return _first(_fee_records(data))


def _latest_gas_amount_value(data: dict[str, Any]) -> float | None:
    return _to_float(_latest_fee(data).get("gasAmount"))


def _latest_gas_amount_attrs(data: dict[str, Any]) -> dict[str, Any]:
    fee = _latest_fee(data)
    return {
        "ym": fee.get("ym"),
        "payable_gas_fee": fee.get("payableGasFee"),
        "arrears": fee.get("arreasAll"),
        "settle_flag": fee.get("settleFlag") or fee.get("settleFlagCis"),
        "fee_type": fee.get("feeType"),
    }


def _latest_gas_fee_value(data: dict[str, Any]) -> float | None:
    fee = _latest_fee(data)
    if "payableGasFee" in fee:
        return _to_float(fee.get("payableGasFee"))
    return _to_float(fee.get("gasFee"))


def _latest_gas_fee_attrs(data: dict[str, Any]) -> dict[str, Any]:
    fee = _latest_fee(data)
    return {
        "ym": fee.get("ym"),
        "gas_amount": fee.get("gasAmount"),
        "arrears": fee.get("arreasAll"),
        "settle_flag": fee.get("settleFlag") or fee.get("settleFlagCis"),
    }


def _latest_meter(data: dict[str, Any]) -> dict[str, Any]:
    return _first(_meter_records(data))


def _latest_meter_value(data: dict[str, Any]) -> float | None:
    meter = _latest_meter(data)
    if "thisNum" in meter:
        return _to_float(meter.get("thisNum"))
    return _to_float(meter.get("reading"))


def _latest_meter_attrs(data: dict[str, Any]) -> dict[str, Any]:
    meter = _latest_meter(data)
    return {
        "last_num": meter.get("lastNum"),
        "gas_amount": meter.get("gasAmount"),
        "this_ymd": meter.get("thisYmd"),
        "ym": meter.get("ym"),
        "meter_id": meter.get("meterId"),
        "mr_type_code": meter.get("mrTypeCode"),
    }


def _bills_attrs(data: dict[str, Any]) -> dict[str, Any]:
    records = []
    for item in _fee_records(data)[:12]:
        records.append(
            {
                "ym": item.get("ym"),
                "gas_amount": item.get("gasAmount"),
                "payable_gas_fee": item.get("payableGasFee"),
                "arrears": item.get("arreasAll"),
                "arrears_amount": item.get("arreasAll"),
                "settle_flag": item.get("settleFlag") or item.get("settleFlagCis"),
                "fee_type": item.get("feeType"),
                "fee_class": item.get("feeClass"),
                "payment_amount": item.get("paymentAmount"),
            }
        )
    return {"total_count": data.get("fee_total"), "records": records}


def _meter_records_attrs(data: dict[str, Any]) -> dict[str, Any]:
    records = []
    for item in _meter_records(data)[:12]:
        records.append(
            {
                "ym": item.get("ym"),
                "this_ymd": item.get("thisYmd"),
                "last_num": item.get("lastNum"),
                "this_num": item.get("thisNum"),
                "gas_amount": item.get("gasAmount"),
                "meter_id": item.get("meterId"),
                "mr_type_code": item.get("mrTypeCode"),
            }
        )
    return {"records": records}


@dataclass(frozen=True)
class CdgasSensorDef:
    key: str
    name: str
    icon: str
    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    unit: str | None = None
    device_class: SensorDeviceClass | None = None


SENSORS: tuple[CdgasSensorDef, ...] = (
    CdgasSensorDef(
        key="account_balance",
        name="账户余额",
        icon="mdi:currency-cny",
        unit="CNY",
        device_class=SensorDeviceClass.MONETARY,
        value_fn=_balance_value,
        attrs_fn=_balance_attrs,
    ),
    CdgasSensorDef(
        key="arrears",
        name="欠费金额",
        icon="mdi:receipt-text-alert",
        unit="CNY",
        device_class=SensorDeviceClass.MONETARY,
        value_fn=_arrears_value,
        attrs_fn=_arrears_attrs,
    ),
    CdgasSensorDef(
        key="usable_days",
        name="预计可用天数",
        icon="mdi:calendar-clock",
        unit="天",
        value_fn=_usable_days_value,
        attrs_fn=_usable_days_attrs,
    ),
    CdgasSensorDef(
        key="latest_gas_amount",
        name="本期用气量",
        icon="mdi:fire",
        unit="m³",
        device_class=SensorDeviceClass.VOLUME,
        value_fn=_latest_gas_amount_value,
        attrs_fn=_latest_gas_amount_attrs,
    ),
    CdgasSensorDef(
        key="latest_gas_fee",
        name="本期燃气费",
        icon="mdi:cash-multiple",
        unit="CNY",
        device_class=SensorDeviceClass.MONETARY,
        value_fn=_latest_gas_fee_value,
        attrs_fn=_latest_gas_fee_attrs,
    ),
    CdgasSensorDef(
        key="latest_meter_reading",
        name="最新表读数",
        icon="mdi:gauge",
        unit="m³",
        device_class=SensorDeviceClass.VOLUME,
        value_fn=_latest_meter_value,
        attrs_fn=_latest_meter_attrs,
    ),
    CdgasSensorDef(
        key="user_name",
        name="用户姓名",
        icon="mdi:account",
        value_fn=lambda data: _default_card(data).get("consNameSecret")
        or _default_card(data).get("consName")
        or None,
    ),
    CdgasSensorDef(
        key="user_address",
        name="用户地址",
        icon="mdi:home-map-marker",
        value_fn=lambda data: _default_card(data).get("addrSecret")
        or _default_card(data).get("addr")
        or None,
    ),
    CdgasSensorDef(
        key="user_no",
        name="燃气户号",
        icon="mdi:identifier",
        value_fn=lambda data: data.get("cons_no") or None,
    ),
    CdgasSensorDef(
        key="bills",
        name="账单记录",
        icon="mdi:format-list-bulleted",
        unit="条",
        value_fn=lambda data: data.get("fee_total"),
        attrs_fn=_bills_attrs,
    ),
    CdgasSensorDef(
        key="meter_records",
        name="抄表记录",
        icon="mdi:counter",
        unit="条",
        value_fn=lambda data: len(_meter_records(data)),
        attrs_fn=_meter_records_attrs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: CdgasCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities(CdgasSensor(coordinator, entry, definition) for definition in SENSORS)


class CdgasSensor(CoordinatorEntity[CdgasCoordinator], SensorEntity):
    """成都燃气传感器。"""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: CdgasCoordinator,
        entry: ConfigEntry,
        definition: CdgasSensorDef,
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._definition = definition
        self._attr_name = definition.name
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_{definition.key}"
        self._attr_icon = definition.icon
        if definition.unit is not None:
            self._attr_native_unit_of_measurement = definition.unit
        if definition.device_class is not None:
            self._attr_device_class = definition.device_class
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title or NAME,
            manufacturer="成都燃气",
            model="微网厅",
            configuration_url="https://m.cdgas.com/page/index.html",
        )

    @property
    def suggested_object_id(self) -> str | None:
        """固定生成 sensor.cdgas_xxx 形式的实体 ID。"""
        return f"cdgas_{self._definition.key}"

    @property
    def native_value(self) -> Any:
        data = self.coordinator.data or {}
        return self._definition.value_fn(data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data or {}
        if self._definition.attrs_fn is None:
            return None
        return self._definition.attrs_fn(data)