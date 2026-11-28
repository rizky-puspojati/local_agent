import argparse
import importlib
import json
import mimetypes
import os
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict

from core import audio_vision, llm, memory, telegram_bot
from tools import notes_tools, system_tools, web_tools


def _hot_reload_modules() -> None:
    """Hot-reload tool and router modules so code updates apply immediately without server restart."""
    try:
        importlib.reload(system_tools)
        importlib.reload(notes_tools)
        importlib.reload(web_tools)
        importlib.reload(audio_vision)
        importlib.reload(llm)
    except Exception:
        pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")


def build_dashboard_payload(session_id: str = "") -> Dict[str, Any]:
    sessions = memory.list_sessions()
    active_id = session_id.strip() if session_id else ""
    valid_ids = {s["id"] for s in sessions}
    if not active_id or active_id not in valid_ids:
        active_id = sessions[0]["id"]

    return {
        "ok": True,
        "active_session_id": active_id,
        "sessions": sessions,
        "settings": memory.get_settings(),
        "ollama": llm.check_ollama_status(),
        "system": system_tools.get_system_status(),
        "telegram": telegram_bot.telegram_service.status(),
        "messages": memory.get_messages(session_id=active_id, limit=80),
        "todos": memory.list_todos(include_completed=True),
        "notes": memory.list_notes(),
        "facts": memory.list_facts(),
    }


def handle_api_post(path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if path == "/api/chat":
        _hot_reload_modules()
        message = payload.get("message", "")
        source = payload.get("source", "web")
        session_id = payload.get("session_id", "default") or "default"
        speak = source == "voice"
        return llm.process_user_message(message, source=source, session_id=session_id, speak_reply=speak)

    if path == "/api/chat/clear":
        session_id = payload.get("session_id", "default") or "default"
        memory.clear_messages(session_id=session_id)
        return {"ok": True}

    if path == "/api/sessions/create":
        title = payload.get("title", "Chat Baru")
        sess = memory.create_session(title=title)
        return {"ok": True, "session": sess, "sessions": memory.list_sessions()}

    if path == "/api/sessions/rename":
        session_id = payload.get("session_id", "")
        title = payload.get("title", "")
        ok = memory.rename_session(session_id, title)
        return {"ok": ok, "sessions": memory.list_sessions()}

    if path == "/api/sessions/delete":
        session_id = payload.get("session_id", "")
        return memory.delete_session(session_id)

    if path == "/api/voice/listen":
        return audio_vision.listen_push_to_talk()

    if path == "/api/vision/webcam_browser":
        img_b64 = payload.get("image", "")
        prompt = payload.get("prompt", "Jelaskan apa yang terlihat di kamera ini")
        session_id = payload.get("session_id", "default") or "default"
        if not img_b64:
            return {"ok": False, "error": "Data gambar kamera kosong."}
        return llm.process_browser_webcam_snapshot(img_b64, prompt=prompt, session_id=session_id)

    if path == "/api/files/search":
        query = payload.get("query", "").strip()
        if not query:
            return {"ok": False, "error": "Masukkan nama file atau kata kunci pencarian."}
        return system_tools.search_files_everywhere(query, max_results=20, timeout_sec=6.0)

    if path == "/api/files/open":
        filepath = payload.get("path", "").strip()
        reveal = bool(payload.get("reveal", False))
        if not filepath:
            return {"ok": False, "error": "Path file kosong."}
        return system_tools.open_file_or_folder(filepath, reveal_in_explorer=reveal)

    if path == "/api/todos":
        title = payload.get("title", "").strip()
        if not title:
            return {"ok": False, "error": "Judul tugas tidak boleh kosong."}
        return notes_tools.add_todo_item(
            title=title,
            priority=payload.get("priority", "normal"),
            due_date=payload.get("due_date", ""),
        )

    if path == "/api/todos/toggle":
        todo_id = int(payload.get("id", 0))
        updated = memory.toggle_todo(todo_id)
        return {"ok": bool(updated), "todo": updated}

    if path == "/api/todos/delete":
        todo_id = int(payload.get("id", 0))
        return {"ok": memory.delete_todo(todo_id)}

    if path == "/api/notes":
        title = payload.get("title", "").strip()
        content = payload.get("content", "").strip()
        if not title or not content:
            return {"ok": False, "error": "Judul dan isi catatan wajib diisi."}
        return notes_tools.create_or_update_note(
            title=title,
            content=content,
            tags=payload.get("tags", ""),
        )

    if path == "/api/notes/delete":
        note_id = int(payload.get("id", 0))
        return {"ok": memory.delete_note(note_id)}

    if path == "/api/facts":
        fact = payload.get("fact", "").strip()
        if not fact:
            return {"ok": False, "error": "Fakta tidak boleh kosong."}
        return {"ok": True, "fact": memory.add_fact(fact)}

    if path == "/api/facts/delete":
        fact_id = int(payload.get("id", 0))
        return {"ok": memory.delete_fact(fact_id)}

    if path == "/api/settings":
        updated = memory.update_settings(payload)
        return {"ok": True, "settings": updated}

    if path == "/api/telegram/toggle":
        action = payload.get("action", "start")
        if action == "stop":
            return telegram_bot.telegram_service.stop()
        return telegram_bot.telegram_service.start()

    if path == "/api/app/shutdown":
        import threading
        threading.Timer(0.4, lambda: os._exit(0)).start()
        return {"ok": True, "message": "Server WALLE dimatikan."}

    return {"ok": False, "error": f"Endpoint tidak ditemukan: {path}"}


class WALLERequestHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _send_json(self, data: Dict[str, Any], status: int = 200) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _serve_file(self, filepath: str) -> None:
        if not os.path.exists(filepath) or not os.path.isfile(filepath):
            self.send_error(404, "File not found")
            return
        mime, _ = mimetypes.guess_type(filepath)
        mime = mime or "application/octet-stream"
        with open(filepath, "rb") as f:
            content = f.read()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            self._serve_file(os.path.join(STATIC_DIR, "index.html"))
            return

        if path in ("/WALLE.png", "/images/WALLE.png", "/favicon.ico"):
            root_img = os.path.join(BASE_DIR, "WALLE.png")
            static_img = os.path.join(STATIC_DIR, "WALLE.png")
            self._serve_file(root_img if os.path.exists(root_img) else static_img)
            return

        if path == "/api/dashboard":
            qs = urllib.parse.parse_qs(parsed.query)
            sess_id = qs.get("session_id", [""])[0]
            self._send_json(build_dashboard_payload(session_id=sess_id))
            return

        if path == "/api/health":
            self._send_json({"ok": True, "app": "WALLE"})
            return

        if path.startswith("/static/"):
            rel = path[len("/static/") :].lstrip("/\\")
            target = os.path.abspath(os.path.join(STATIC_DIR, rel))
            if target.startswith(os.path.abspath(STATIC_DIR)):
                self._serve_file(target)
                return

        self.send_error(404, "Not Found")

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        try:
            payload = json.loads(raw_body) if raw_body else {}
        except Exception:
            payload = {}

        try:
            result = handle_api_post(parsed.path, payload)
            self._send_json(result, status=200)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, status=500)


