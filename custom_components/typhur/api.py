"""Typhur cloud API: signed HTTPS requests, login, devices, MQTT broker and client certificate.

No Home Assistant imports: this file is tested on its own.
The API is not official. The request layout and the app constants below are what the Typhur app uses;
they are the same for every user and are not secret.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from typing import Any

import aiohttp

BASE_URL = {"eu": "https://api.iot.typhur.de", "us": "https://api.iot.typhur.com"}
DEFAULT_COUNTRY = {"eu": "BE", "us": "US"}

# Constants of the Typhur app (needed to sign a request)
APP_ID = "ap206cba3069ed4a11"
APP_VERSION = "4200"
SIGN_KEY = "7d02d81bd7f4483a9a0ac580f2b6ad44"

CODE_OK = "0"
CODE_TOKEN_EXPIRED = "52"


class TyphurError(Exception):
    """The API gave an error, or could not be reached."""


class TyphurAuthError(TyphurError):
    """Wrong login, or the token can not be renewed."""


def md5_hex(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()


def client_sn(seed: str) -> str:
    """A fixed "phone serial number" per installation (the API wants one)."""
    return md5_hex(f"ha-typhur-{seed}")


def sign_headers(token: str, body: str, *, region: str, device_sn: str,
                 nonce: str | None = None, timestamp: str | None = None) -> dict[str, str]:
    """The headers of one request, with its MD5 signature.

    The signature is MD5 of: key | sorted x-headers as "k=v;k=v" | body.
    The token is always part of the signature, also when it is "none" (before login).
    """
    pairs = [
        ("x-appId", APP_ID),
        ("x-appVersion", APP_VERSION),
        ("x-deviceSn", device_sn),
        ("x-lang", "en_US"),
        ("x-nonce", nonce or uuid.uuid4().hex),
        ("x-region", region),
        ("x-timestamp", timestamp or str(int(time.time() * 1000))),
        ("x-token", token),
    ]
    raw = SIGN_KEY + "|" + ";".join(f"{k}={v}" for k, v in pairs) + "|" + body
    headers = {k: v for k, v in pairs if v}
    headers["x-sign"] = md5_hex(raw)
    headers["Content-Type"] = "application/json"
    return headers


@dataclass
class Certificate:
    client_id: str
    cert_pem: bytes
    key_pem: bytes


def p12_to_pem(p12: bytes, password: str) -> tuple[bytes, bytes]:
    """PKCS#12 → (certificate chain PEM, private key PEM). The Typhur file can use old ciphers."""
    try:
        from cryptography.hazmat.primitives.serialization import (
            Encoding,
            NoEncryption,
            PrivateFormat,
            pkcs12,
        )

        key, cert, extra = pkcs12.load_key_and_certificates(p12, password.encode())
        if key is None or cert is None:
            raise ValueError("no key or certificate in the p12 file")
        chain = cert.public_bytes(Encoding.PEM) + b"".join(c.public_bytes(Encoding.PEM) for c in extra or [])
        return chain, key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    except Exception:  # noqa: BLE001 - fall back to the openssl tool for legacy ciphers
        pass
    with tempfile.NamedTemporaryFile(suffix=".p12") as f:
        f.write(p12)
        f.flush()
        out = []
        for part in ("-nokeys", "-nocerts"):
            res = subprocess.run(
                ["openssl", "pkcs12", "-legacy", "-in", f.name, "-passin", f"pass:{password}", part, "-nodes"],
                capture_output=True, check=False, timeout=30,
            )
            if res.returncode != 0:
                raise TyphurError(f"Could not read the Typhur certificate: {res.stderr.decode()[:200]}")
            out.append(res.stdout)
        return out[0], out[1]


