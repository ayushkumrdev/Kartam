"""Per-device keys and short-lived session tokens.

Each laptop gets its own key (shown once, stored here only as a SHA-256 hash). The laptop
trades it at ``POST /v1/token`` for a signed session token that lives a few minutes, and
opens the WebSocket with that token in the ``Authorization`` header, never in the URL.
Revoking a device stops it at its next token request.

Manage devices:
    uv run python -m kartam_server.devices add ayush-laptop --name "Ayush's laptop"
    uv run python -m kartam_server.devices list
    uv run python -m kartam_server.devices revoke ayush-laptop
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import re
import secrets
import sys
import time
from dataclasses import dataclass
from pathlib import Path

_DEVICE_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class DeviceRegistry:
    """devices.json: {"devices": {"<id>": {"key_sha256": ..., "name": ..., "revoked": false}}}.
    Read on every lookup, so edits and revocations apply without a restart."""

    def __init__(self, path: Path):
        self.path = path

    def _load(self) -> dict:
        if not self.path.exists():
            return {"devices": {}}
        return json.loads(self.path.read_text("utf-8"))

    def _save(self, data: dict) -> None:
        self.path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def add(self, device_id: str, name: str = "") -> str:
        if not _DEVICE_ID.match(device_id):
            raise ValueError("device id: 2-64 of a-z 0-9 . _ -, starting with a letter or digit")
        data = self._load()
        if device_id in data["devices"]:
            raise ValueError(f"{device_id} already exists; revoke it or pick another id")
        key = "kd_" + secrets.token_urlsafe(32)
        data["devices"][device_id] = {"key_sha256": hash_key(key), "name": name,
                                      "created": int(time.time()), "revoked": False}
        self._save(data)
        return key

    def revoke(self, device_id: str) -> None:
        data = self._load()
        if device_id not in data["devices"]:
            raise KeyError(device_id)
        data["devices"][device_id]["revoked"] = True
        self._save(data)

    def list(self) -> dict:
        return self._load()["devices"]

    def verify(self, device_id: str, key: str) -> bool:
        dev = self._load()["devices"].get(device_id)
        if not dev or dev.get("revoked"):
            return False
        return hmac.compare_digest(dev["key_sha256"], hash_key(key))


@dataclass(frozen=True)
class SessionToken:
    device: str
    expires: int


class TokenSigner:
    """HMAC-SHA256 tokens: base64(payload).base64(signature). No external dependencies."""

    def __init__(self, secret: bytes, ttl_s: int = 900):
        self.secret, self.ttl_s = secret, ttl_s

    def issue(self, device: str, now: float | None = None) -> tuple[str, int]:
        exp = int((now or time.time()) + self.ttl_s)
        body = _b64(json.dumps({"dev": device, "exp": exp}, separators=(",", ":")).encode())
        sig = _b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}", self.ttl_s

    def verify(self, token: str, now: float | None = None) -> SessionToken | None:
        try:
            body, sig = token.split(".")
            want = _b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
            if not hmac.compare_digest(sig, want):
                return None
            data = json.loads(_unb64(body))
            if data["exp"] < (now or time.time()):
                return None
            return SessionToken(device=str(data["dev"]), expires=int(data["exp"]))
        except (ValueError, KeyError, TypeError):
            return None


def bearer(header: str | None) -> str | None:
    if header and header[:7].lower() == "bearer ":
        return header[7:].strip() or None
    return None


def main(argv: list[str] | None = None) -> int:
    from .config import settings

    p = argparse.ArgumentParser(prog="python -m kartam_server.devices")
    p.add_argument("--file", default=settings.devices_file or "devices.json")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="create a device key (printed once)")
    a.add_argument("device_id")
    a.add_argument("--name", default="")
    r = sub.add_parser("revoke")
    r.add_argument("device_id")
    sub.add_parser("list")
    args = p.parse_args(argv)

    reg = DeviceRegistry(Path(args.file))
    try:
        if args.cmd == "add":
            key = reg.add(args.device_id, args.name)
            print(f"Device {args.device_id} added to {args.file}.")
            print("On that laptop set these (the key is shown only now):")
            print(f"  KARTAM_DEVICE_ID={args.device_id}")
            print(f"  KARTAM_DEVICE_KEY={key}")
        elif args.cmd == "revoke":
            reg.revoke(args.device_id)
            print(f"Revoked {args.device_id}.")
        else:
            for dev_id, d in reg.list().items():
                state = "revoked" if d.get("revoked") else "active"
                print(f"{dev_id:24} {state:8} {d.get('name', '')}")
    except (ValueError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
