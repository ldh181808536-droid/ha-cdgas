"""成都燃气配置流程：支持账号密码登录和短信验证码登录。"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import CdgasApiError, CdgasAuthError, CdgasClient
from .const import (
    AUTH_PASSWORD,
    AUTH_SMS,
    CONF_AUTH_TYPE,
    CONF_DOMAIN_ID,
    CONF_MOBILE,
    CONF_PASSWORD,
    CONF_TOKEN,
    DOMAIN,
)

AUTH_OPTIONS = [
    SelectOptionDict(value=AUTH_PASSWORD, label="账号密码登录"),
    SelectOptionDict(value=AUTH_SMS, label="短信验证码登录"),
]


class CdgasConfigFlow(ConfigFlow, domain=DOMAIN):
    """成都燃气配置流程。"""

    VERSION = 1

    def __init__(self) -> None:
        self._reauth_entry: ConfigEntry | None = None
        self._mobile: str = ""
        self._auth_type: str = AUTH_PASSWORD
        self._pending_mobile: str = ""
        self._sms_status: str = ""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        schema = vol.Schema(
            {
                vol.Required(CONF_AUTH_TYPE, default=self._auth_type): SelectSelector(
                    SelectSelectorConfig(options=AUTH_OPTIONS)
                ),
                vol.Required(CONF_MOBILE, default=self._mobile): str,
                vol.Optional(CONF_PASSWORD): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )

        if user_input is not None:
            auth_type = str(user_input.get(CONF_AUTH_TYPE) or AUTH_PASSWORD)
            mobile = str(user_input.get(CONF_MOBILE) or "").strip()
            password = str(user_input.get(CONF_PASSWORD) or "")
            if self._reauth_entry is not None and not password:
                password = str(self._reauth_entry.data.get(CONF_PASSWORD) or "")

            if not mobile:
                errors["base"] = "invalid_mobile"
            elif auth_type == AUTH_PASSWORD and not password:
                errors["base"] = "password_required"
            elif auth_type == AUTH_SMS:
                self._pending_mobile = mobile
                self._mobile = mobile
                self._auth_type = auth_type
                self._sms_status = "请先点击“获取验证码”。"
                return await self.async_step_sms_menu()
            else:
                try:
                    login, _user = await self.hass.async_add_executor_job(
                        self._login_password_blocking, mobile, password
                    )
                except CdgasAuthError:
                    errors["base"] = "invalid_auth"
                except CdgasApiError:
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001
                    errors["base"] = "cannot_connect"
                else:
                    return await self._async_finish_password(mobile, password, login)

        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_sms_menu(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """短信登录步骤：提供“获取验证码”和“输入验证码登录”两个按钮。"""
        return self.async_show_menu(
            step_id="sms_menu",
            menu_options=["sms_send", "sms_code"],
            description_placeholders={
                "mobile": self._pending_mobile or self._mobile,
                "status": self._sms_status or "请先点击“获取验证码”。",
            },
        )

    async def async_step_sms_send(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """点击“获取验证码”后真正发送短信，然后跳到验证码输入页。"""
        mobile = self._pending_mobile or self._mobile
        if not mobile:
            return await self.async_step_user()
        try:
            result = await self.hass.async_add_executor_job(
                self._send_sms_blocking, mobile
            )
        except CdgasApiError as err:
            self._sms_status = f"发送验证码失败：{err}"
            return await self.async_step_sms_menu()
        except Exception:  # noqa: BLE001
            self._sms_status = "发送验证码失败：网络异常，请稍后重试。"
            return await self.async_step_sms_menu()
        if not result.get("success"):
            msg = str(result.get("msg") or "请稍后重试")
            self._sms_status = f"发送验证码失败：{msg}"
            return await self.async_step_sms_menu()
        self._sms_status = "验证码已发送，请查收短信后输入验证码。"
        return await self.async_step_sms_code()

    async def async_step_sms_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            code = str(user_input.get("code") or "").strip()
            if not code:
                errors["base"] = "invalid_code"
            else:
                try:
                    login, _user = await self.hass.async_add_executor_job(
                        self._login_sms_blocking, self._pending_mobile, code
                    )
                except CdgasAuthError:
                    errors["base"] = "invalid_code"
                except CdgasApiError:
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001
                    errors["base"] = "cannot_connect"
                else:
                    return await self._async_finish_sms(
                        self._pending_mobile or self._mobile, login
                    )

        return self.async_show_form(
            step_id="sms_code",
            data_schema=vol.Schema({vol.Required("code"): str}),
            errors=errors,
            description_placeholders={"mobile": self._pending_mobile or self._mobile},
        )

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> ConfigFlowResult:
        entry_id = self.context.get("entry_id")
        self._reauth_entry = (
            self.hass.config_entries.async_get_entry(entry_id) if entry_id else None
        )
        self._mobile = str(entry_data.get(CONF_MOBILE) or "")
        self._auth_type = str(entry_data.get(CONF_AUTH_TYPE) or AUTH_PASSWORD)
        return await self.async_step_user()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_user(user_input)

    # ------------------------------------------------------------ finalizing
    async def _async_finish_password(
        self, mobile: str, password: str, login: dict[str, Any]
    ) -> ConfigFlowResult:
        token = str(login.get("token") or "")
        domain_id = login.get("domain_id")
        if self._reauth_entry is not None:
            data = {
                **self._reauth_entry.data,
                CONF_MOBILE: mobile,
                CONF_PASSWORD: password,
                CONF_AUTH_TYPE: AUTH_PASSWORD,
                CONF_TOKEN: token,
                CONF_DOMAIN_ID: domain_id,
            }
            return self.async_update_reload_and_abort(self._reauth_entry, data=data)

        await self.async_set_unique_id(f"{DOMAIN}_{mobile}")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"成都燃气 · {mobile[-4:]}",
            data={
                CONF_MOBILE: mobile,
                CONF_PASSWORD: password,
                CONF_AUTH_TYPE: AUTH_PASSWORD,
                CONF_TOKEN: token,
                CONF_DOMAIN_ID: domain_id,
            },
        )

    async def _async_finish_sms(
        self, mobile: str, login: dict[str, Any]
    ) -> ConfigFlowResult:
        token = str(login.get("token") or "")
        domain_id = login.get("domain_id")
        if self._reauth_entry is not None:
            data = {
                **self._reauth_entry.data,
                CONF_MOBILE: mobile,
                CONF_AUTH_TYPE: AUTH_SMS,
                CONF_TOKEN: token,
                CONF_DOMAIN_ID: domain_id,
            }
            data.pop(CONF_PASSWORD, None)
            return self.async_update_reload_and_abort(self._reauth_entry, data=data)

        await self.async_set_unique_id(f"{DOMAIN}_{mobile}")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"成都燃气 · {mobile[-4:]}",
            data={
                CONF_MOBILE: mobile,
                CONF_AUTH_TYPE: AUTH_SMS,
                CONF_TOKEN: token,
                CONF_DOMAIN_ID: domain_id,
            },
        )

    # -------------------------------------------------------------- blocking
    @staticmethod
    def _verify_user(client: CdgasClient, token: str) -> dict[str, Any]:
        user = client.get_user_info(token)
        if not isinstance(user, dict):
            raise CdgasApiError("用户信息返回格式异常")
        if not user.get("success"):
            raise CdgasAuthError(str(user.get("msg") or "获取用户信息失败"))
        return user

    def _send_sms_blocking(self, mobile: str) -> dict[str, Any]:
        client = CdgasClient()
        try:
            return client.send_sms_code(mobile)
        finally:
            client.close()

    def _login_password_blocking(
        self, mobile: str, password: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        client = CdgasClient()
        try:
            login = client.login_password(mobile, password)
            user = self._verify_user(client, login["token"])
            return login, user
        finally:
            client.close()

    def _login_sms_blocking(
        self, mobile: str, code: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        client = CdgasClient()
        try:
            login = client.login_sms(mobile, code)
            user = self._verify_user(client, login["token"])
            return login, user
        finally:
            client.close()