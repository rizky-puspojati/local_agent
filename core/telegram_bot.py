import os
import re
import threading
import time
from typing import Any, Dict, Optional

import requests

from core import llm, memory


class TelegramBotService:
    def __init__(self) -> None:
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._offset = 0
        self._last_error: str = ""
        self._bot_username: str = ""
        self._last_chat_id: str = ""
        self._messages_handled: int = 0

    def status(self) -> Dict[str, Any]:
        token = memory.get_setting("telegram_bot_token", "").strip()
        allowed_id = memory.get_setting("telegram_allowed_chat_id", "").strip()
        return {
            "running": self._running,
            "configured": bool(token),
            "bot_username": self._bot_username,
            "allowed_chat_id": allowed_id,
            "last_seen_chat_id": self._last_chat_id,
            "messages_handled": self._messages_handled,
            "last_error": self._last_error,
        }

    def start(self) -> Dict[str, Any]:
        token = memory.get_setting("telegram_bot_token", "").strip()
        if not token:
            self._last_error = "Bot Token belum diisi di Pengaturan."
            return {"ok": False, "error": self._last_error, "status": self.status()}

        if self._running and self._thread and self._thread.is_alive():
            return {"ok": True, "message": "Telegram Bot WALLE sudah berjalan.", "status": self.status()}

        try:
            resp = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=8)
            data = resp.json()
            if not data.get("ok"):
                self._last_error = f"Token tidak valid: {data.get('description', 'Unknown error')}"
                return {"ok": False, "error": self._last_error, "status": self.status()}
            self._bot_username = data.get("result", {}).get("username", "")
            self._last_error = ""
        except Exception as e:
            self._last_error = f"Gagal terhubung ke server Telegram: {e}"
            return {"ok": False, "error": self._last_error, "status": self.status()}

        self._running = True
        memory.update_settings({"telegram_enabled": "true"})
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()
        return {
            "ok": True,
            "message": f"Telegram Bot WALLE (@{self._bot_username}) berhasil dijalankan!",
            "status": self.status(),
        }

    def stop(self) -> Dict[str, Any]:
        self._running = False
        memory.update_settings({"telegram_enabled": "false"})
        return {"ok": True, "message": "Telegram Bot WALLE dihentikan.", "status": self.status()}

    def _send_text(self, token: str, chat_id: Any, text: str) -> None:
        clean = re.sub(r"\[\[FILE_ACTION:[^\]]+\]\]", "", text)
        try:
            requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": clean[:4000]},
                timeout=10,
            )
        except Exception as e:
            self._last_error = f"sendMessage gagal: {e}"

    def _send_photo(self, token: str, chat_id: Any, filepath: str, caption: str = "") -> None:
        clean_cap = re.sub(r"\[\[FILE_ACTION:[^\]]+\]\]", "", caption)
        if not filepath or not os.path.exists(filepath):
            self._send_text(token, chat_id, clean_cap)
            return
        try:
            with open(filepath, "rb") as f:
                requests.post(
                    f"https://api.telegram.org/bot{token}/sendPhoto",
                    data={"chat_id": chat_id, "caption": clean_cap[:1000]},
                    files={"photo": f},
                    timeout=25,
                )
        except Exception as e:
            self._last_error = f"sendPhoto gagal: {e}"
            self._send_text(token, chat_id, clean_cap)

    def _handle_update(self, token: str, upd: Dict[str, Any]) -> None:
        msg = upd.get("message") or {}
        text = (msg.get("text") or "").strip()
        chat = msg.get("chat") or {}
        chat_id = str(chat.get("id") or "")
        if not text or not chat_id:
            return

        self._last_chat_id = chat_id
        allowed_id = memory.get_setting("telegram_allowed_chat_id", "").strip()
        if allowed_id and chat_id != allowed_id:
            self._send_text(
                token,
                chat_id,
                f"⛔ Akses ditolak. Chat ID Anda ({chat_id}) tidak terdaftar di Allowed Chat ID WALLE.",
            )
            return

        self._messages_handled += 1

        if text.lower().startswith("/start") or text.lower().startswith("/help"):
            welcome = (
                f"🤖 Halo! Saya WALLE (Local Productivity Agent di PC Anda).\n"
                f"Chat ID Anda: {chat_id}\n\n"
                f"Shortcut Cepat:\n"
                f"• /status — Cek RAM, Baterai, Disk, & Jendela Aktif PC\n"
                f"• /todo — Lihat To-Do List\n"
                f"• /notes — Lihat Catatan Harian\n"
                f"• /screen — Ambil Screenshot Layar PC & Analisis\n"
                f"• /cam — Ambil Foto Webcam PC & Analisis\n\n"
                f"Atau ketik perintah langsung seperti:\n"
                f"- \"Cari file laporan\"\n"
                f"- \"Tambah tugas kirim laporan jam 5\"\n"
                f"- \"Buka kalkulator\""
            )
            self._send_text(token, chat_id, welcome)
            return

        mapped_command = text
        if text.lower() == "/status":
            mapped_command = "status pc"
        elif text.lower() == "/todo":
            mapped_command = "lihat tugas"
        elif text.lower() == "/notes":
            mapped_command = "lihat catatan"
        elif text.lower() == "/screen":
            mapped_command = "screenshot layar"
        elif text.lower() == "/cam":
            mapped_command = "lihat kamera"

        res = llm.process_user_message(mapped_command, source="telegram", session_id="default")
        reply = res.get("assistant_message", {}).get("content", "Selesai.")
        img_path = res.get("image_filepath")
        if img_path and os.path.exists(img_path):
            self._send_photo(token, chat_id, img_path, caption=reply)
        else:
            self._send_text(token, chat_id, reply)

    def _poll_loop(self) -> None:
        while self._running:
            token = memory.get_setting("telegram_bot_token", "").strip()
            if not token:
                self._running = False
                break
            try:
                resp = requests.get(
                    f"https://api.telegram.org/bot{token}/getUpdates",
                    params={"offset": self._offset, "timeout": 15},
                    timeout=20,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    for upd in data.get("result", []):
                        self._offset = max(self._offset, int(upd["update_id"]) + 1)
                        self._handle_update(token, upd)
                else:
                    time.sleep(3)
            except Exception as e:
                self._last_error = str(e)
                time.sleep(4)


telegram_service = TelegramBotService()