class TyphurApi:
    """Signed calls to the Typhur API."""

    def __init__(self, session: aiohttp.ClientSession, region: str = "eu", country: str | None = None,
                 device_sn: str | None = None) -> None:
        if region not in BASE_URL:
            raise ValueError(f"unknown region {region}")
        self._session = session
        self._base = BASE_URL[region]
        self.country = (country or DEFAULT_COUNTRY[region]).upper()
        self.device_sn = device_sn or client_sn("default")
        self.token: str | None = None

    async def _post(self, path: str, body: dict[str, Any] | None = None, *, token: str | None = None) -> Any:
        text = json.dumps(body or {}, separators=(",", ":"))
        headers = sign_headers(token if token is not None else (self.token or "none"), text,
                               region=self.country, device_sn=self.device_sn)
        try:
            async with self._session.post(f"{self._base}{path}", data=text, headers=headers,
                                          timeout=aiohttp.ClientTimeout(total=20)) as resp:
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise TyphurError(f"{path}: {err}") from err
        if not isinstance(data, dict):
            raise TyphurError(f"{path}: unexpected answer")
        code = str(data.get("code"))
        if code == CODE_TOKEN_EXPIRED:
            raise TyphurAuthError("token expired")
        if code != CODE_OK:
            raise TyphurError(f"{path}: {data.get('msg')} (code {code})")
        return data.get("data")

    async def login(self, email: str, password_md5: str) -> str:
        """Log in. The password goes as its MD5 hash; the result is the token."""
        body = {"accountName": email, "accountPassword": password_md5, "deviceInfo": "HomeAssistant"}
        try:
            data = await self._post("/app/account/login", body, token="none")
        except TyphurAuthError as err:
            raise TyphurAuthError(str(err)) from err
        except TyphurError as err:
            raise TyphurAuthError(str(err)) from err
        token = (data or {}).get("token")
        if not token:
            raise TyphurAuthError("no token in the login answer")
        self.token = token
        return token

    async def devices(self) -> list[dict[str, Any]]:
        return list(await self._post("/app/device/bind/list") or [])

    async def broker(self) -> tuple[str, int]:
        """Address of the AWS IoT broker for this account (from the server settings)."""
        for entry in await self._post("/app/dict/list") or []:
            if entry.get("dictKey") == "mqtt_conn_param":
                value = entry.get("dictValue") or {}
                if isinstance(value, str):
                    value = json.loads(value)
                return str(value["endpoint"]), int(value.get("port", 8883))
        raise TyphurError("no MQTT broker in the server settings")

    async def certificate(self) -> tuple[str, bytes, str]:
        """Apply for a client certificate: (client id, p12 file, p12 password)."""
        data = await self._post("/app/mqtt/cert/apply") or {}
        try:
            async with self._session.get(data["p12Url"], timeout=aiohttp.ClientTimeout(total=30)) as resp:
                p12 = await resp.read()
        except (KeyError, aiohttp.ClientError, TimeoutError) as err:
            raise TyphurError(f"certificate download: {err}") from err
        return str(data["clientId"]), p12, str(data["p12Password"])


def topic_candidates(device: dict[str, Any], known: str | None = None) -> list[str]:
    """Subscribe topics to try for one device, best first.

    AWS IoT drops the connection on a topic that the certificate may not use (no wildcard), so the
    integration tries these in order and keeps the one that works.
    """
    dev_id = str(device["deviceId"])
    out: list[str] = []
    subs = device.get("subTopics")
    for t in (subs if isinstance(subs, (list, tuple)) else [subs] if subs else []):
        if t and str(t) not in out:
            out.append(str(t))
    for key in ("deviceModel", "deviceType", "productType"):
        seg = device.get(key)
        if seg and f"device/{seg}/{dev_id}/pub" not in out:
            out.append(f"device/{seg}/{dev_id}/pub")
    if f"device/thermometer/{dev_id}/pub" not in out:
        out.append(f"device/thermometer/{dev_id}/pub")
    if known and known in out:
        out.remove(known)
    if known:
        out.insert(0, known)
    return out
