"""成都燃气数据协调器。"""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, UpdateFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import CdgasApiError, CdgasAuthError, CdgasClient
from .const import (
    CONF_DOMAIN_ID,
    CONF_MOBILE,
    CONF_PASSWORD,
    CONF_TOKEN,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, list) and value and isinstance(value[0], dict):
        return value[0]
    return {}


def _as_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        for key in ("result", "records", "list", "rows"):
            if isinstance(value.get(key), list):
                return [item for item in value[key] if isinstance(item, dict)]
    return []


class CdgasCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """拉取成都燃气用户、余额、欠费、账单和抄表数据。"""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: CdgasClient) -> None:
        self.entry = entry
        self.client = client
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(minutes=DEFAULT_SCAN_INTERVAL_MINUTES),
        )

    async def _async_update_data(self) -> dict[str, Any]:
        token = str(self.entry.data.get(CONF_TOKEN) or "")
        if not token:
            token = await self._async_relogin()

        try:
            user_res = await self.hass.async_add_executor_job(self.client.get_user_info, token)
        except CdgasAuthError as err:
            token = await self._async_relogin()
            try:
                user_res = await self.hass.async_add_executor_job(
                    self.client.get_user_info, token
                )
            except CdgasAuthError as err2:
                raise ConfigEntryAuthFailed(str(err2)) from err2
            except Exception as err2:  # noqa: BLE001
                raise UpdateFailed(f"连接成都燃气失败: {err2}") from err2
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"连接成都燃气失败: {err}") from err

        if not isinstance(user_res, dict):
            raise UpdateFailed("成都燃气返回格式异常")
        if not user_res.get("success"):
            if self.client._is_auth_failure(user_res):  # noqa: SLF001
                token = await self._async_relogin()
                try:
                    user_res = await self.hass.async_add_executor_job(
                        self.client.get_user_info, token
                    )
                except Exception as err:  # noqa: BLE001
                    raise ConfigEntryAuthFailed(f"重新登录后仍失败: {err}") from err
                if not isinstance(user_res, dict) or not user_res.get("success"):
                    raise ConfigEntryAuthFailed(
                        str((user_res or {}).get("msg") or "登录状态失效，请重新登录")
                    )
            else:
                raise UpdateFailed(str(user_res.get("msg") or "获取用户信息失败"))

        user_obj = _as_dict(user_res.get("obj"))
        default_card = _as_dict(user_obj.get("defaultCasCode"))
        cons_no = str(default_card.get("consNo") or "")

        account_obj: dict[str, Any] = {}
        arrearage_obj: dict[str, Any] = {}
        fee_records: list[dict[str, Any]] = []
        fee_total: int = 0
        meter_records: list[dict[str, Any]] = []

        if cons_no:
            account_res = await self._optional(
                self.client.get_account_info, cons_no, token
            )
            account_obj = _as_dict(account_res.get("obj"))

            arrearage_res = await self._optional(
                self.client.get_arrearage, cons_no, token
            )
            arrearage_obj = _as_dict(arrearage_res.get("obj"))

            fee_res = await self._optional(self.client.get_fee_records, cons_no, token)
            fee_obj = fee_res.get("obj") if isinstance(fee_res, dict) else None
            if isinstance(fee_obj, dict):
                fee_records = _as_list(fee_obj)
                try:
                    fee_total = int(fee_obj.get("totalCount") or len(fee_records))
                except (TypeError, ValueError):
                    fee_total = len(fee_records)
            elif isinstance(fee_obj, list):
                fee_records = _as_list(fee_obj)
                fee_total = len(fee_records)

            meter_res = await self._optional(self.client.get_meter_records, cons_no, token)
            meter_obj = meter_res.get("obj") if isinstance(meter_res, dict) else None
            meter_records = _as_list(meter_obj)

        prepay = _as_dict(account_obj.get("prepayInfo"))
        return {
            "user": user_obj,
            "default": default_card,
            "cons_no": cons_no,
            "account": account_obj,
            "prepay": prepay,
            "arrearage": arrearage_obj,
            "fee_records": fee_records,
            "fee_total": fee_total,
            "meter_records": meter_records,
        }

    async def _optional(self, func: Any, *args: Any) -> dict[str, Any]:
        """单个业务接口失败不影响余额等其他实体。"""
        try:
            result = await self.hass.async_add_executor_job(func, *args)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("成都燃气可选接口 %s 调用失败: %s", getattr(func, "__name__", func), err)
            return {}
        if not isinstance(result, dict):
            return {}
        if not result.get("success"):
            _LOGGER.warning(
                "成都燃气可选接口 %s 返回失败: %s",
                getattr(func, "__name__", func),
                result.get("msg"),
            )
        return result

    async def _async_relogin(self) -> str:
        password = str(self.entry.data.get(CONF_PASSWORD) or "")
        mobile = str(self.entry.data.get(CONF_MOBILE) or "")
        if not password or not mobile:
            raise ConfigEntryAuthFailed("登录状态已失效，请重新进行短信验证码登录")
        try:
            login = await self.hass.async_add_executor_job(
                self.client.login_password, mobile, password
            )
        except CdgasAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except CdgasApiError as err:
            raise UpdateFailed(f"自动重新登录失败: {err}") from err
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"自动重新登录失败: {err}") from err
        new_token = str(login.get("token") or "")
        if not new_token:
            raise ConfigEntryAuthFailed("自动重新登录未返回 token")
        new_data = {
            **self.entry.data,
            CONF_TOKEN: new_token,
            CONF_DOMAIN_ID: login.get("domain_id"),
        }
        self.hass.config_entries.async_update_entry(self.entry, data=new_data)
        return new_token