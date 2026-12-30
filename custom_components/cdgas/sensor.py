"""成都燃气传感器实体。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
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


def _account(data: dict[str, Any]) -> dict[str, Any]:
    return data.get("account") or {}


def _card(data: dict[str, Any]) -> dict[str, Any]:
    return data.get("default") or {}


def _arrearage(data: dict[str, Any]) -> dict[str, Any]:
    return data.get("arrearage") or {}


def _fee_records(data: dict[str, Any]) -> list[dict[str, Any]]:
    return data.get("fee_records") or []


def _meter_records(data: dict[str, Any]) -> list[dict[str, Any]]:
    return data.get("meter_records") or []


def _year_records(data: dict[str, Any]) -> list[dict[str, Any]]:
    year = str(datetime.now().year)
    return [
        item
        for item in _fee_records(data)
        if str(item.get("ym") or "").startswith(year)
    ]


# ------------------------------------------------------------------ 欠费
def _arrears_value(data: dict[str, Any]) -> float | None:
    """优先用欠费接口；接口异常时按账单 arreasAll 汇总（当前账号接口返回 400）。"""
    arrears = _arrearage(data)
    if arrears:
        for key in ("amt", "gasFee", "allAmt", "arrearsAll"):
            value = _to_float(arrears.get(key))
            if value is not None:
                return value
    records = _fee_records(data)
    if records:
        return round(
            sum(_to_float(item.get("arreasAll")) or 0.0 for item in records), 2
        )
    return None


def _arrears_attrs(data: dict[str, Any]) -> dict[str, Any]:
    records = _fee_records(data)
    unpaid = [
        item for item in records if (_to_float(item.get("arreasAll")) or 0.0) > 0
    ]
    return {
        "source": "bill_sum" if not _arrearage(data) else "api",
        "api_ok": bool(data.get("arrearage_ok")),
        "api_message": data.get("arrearage_msg") or None,
        "unpaid_bill_count": len(unpaid),
        "latest_arrears": _to_float(_first(records).get("arreasAll")),
        "checked_bill_count": len(records),
    }


# ------------------------------------------------------------------ 最新账单
def _latest_fee(data: dict[str, Any]) -> dict[str, Any]:
    return _first(_fee_records(data))


def _latest_gas_amount_value(data: dict[str, Any]) -> float | None:
    return _to_float(_latest_fee(data).get("gasAmount"))


def _latest_gas_amount_attrs(data: dict[str, Any]) -> dict[str, Any]:
    fee = _latest_fee(data)
    return {
        "ym": fee.get("ym"),
        "payable_gas_fee": fee.get("payableGasFee"),
        "paid_gas_fee": fee.get("paidInGasFee"),
        "arrears": fee.get("arreasAll"),
        "settle_flag": fee.get("settleFlag") or fee.get("settleFlagCis"),
        "charge_date": fee.get("chargeDate"),
        "deadline_date": fee.get("deadlineDate"),
        "last_rd": fee.get("lastRdNum"),
        "this_rd": fee.get("thisRdNum"),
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
        "paid_gas_fee": fee.get("paidInGasFee"),
        "arrears": fee.get("arreasAll"),
        "settle_flag": fee.get("settleFlag") or fee.get("settleFlagCis"),
        "charge_date": fee.get("chargeDate"),
        "deadline_date": fee.get("deadlineDate"),
    }


# ------------------------------------------------------------------ 最新抄表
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
        "last_amount": meter.get("lastAmount"),
        "this_ymd": meter.get("thisYmd"),
        "last_mr_date": meter.get("lastMrDate"),
        "ym": meter.get("ym"),
        "meter_id": meter.get("meterId"),
        "mr_type_code": meter.get("mrTypeCode"),
    }


# ------------------------------------------------------------------ 年度汇总
def _year_gas_value(data: dict[str, Any]) -> float | None:
    records = _year_records(data)
    if not records:
        card_value = _to_float(_card(data).get("levGqSum"))
        return card_value
    return round(sum(_to_float(item.get("gasAmount")) or 0.0 for item in records), 2)


def _year_gas_attrs(data: dict[str, Any]) -> dict[str, Any]:
    records = _year_records(data)
    return {
        "year": str(datetime.now().year),
        "bill_count": len(records),
        "months": [item.get("ym") for item in records],
        "card_lev_gq_sum": _to_float(_card(data).get("levGqSum")),
        "note": "按本年度已出账单汇总；若账单未出，当年累计可能低于实际用量",
    }


def _year_fee_value(data: dict[str, Any]) -> float | None:
    records = _year_records(data)
    if not records:
        return None
    return round(sum(_to_float(item.get("payableGasFee")) or 0.0 for item in records), 2)


def _year_fee_attrs(data: dict[str, Any]) -> dict[str, Any]:
    records = _year_records(data)
    return {
        "year": str(datetime.now().year),
        "bill_count": len(records),
        "months": [item.get("ym") for item in records],
        "paid_fee": round(
            sum(_to_float(item.get("paidInGasFee")) or 0.0 for item in records), 2
        ),
    }


# ------------------------------------------------------------------ 记录列表
def _bills_attrs(data: dict[str, Any]) -> dict[str, Any]:
    records = []
    for item in _fee_records(data)[:24]:
        records.append(
            {
                "ym": item.get("ym"),
                "gas_amount": item.get("gasAmount"),
                "payable_gas_fee": item.get("payableGasFee"),
                "paid_gas_fee": item.get("paidInGasFee"),
                "arrears": item.get("arreasAll"),
                "settle_flag": item.get("settleFlag") or item.get("settleFlagCis"),
                "charge_date": item.get("chargeDate"),
                "deadline_date": item.get("deadlineDate"),
                "late_fee_date": item.get("lateFeeDate"),
                "last_rd": item.get("lastRdNum"),
                "this_rd": item.get("thisRdNum"),
                "meter_id": item.get("meterId"),
            }
        )
    return {
        "total_count": data.get("fee_total"),
        "records": records,
        "updated_at": data.get("updated_at"),
    }


def _meter_records_attrs(data: dict[str, Any]) -> dict[str, Any]:
    records = []
    for item in _meter_records(data)[:12]:
        records.append(
            {
                "ym": item.get("ym"),
                "this_ymd": item.get("thisYmd"),
                "last_mr_date": item.get("lastMrDate"),
                "last_num": item.get("lastNum"),
                "this_num": item.get("thisNum"),
                "gas_amount": item.get("gasAmount"),
                "last_amount": item.get("lastAmount"),
                "meter_id": item.get("meterId"),
                "mr_type_code": item.get("mrTypeCode"),
            }
        )
    return {"records": records, "total_count": len(records)}


# ------------------------------------------------------------------ 用户信息
def _user_name_value(data: dict[str, Any]) -> str | None:
    account = _account(data)
    card = _card(data)
    return (
        account.get("userName")
        or account.get("consNameSecret")
        or card.get("consNameSecret")
        or card.get("consName")
        or None
    )


def _user_address_value(data: dict[str, Any]) -> str | None:
    account = _account(data)
    card = _card(data)
    return (
        account.get("gasAddress")
        or account.get("addrSecret")
        or card.get("addrSecret")
        or card.get("consAddr")
        or None
    )


def _user_address_attrs(data: dict[str, Any]) -> dict[str, Any]:
    account = _account(data)
    card = _card(data)
    return {
        "short_address": account.get("addrSecret") or card.get("addrSecret"),
        "cons_org": account.get("consOrg") or card.get("consOrg"),
        "mobile": account.get("mobile") or card.get("mobile"),
        "domain_name": data.get("domain_name"),
    }


def _user_no_attrs(data: dict[str, Any]) -> dict[str, Any]:
    account = _account(data)
    card = _card(data)
    return {
        "domain_name": data.get("domain_name"),
        "cons_org": account.get("consOrg") or card.get("consOrg"),
        "is_often": card.get("isOften"),
        "gas_type_code": account.get("gasPropType") or card.get("gasTypeCode"),
        "lev_gq_sum": _to_float(card.get("levGqSum") or account.get("levGqSum")),
        "ic_customer": account.get("icCustomer") or card.get("icCustomer"),
    }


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
        key="arrears",
        name="欠费金额",
        icon="mdi:receipt-text-alert",
        unit="CNY",
        device_class=SensorDeviceClass.MONETARY,
        value_fn=_arrears_value,
        attrs_fn=_arrears_attrs,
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
        key="year_gas_amount",
        name="本年度累计用气",
        icon="mdi:fire-circle",
        unit="m³",
        device_class=SensorDeviceClass.VOLUME,
        value_fn=_year_gas_value,
        attrs_fn=_year_gas_attrs,
    ),
    CdgasSensorDef(
        key="year_gas_fee",
        name="本年度累计气费",
        icon="mdi:cash-register",
        unit="CNY",
        device_class=SensorDeviceClass.MONETARY,
        value_fn=_year_fee_value,
        attrs_fn=_year_fee_attrs,
    ),
    CdgasSensorDef(
        key="user_name",
        name="用户姓名",
        icon="mdi:account",
        value_fn=_user_name_value,
    ),
    CdgasSensorDef(
        key="user_address",
        name="用户地址",
        icon="mdi:home-map-marker",
        value_fn=_user_address_value,
        attrs_fn=_user_address_attrs,
    ),
    CdgasSensorDef(
        key="user_no",
        name="燃气户号",
        icon="mdi:identifier",
        value_fn=lambda data: data.get("cons_no") or None,
        attrs_fn=_user_no_attrs,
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