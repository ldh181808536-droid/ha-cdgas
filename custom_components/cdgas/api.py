"""成都燃气（微网厅）加密 API 客户端。

协议摘要：
1. 客户端生成 1024-bit RSA 密钥对，POST /api/sec/serverKey 提交客户端公钥，
   换回 secret（放到请求头 secret）和服务端 RSA 公钥。
2. 业务 POST 请求体为 {"data": AES-128-ECB(JSON), "key": RSA(AES key)}。
3. 服务端加密响应同样为 {"data": ..., "key": ...}，用客户端 RSA 私钥解出 AES key 后解密。
4. 登录后请求头携带 token。
"""

from __future__ import annotations

import base64
import json
import secrets
import string
from typing import Any

import requests
from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

BASE_URL = "https://m.cdgas.com"
API_PREFIX = "/api"
AES_CHARSET = string.ascii_uppercase + string.ascii_lowercase + string.digits
USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36 MicroMessenger/8.0"
)


class CdgasApiError(Exception):
    """成都燃气接口错误。"""


class CdgasAuthError(CdgasApiError):
    """登录态失效或凭据错误。"""


class CdgasClient:
    """线程不安全的同步客户端；请在 HA 执行器线程中调用。"""

    def __init__(self) -> None:
        self._session = requests.Session()
        self._private_key: rsa.RSAPrivateKey | None = None
        self._server_public_key: rsa.RSAPublicKey | None = None
        self._secret: str | None = None
        self._aes_key: str = self._new_aes_key()
        self._base_headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Origin": BASE_URL,
            "Referer": f"{BASE_URL}/page/index.html",
            "fromdomainid": "1",
            "part": "WECHAT",
            "formurl": "",
            "openid": "",
        }

    # ------------------------------------------------------------------ crypto
    @staticmethod
    def _new_aes_key() -> str:
        return "".join(secrets.choice(AES_CHARSET) for _ in range(16))

    @staticmethod
    def _aes_encrypt(aes_key: str, raw: bytes) -> str:
        padder = sym_padding.PKCS7(128).padder()
        padded = padder.update(raw) + padder.finalize()
        cipher = Cipher(algorithms.AES(aes_key.encode("utf-8")), modes.ECB())
        encryptor = cipher.encryptor()
        encrypted = encryptor.update(padded) + encryptor.finalize()
        return base64.b64encode(encrypted).decode("ascii")

    @staticmethod
    def _aes_decrypt(aes_key: bytes, data_b64: str) -> bytes:
        encrypted = base64.b64decode(data_b64)
        cipher = Cipher(algorithms.AES(aes_key), modes.ECB())
        decryptor = cipher.decryptor()
        padded = decryptor.update(encrypted) + decryptor.finalize()
        unpadder = sym_padding.PKCS7(128).unpadder()
        return unpadder.update(padded) + unpadder.finalize()

    def _generate_rsa(self) -> None:
        self._private_key = rsa.generate_private_key(public_exponent=65537, key_size=1024)

    def _public_key_b64(self) -> str:
        if self._private_key is None:
            raise CdgasApiError("RSA 密钥尚未生成")
        der = self._private_key.public_key().public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        return base64.b64encode(der).decode("ascii")

    def _load_server_public_key(self, b64: str) -> None:
        der = base64.b64decode(b64)
        key = serialization.load_der_public_key(der)
        if not isinstance(key, rsa.RSAPublicKey):
            raise CdgasApiError("服务端公钥格式异常")
        self._server_public_key = key

    def _encrypted_envelope(self, payload: dict[str, Any]) -> dict[str, str]:
        if self._server_public_key is None:
            raise CdgasApiError("尚未完成加密握手")
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        data_b64 = self._aes_encrypt(self._aes_key, raw)
        key_b64 = base64.b64encode(
            self._server_public_key.encrypt(
                self._aes_key.encode("utf-8"), asym_padding.PKCS1v15()
            )
        ).decode("ascii")
        return {"data": data_b64, "key": key_b64}

    def _open_encrypted_response(self, body: dict[str, Any]) -> dict[str, Any]:
        if self._private_key is None:
            raise CdgasApiError("客户端 RSA 私钥不存在")
        try:
            aes_key = self._private_key.decrypt(
                base64.b64decode(body["key"]), asym_padding.PKCS1v15()
            )
            raw = self._aes_decrypt(aes_key, body["data"])
            result = json.loads(raw.decode("utf-8"))
            if isinstance(result, dict):
                return result
            return {"success": True, "obj": result}
        except Exception as err:  # noqa: BLE001
            raise CdgasApiError(f"解密响应失败: {err}") from err

    # ----------------------------------------------------------------- network
    def _headers(self, token: str | None = None, include_secret: bool = True) -> dict[str, str]:
        headers = dict(self._base_headers)
        headers["Content-Type"] = "application/json;charset=UTF-8"
        if include_secret and self._secret:
            headers["secret"] = self._secret
        if token:
            headers["token"] = token
        return headers

    def _parse_raw_json(self, response: requests.Response) -> dict[str, Any]:
        try:
            parsed = response.json()
        except ValueError as err:
            text = response.text[:300] if response.text else ""
            raise CdgasApiError(f"HTTP {response.status_code} 非 JSON 响应: {text}") from err
        if not isinstance(parsed, dict):
            return {"success": response.ok, "obj": parsed}
        return parsed

    def _parse_response(self, response: requests.Response) -> dict[str, Any]:
        parsed = self._parse_raw_json(response)
        if "data" in parsed and "key" in parsed and isinstance(parsed.get("data"), str):
            opened = self._open_encrypted_response(parsed)
            if not response.ok and "success" not in opened:
                opened["success"] = False
            return opened
        if not response.ok and "success" not in parsed:
            parsed["success"] = False
        return parsed

    def handshake(self) -> None:
        """生成客户端 RSA 并换取 secret 与服务端公钥。"""
        self._generate_rsa()
        self._secret = None
        self._aes_key = self._new_aes_key()
        payload = {"key": self._public_key_b64(), "data": ""}
        response = self._session.post(
            f"{BASE_URL}{API_PREFIX}/sec/serverKey",
            json=payload,
            headers=self._headers(include_secret=False),
            timeout=20,
        )
        if not response.ok:
            raise CdgasApiError(f"加密握手失败: HTTP {response.status_code}")
        parsed = self._parse_raw_json(response)
        if not parsed.get("success"):
            raise CdgasApiError(f"加密握手失败: {parsed.get('msg') or parsed}")
        obj = parsed.get("obj") or {}
        secret = obj.get("key")
        server_key = obj.get("data")
        if not secret or not server_key:
            raise CdgasApiError("加密握手返回缺少 key/data")
        self._secret = str(secret)
        self._load_server_public_key(str(server_key))

    def _ensure_handshake(self) -> None:
        if self._secret is None or self._server_public_key is None or self._private_key is None:
            self.handshake()

    def _post_encrypted(
        self, path: str, payload: dict[str, Any], token: str | None = None, retry: bool = True
    ) -> dict[str, Any]:
        self._ensure_handshake()
        envelope = self._encrypted_envelope(payload)
        response = self._session.post(
            f"{BASE_URL}{path}",
            json=envelope,
            headers=self._headers(token=token),
            timeout=25,
        )
        parsed = self._parse_response(response)
        code = str(parsed.get("code") or "")
        # 加密会话失效时重新握手一次
        if retry and code in {"401", "403", "5001", "1001"}:
            self.handshake()
            return self._post_encrypted(path, payload, token=token, retry=False)
        return parsed

    def _get(self, path: str, token: str | None = None, retry: bool = True) -> dict[str, Any]:
        self._ensure_handshake()
        response = self._session.get(
            f"{BASE_URL}{path}",
            headers=self._headers(token=token),
            timeout=25,
        )
        parsed = self._parse_response(response)
        code = str(parsed.get("code") or "")
        if retry and code in {"401", "403", "5001", "1001"}:
            self.handshake()
            return self._get(path, token=token, retry=False)
        return parsed

    # ------------------------------------------------------------------- auth
    @staticmethod
    def _is_auth_failure(parsed: dict[str, Any]) -> bool:
        code = str(parsed.get("code") or "")
        msg = str(parsed.get("msg") or "")
        return code in {"110", "120", "401", "403"} or "未登录" in msg or "登录失效" in msg

    def login_password(self, mobile: str, password: str) -> dict[str, Any]:
        parsed = self._post_encrypted(
            f"{API_PREFIX}/login/doLoginByPwd",
            {"mobile": mobile, "password": password, "wechatProId": "", "agreement": True},
        )
        if not parsed.get("success"):
            raise CdgasAuthError(str(parsed.get("msg") or "手机号或密码错误"))
        obj = parsed.get("obj") or {}
        token = obj.get("token") if isinstance(obj, dict) else None
        if not token:
            raise CdgasApiError("登录成功但未返回 token")
        return {"token": str(token), "domain_id": obj.get("domainId")}

    def send_sms_code(self, mobile: str) -> dict[str, Any]:
        return self._post_encrypted(
            f"{API_PREFIX}/login/getMobileCode", {"mobile": mobile, "type": 1}
        )

    def login_sms(self, mobile: str, code: str) -> dict[str, Any]:
        parsed = self._post_encrypted(
            f"{API_PREFIX}/login/doLogin",
            {
                "mobile": mobile,
                "mobileCode": code,
                "wechatProId": "",
                "agreement": True,
            },
        )
        if not parsed.get("success"):
            raise CdgasAuthError(str(parsed.get("msg") or "验证码错误"))
        obj = parsed.get("obj") or {}
        token = obj.get("token") if isinstance(obj, dict) else None
        if not token:
            raise CdgasApiError("登录成功但未返回 token")
        return {"token": str(token), "domain_id": obj.get("domainId")}

    # -------------------------------------------------------------- business
    def get_user_info(self, token: str) -> dict[str, Any]:
        return self._get(f"{API_PREFIX}/my/getUserInfo", token=token)

    def get_default_card(self, token: str) -> dict[str, Any]:
        """默认燃气户号卡片（前端 getDefaultCardInfo 实际调用的接口）。"""
        return self._post_encrypted(f"{API_PREFIX}/gascard/getOften", {}, token=token)

    def get_cards(self, token: str) -> dict[str, Any]:
        """全部已绑定燃气卡列表。"""
        return self._post_encrypted(f"{API_PREFIX}/gascard/getCarData", {}, token=token)

    def get_domain_cards(self, token: str) -> dict[str, Any]:
        """各域已绑定燃气卡列表。"""
        return self._post_encrypted(f"{API_PREFIX}/gascard/getDomainCarData", {}, token=token)

    def get_card_count(self, token: str, domain_id: int = 1) -> dict[str, Any]:
        return self._post_encrypted(
            f"{API_PREFIX}/gascard/getCarDataNum", {"domainId": domain_id}, token=token
        )

    def get_account_info(self, cons_no: str, token: str) -> dict[str, Any]:
        return self._post_encrypted(
            f"{API_PREFIX}/micro/bill/accountInfo", {"consNo": cons_no}, token=token
        )

    def get_arrearage(self, cons_no: str, token: str) -> dict[str, Any]:
        return self._post_encrypted(
            f"{API_PREFIX}/micro/bill/arrearage", {"consNo": cons_no}, token=token
        )

    def get_fee_records(
        self, cons_no: str, token: str, page_no: int = 1, page_size: int = 24
    ) -> dict[str, Any]:
        return self._post_encrypted(
            f"{API_PREFIX}/micro/bill/feeRecord",
            {
                "consNo": cons_no,
                "pageNo": page_no,
                "pageSize": page_size,
                "settleFlag": "",
                "beginTime": "",
                "endTime": "",
                "feeType": 0,
            },
            token=token,
        )

    def get_meter_records(
        self, cons_no: str, token: str, page_no: int = 1, page_size: int = 12
    ) -> dict[str, Any]:
        return self._post_encrypted(
            f"{API_PREFIX}/micro/readMeter/list",
            {"consNo": cons_no, "pageNo": page_no, "pageSize": page_size},
            token=token,
        )

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:  # noqa: BLE001
            pass