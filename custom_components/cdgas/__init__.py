"""成都燃气 Home Assistant 集成入口。"""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse

from .api import CdgasClient
from .const import CONF_TOKEN, DOMAIN
from .coordinator import CdgasCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.BUTTON]

SERVICE_DUMP_RAW = "dump_raw"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """设置成都燃气配置项。"""
    client = CdgasClient()
    coordinator = CdgasCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "client": client,
        "coordinator": coordinator,
    }
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if not hass.services.has_service(DOMAIN, SERVICE_DUMP_RAW):
        async def _async_dump_raw(call: ServiceCall) -> dict:
            entry_id = call.data.get("entry_id")
            if entry_id:
                bundle = hass.data.get(DOMAIN, {}).get(entry_id)
            else:
                bundle = next(iter(hass.data.get(DOMAIN, {}).values()), None)
            if not bundle:
                return {"error": "no cdgas config entry loaded"}
            coord: CdgasCoordinator = bundle["coordinator"]
            api: CdgasClient = bundle["client"]
            token = str(coord.entry.data.get(CONF_TOKEN) or "")
            out: dict = {}

            async def _call(name: str, fn, *args) -> None:
                try:
                    res = await hass.async_add_executor_job(fn, *args)
                    out[name] = res
                except Exception as err:  # noqa: BLE001
                    out[name] = {"_error": str(err)}

            user = await hass.async_add_executor_job(api.get_user_info, token)
            out["user"] = user
            await _call("often", api.get_default_card, token)
            await _call("cards", api.get_cards, token)
            await _call("domain_cards", api.get_domain_cards, token)
            await _call("card_count", api.get_card_count, token)
            cons_no = str(call.data.get("cons_no") or coord.data.get("cons_no") or "")
            if not cons_no and isinstance(user, dict):
                obj = user.get("obj") or {}
                if isinstance(obj, dict):
                    default = obj.get("defaultCasCode")
                    if isinstance(default, dict):
                        cons_no = str(default.get("consNo") or "")
                    elif isinstance(default, list) and default and isinstance(default[0], dict):
                        cons_no = str(default[0].get("consNo") or "")
            out["cons_no_used"] = cons_no
            if cons_no:
                await _call("account", api.get_account_info, cons_no, token)
                await _call("arrearage", api.get_arrearage, cons_no, token)
                await _call("fee_record", api.get_fee_records, cons_no, token)
                await _call("meter_list", api.get_meter_records, cons_no, token)
            return out

        hass.services.async_register(
            DOMAIN,
            SERVICE_DUMP_RAW,
            _async_dump_raw,
            schema=vol.Schema(
                {
                    vol.Optional("entry_id"): str,
                    vol.Optional("cons_no"): str,
                }
            ),
            supports_response=SupportsResponse.ONLY,
        )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """卸载成都燃气配置项。"""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        data = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        if data and data.get("client") is not None:
            client: CdgasClient = data["client"]
            await hass.async_add_executor_job(client.close)
    return unload_ok