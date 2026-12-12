"""Minimal Telegram Bot API client (standard library only, supports photo upload)."""

from __future__ import annotations

import json
import uuid
import urllib.request


class Telegram:
    def __init__(self, token: str):
        self.base = f"https://api.telegram.org/bot{token}"

    def call(self, method: str, **params) -> dict:
        params = {k: v for k, v in params.items() if v is not None}
        req = urllib.request.Request(
            f"{self.base}/{method}",
            data=json.dumps(params).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.load(resp)
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method}: {data.get('description')}")
        return data["result"]

    def send(self, chat_id: int, text: str, reply_markup: dict | None = None) -> dict:
        return self.call("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML",
                         reply_markup=reply_markup, disable_web_page_preview=True)

    def edit(self, chat_id: int, message_id: int, text: str, reply_markup: dict | None = None) -> None:
        try:
            self.call("editMessageText", chat_id=chat_id, message_id=message_id, text=text,
                      parse_mode="HTML", reply_markup=reply_markup)
        except RuntimeError as exc:  # "message is not modified" is harmless
            if "not modified" not in str(exc):
                raise

    def answer(self, callback_id: str, text: str | None = None) -> None:
        try:
            self.call("answerCallbackQuery", callback_query_id=callback_id, text=text)
        except Exception:
            pass

    def action(self, chat_id: int, action: str = "upload_photo") -> None:
        try:
            self.call("sendChatAction", chat_id=chat_id, action=action)
        except Exception:
            pass

    def photo(self, chat_id: int, png: bytes, caption: str = "", reply_markup: dict | None = None) -> None:
        boundary = uuid.uuid4().hex
        fields = {"chat_id": str(chat_id), "caption": caption[:1024], "parse_mode": "HTML"}
        if reply_markup:
            fields["reply_markup"] = json.dumps(reply_markup)
        body = b""
        for k, v in fields.items():
            body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode()
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"chart.png\"\r\n"
                 "Content-Type: image/png\r\n\r\n").encode() + png + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(f"{self.base}/sendPhoto", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.load(resp)
        if not data.get("ok"):
            raise RuntimeError(f"Telegram sendPhoto: {data.get('description')}")