# Keep alias for backward compatibility
LocalClawRequestHandler = WALLERequestHandler


def _ensure_desktop_shortcut() -> None:
    try:
        import win32com.client

        shell = win32com.client.Dispatch("WScript.Shell")
        desktop = shell.SpecialFolders("Desktop") or os.path.join(os.path.expanduser("~"), "Desktop")
        if not os.path.isdir(desktop):
            return
        lnk_path = os.path.join(desktop, "WALLE.lnk")
        if os.path.exists(lnk_path):
            return
        pythonw = os.path.join(BASE_DIR, "venv", "Scripts", "pythonw.exe")
        python_exe = os.path.join(BASE_DIR, "venv", "Scripts", "python.exe")
        sc = shell.CreateShortCut(lnk_path)
        sc.TargetPath = pythonw if os.path.exists(pythonw) else python_exe
        sc.Arguments = os.path.join(BASE_DIR, "walle_app.pyw")
        sc.WorkingDirectory = BASE_DIR
        ico_path = os.path.join(BASE_DIR, "WALLE.ico")
        if os.path.exists(ico_path):
            sc.IconLocation = f"{ico_path},0"
        sc.Description = "WALLE - Hybrid AI Productivity Agent"
        sc.Save()
    except Exception:
        pass


def run_server(host: str = "127.0.0.1", port: int = 8000, open_browser: bool = True) -> None:
    memory.init_db()
    _ensure_desktop_shortcut()
    try:
        import walle_app
        walle_app.ensure_desktop_shortcut()
    except Exception:
        pass
    if (
        memory.get_setting("telegram_enabled", "false").lower() == "true"
        and memory.get_setting("telegram_bot_token", "").strip()
    ):
        telegram_bot.telegram_service.start()

    url = f"http://{host}:{port}"
    server = ThreadingHTTPServer((host, port), WALLERequestHandler)
    print("=" * 60)
    print("🤖 WALLE — Local AI Productivity Agent")
    print(f"🌐 Web Dashboard : {url}")
    print(f"🧠 Model Chat    : {memory.get_setting('chat_model', 'llama3')}")
    print(f"👁️ Model Vision  : {memory.get_setting('vision_model', 'llava')}")
    print("Tekan Ctrl+C di terminal untuk menghentikan server WALLE.")
    print("=" * 60)

    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nMenghentikan WALLE...")
    finally:
        telegram_bot.telegram_service.stop()
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="WALLE Productivity Agent Server")
    parser.add_argument("--host", default="127.0.0.1", help="Host address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port number (default: 8000)")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser on startup")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port, open_browser=not args.no_browser)
