"""成都燃气数据协调器。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import random
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import CdgasApiError, CdgasAuthError, CdgasClient
from .const import (
    CONF_DOMAIN_ID,
    CONF_MOBILE,
    CONF_PASSWORD,
    CONF_TOKEN,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    IDLE_SCAN_INTERVAL_MINUTES,
)
from .poll_guard import PollGuard, is_poll_blocked

_LOGGER = logging.getLogger(__name__)

FEE_PAGE_SIZE = 24   # 约 4 年双月账单，用于趋势与年度汇总
METER_PAGE_SIZE = 12  # 约 2 年双月抄表记录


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
        for key in ("result", "records", "list", "rows", "datas"):
            if isinstance(value.get(key), list):
                return [item for item in value[key] if isinstance(item, dict)]
    return []


class CdgasCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """拉取成都燃气用户、余额、欠费、账单和抄表数据。"""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: CdgasClient) -> None:
        self.entry = entry
        self.client = client
        self._poll_guard = PollGuard(
            hass, f"{DOMAIN}_{entry.entry_id}", entry.title or "成都燃气"
        )
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=self._random_interval(),
        )

    @staticmethod
    def _random_interval() -> timedelta:
        """在 11～13 小时之间随机取值，约每 12 小时拉取一次。"""
        low, high = IDLE_SCAN_INTERVAL_MINUTES
        return timedelta(minutes=random.randint(low, high))

    async def _async_pause_poll(self, reason: Any) -> None:
        """拒绝/黑名单时停止自动轮询并推送告警。"""
        self.update_interval = None
        await self._poll_guard.async_pause(reason)

    async def async_manual_refresh(self) -> None:
        """手动刷新：恢复轮询后再拉取一次。"""
        self._poll_guard.reset()
        self.update_interval = self._random_interval()
        await self.async_refresh()

    async def _async_update_data(self) -> dict[str, Any]:
        self.update_interval = self._random_interval()
        token = str(self.entry.data.get(CONF_TOKEN) or "")
        if not token:
            token = await self._async_relogin()

        try:
            user_res = await self.hass.async_add_executor_job(self.client.get_user_info, token)
        except CdgasAuthError as err:
            if is_poll_blocked(err):
                await self._async_pause_poll(err)
                raise UpdateFailed(f"成都燃气轮询已暂停: {err}") from err
            token = await self._async_relogin()
            try:
                user_res = await self.hass.async_add_executor_job(
                    self.client.get_user_info, token
                )
            except CdgasAuthError as err2:
                if is_poll_blocked(err2):
                    await self._async_pause_poll(err2)
                    raise UpdateFailed(f"成都燃气轮询已暂停: {err2}") from err2
                raise ConfigEntryAuthFailed(str(err2)) from err2
            except Exception as err2:  # noqa: BLE001
                if is_poll_blocked(err2):
                    await self._async_pause_poll(err2)
                    raise UpdateFailed(f"成都燃气轮询已暂停: {err2}") from err2
                raise UpdateFailed(f"连接成都燃气失败: {err2}") from err2
        except Exception as err:  # noqa: BLE001
            if is_poll_blocked(err):
                await self._async_pause_poll(err)
                raise UpdateFailed(f"成都燃气轮询已暂停: {err}") from err
            raise UpdateFailed(f"连接成都燃气失败: {err}") from err

        if not isinstance(user_res, dict):
            raise UpdateFailed("成都燃气返回格式异常")
        if not user_res.get("success"):
            msg = str(user_res.get("msg") or "")
            if is_poll_blocked(msg):
                await self._async_pause_poll(msg)
                raise UpdateFailed(f"成都燃气轮询已暂停: {msg}")
            if self.client._is_auth_failure(user_res):  # noqa: SLF001
                token = await self._async_relogin()
                try:
                    user_res = await self.hass.async_add_executor_job(
                        self.client.get_user_info, token
                    )
                except Exception as err:  # noqa: BLE001
                    if is_poll_blocked(err):
                        await self._async_pause_poll(err)
                        raise UpdateFailed(f"成都燃气轮询已暂停: {err}") from err
                    raise ConfigEntryAuthFailed(f"重新登录后仍失败: {err}") from err
                if not isinstance(user_res, dict) or not user_res.get("success"):
                    raise ConfigEntryAuthFailed(
                        str((user_res or {}).get("msg") or "登录状态失效，请重新登录")
                    )
            else:
                raise UpdateFailed(str(user_res.get("msg") or "获取用户信息失败"))

        user_obj = _as_dict(user_res.get("obj"))
        card, domain_name = await self._async_resolve_card(token, user_obj)
        cons_no = str(card.get("consNo") or "")

        account_obj: dict[str, Any] = {}
        arrearage_obj: dict[str, Any] = {}
        arrearage_ok = False
        arrearage_msg = ""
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
            arrearage_ok = bool(arrearage_res.get("success"))
            arrearage_msg = str(arrearage_res.get("msg") or "")
            if arrearage_ok:
                arrearage_obj = _as_dict(arrearage_res.get("obj"))

            fee_res = await self._optional(
                self.client.get_fee_records, cons_no, token, 1, FEE_PAGE_SIZE
            )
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

            meter_res = await self._optional(
                self.client.get_meter_records, cons_no, token, 1, METER_PAGE_SIZE
            )
            meter_obj = meter_res.get("obj") if isinstance(meter_res, dict) else None
            meter_records = _as_list(meter_obj)

        if not cons_no:
            raise UpdateFailed(
                "未找到已绑定的成都燃气户号，请先在成都燃气 App/小程序绑定燃气卡并设为常用卡"
            )

        # 卡片与账户信息互补，账户接口失败时仍能用卡片信息展示用户/地址
        merged_account = dict(card)
        merged_account.update({k: v for k, v in account_obj.items() if v is not None})

        if self._poll_guard.paused:
            self._poll_guard.reset()
        return {
            "user": user_obj,
            "default": merged_account,
            "card": card,
            "domain_name": domain_name or card.get("domainName") or "成都燃气",
            "cons_no": cons_no,
            "account": merged_account,
            "prepay": {},
            "arrearage": arrearage_obj,
            "arrearage_ok": arrearage_ok,
            "arrearage_msg": arrearage_msg,
            "fee_records": fee_records,
            "fee_total": fee_total,
            "meter_records": meter_records,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    async def _async_resolve_card(
        self, token: str, user_obj: dict[str, Any]
    ) -> tuple[dict[str, Any], str]:
        """从各业务域中找出用户绑定的燃气户号卡片。

        实测账号 getOften/getCarData 为空，真实卡在 getDomainCarData 的 domainId=2
        「成都燃气」域下；因此优先查域内卡片，并偏好 isOften=1。
        """
        candidates: list[dict[str, Any]] = []
        domain_name = ""

        domain_res = await self._optional(self.client.get_domain_cards, token)
        domains = domain_res.get("obj") if isinstance(domain_res, dict) else None
        if isinstance(domains, list):
            for domain in domains:
                if not isinstance(domain, dict):
                    continue
                name = str(domain.get("domainName") or "")
                for card in _as_list(domain.get("datas")):
                    if not card.get("consNo"):
                        continue
                    card = dict(card)
                    card.setdefault("domainName", name)
                    candidates.append(card)
                    if not domain_name and name:
                        domain_name = name

        if not candidates:
            often_res = await self._optional(self.client.get_default_card, token)
            card = _as_dict(often_res.get("obj")) if isinstance(often_res, dict) else {}
            if card.get("consNo"):
                candidates.append(card)

        if not candidates:
            cards_res = await self._optional(self.client.get_cards, token)
            obj = cards_res.get("obj") if isinstance(cards_res, dict) else None
            for card in _as_list(obj):
                if card.get("consNo"):
                    candidates.append(card)

        if not candidates:
            return {}, ""

        current_domain = user_obj.get("currentDomainId")

        def _rank(card: dict[str, Any]) -> tuple[int, int, int]:
            is_often = 0 if str(card.get("isOften")) == "1" else 1
            same_domain = 0 if current_domain is not None and card.get("domainId") == current_domain else 1
            return (is_often, same_domain, 0)

        candidates.sort(key=_rank)
        selected = candidates[0]
        if not domain_name:
            domain_name = str(selected.get("domainName") or "")
        return selected, domain_name

    async def _optional(self, func: Any, *args: Any) -> dict[str, Any]:
        """单个业务接口失败不影响其他实体。"""
        try:
            result = await self.hass.async_add_executor_job(func, *args)
        except Exception as err:  # noqa: BLE001
            if is_poll_blocked(err):
                await self._async_pause_poll(err)
                raise UpdateFailed(f"成都燃气轮询已暂停: {err}") from err
            _LOGGER.warning("成都燃气可选接口 %s 调用失败: %s", getattr(func, "__name__", func), err)
            return {}
        if not isinstance(result, dict):
            return {}
        if not result.get("success"):
            msg = str(result.get("msg") or "")
            if is_poll_blocked(msg):
                await self._async_pause_poll(msg)
                raise UpdateFailed(f"成都燃气轮询已暂停: {msg}")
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
            if is_poll_blocked(err):
                await self._async_pause_poll(err)
                raise UpdateFailed(f"成都燃气轮询已暂停: {err}") from err
            raise ConfigEntryAuthFailed(str(err)) from err
        except CdgasApiError as err:
            if is_poll_blocked(err):
                await self._async_pause_poll(err)
                raise UpdateFailed(f"成都燃气轮询已暂停: {err}") from err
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