"""штука для запросов в 3x-ui.
там вход по кукам: сначала /login, потом этой же сессией ходим дальше.
если сессия отвалилась то пробуем войти ещё раз. на старых форках пути могут отличаться"""
from __future__ import annotations

import json
import logging
import uuid as uuid_lib
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)


class XUIError(Exception):
    pass


class XUIClient:
    def __init__(self, base_url: str, web_base_path: str, username: str, password: str):
        self.base_url = base_url.rstrip("/")
        self.web_base_path = ("/" + web_base_path.strip("/")) if web_base_path else ""
        self.username = username
        self.password = password
        self._client = httpx.AsyncClient(base_url=self.base_url, timeout=20.0, verify=False)
        self._logged_in = False

    def _url(self, path: str) -> str:
        return f"{self.web_base_path}{path}"

    async def close(self):
        await self._client.aclose()

    async def login(self):
        resp = await self._client.post(
            self._url("/login"),
            data={"username": self.username, "password": self.password},
        )
        resp.raise_for_status()
        data = resp.json()
        if not data.get("success"):
            raise XUIError(f"Не удалось залогиниться в 3x-ui: {data.get('msg')}")
        self._logged_in = True
        logger.info("3x-ui: логин выполнен")

    async def _request(self, method: str, path: str, **kwargs) -> dict:
        if not self._logged_in:
            await self.login()

        resp = await self._client.request(method, self._url(path), **kwargs)

            # кука походу протухла, логинимся ещё раз
        if resp.status_code in (401, 403):
            await self.login()
            resp = await self._client.request(method, self._url(path), **kwargs)

        resp.raise_for_status()
        data = resp.json()
        if not data.get("success", True) and "obj" not in data:
            raise XUIError(f"3x-ui API error on {path}: {data.get('msg')}")
        return data

    # инбаунды

    async def get_inbound(self, inbound_id: int) -> dict:
        data = await self._request("GET", f"/panel/api/inbounds/get/{inbound_id}")
        return data["obj"]

    async def list_inbounds(self) -> list[dict]:
        data = await self._request("GET", "/panel/api/inbounds/list")
        return data["obj"]

    # клиенты

    async def add_client(
        self,
        inbound_id: int,
        email: str,
        days: int = 0,
        total_gb: int = 0,
        limit_ip: int = 1,
        client_uuid: Optional[str] = None,
        flow: str = "xtls-rprx-vision",
    ) -> str:
        """
        Добавляет клиента в инбаунд. Возвращает uuid клиента.
        days=0 -> бессрочно. total_gb=0 -> безлимитный трафика.
        limit_ip=1 -> один одновременный подключённый IP.
        """
        client_uuid = client_uuid or str(uuid_lib.uuid4())
        expiry_time_ms = 0
        if days > 0:
            import time

            expiry_time_ms = int((time.time() + days * 86400) * 1000)

        total_bytes = total_gb * 1024 * 1024 * 1024 if total_gb > 0 else 0

        client_obj = {
            "id": client_uuid,
            "email": email,
            "enable": True,
            "expiryTime": expiry_time_ms,
            "totalGB": total_bytes,
            "flow": flow,
            "limitIp": limit_ip,
            "subId": str(uuid_lib.uuid4())[:16],
        }

        settings = {"clients": [client_obj]}

        await self._request(
            "POST",
            "/panel/api/inbounds/addClient",
            json={"id": inbound_id, "settings": json.dumps(settings)},
        )
        return client_uuid

    async def update_client(
        self,
        inbound_id: int,
        client_uuid: str,
        email: str,
        days: int = 0,
        total_gb: int = 0,
        limit_ip: int = 1,
        enable: bool = True,
        flow: str = "xtls-rprx-vision",
        expires_at_ts: Optional[int] = None,
    ):
        """
        Обновляет существующего клиента (например, продление подписки).

        expires_at_ts (unix-секунды) имеет приоритет над days — используй его,
        когда нужно продлить от текущего срока действия ключа, а не от "сейчас"
        (иначе при продлении заранее пользователь потеряет остаток времени).
        Если expires_at_ts не передан, срок считается как now + days.
        """
        if expires_at_ts is not None:
            expiry_time_ms = int(expires_at_ts * 1000) if expires_at_ts > 0 else 0
        else:
            expiry_time_ms = 0
            if days > 0:
                import time

                expiry_time_ms = int((time.time() + days * 86400) * 1000)
        total_bytes = total_gb * 1024 * 1024 * 1024 if total_gb > 0 else 0

        client_obj = {
            "id": client_uuid,
            "email": email,
            "enable": enable,
            "expiryTime": expiry_time_ms,
            "totalGB": total_bytes,
            "flow": flow,
            "limitIp": limit_ip,
        }
        settings = {"clients": [client_obj]}

        await self._request(
            "POST",
            f"/panel/api/inbounds/updateClient/{client_uuid}",
            json={"id": inbound_id, "settings": json.dumps(settings)},
        )

    async def delete_client(self, inbound_id: int, client_uuid: str):
        await self._request(
            "POST", f"/panel/api/inbounds/{inbound_id}/delClient/{client_uuid}"
        )

    # собираем ссылку клиенту

    def build_client_link(
        self,
        inbound: dict,
        client_uuid: str,
        email: str,
        public_host: str,
        public_port: str,
    ) -> str:
        """
        Строит vless:// ссылку из настроек инбаунда (streamSettings) и uuid клиента.
        Поддерживает наиболее частый в 3x-ui случай: VLESS + Reality/TCP.
        Для других протоколов (VMess, Trojan, Shadowsocks) формат ссылки отличается —
        при необходимости расширь эту функцию под свой протокол.
        """
        protocol = inbound.get("protocol", "vless")
        stream = json.loads(inbound.get("streamSettings", "{}"))
        network = stream.get("network", "tcp")
        security = stream.get("security", "none")

        params = {"type": network, "security": security}

        if security == "reality":
            reality = stream.get("realitySettings", {})
            settings = reality.get("settings", {})
            params["pbk"] = settings.get("publicKey", "")
            params["fp"] = settings.get("fingerprint", "chrome")
            params["sni"] = (reality.get("serverNames") or [""])[0]
            params["sid"] = (reality.get("shortIds") or [""])[0]
            params["spx"] = "%2F"
        elif security == "tls":
            tls = stream.get("tlsSettings", {})
            params["sni"] = (tls.get("serverName") or public_host)
            params["fp"] = tls.get("fingerprint", "chrome")

        if network == "ws":
            ws = stream.get("wsSettings", {})
            params["path"] = quote(ws.get("path", "/"))
            host_header = ws.get("headers", {}).get("Host")
            if host_header:
                params["host"] = host_header

        flow = "xtls-rprx-vision" if security == "reality" else ""
        if flow:
            params["flow"] = flow

        query = "&".join(f"{k}={v}" for k, v in params.items() if v != "")
        return f"{protocol}://{client_uuid}@{public_host}:{public_port}?{query}#{quote(email)}"
