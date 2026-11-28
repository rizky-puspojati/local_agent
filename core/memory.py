import os
import sqlite3
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "agent_memory.db")

_db_lock = threading.Lock()

DEFAULT_SETTINGS = {
    "tts_enabled": "false",
    "ai_provider": "hybrid",  # 'hybrid', 'gemini', 'groq', 'ollama'
    "gemini_api_key": "",
    "gemini_model": "gemini-2.5-flash",
    "groq_api_key": "",
    "groq_model": "llama-3.3-70b-versatile",
    "ollama_url": "http://localhost:11434",
    "chat_model": "llama3",
    "vision_model": "llava",
    "mic_energy_threshold": "1200",
    "mic_pause_threshold": "0.8",
    "mic_phrase_limit": "7",
    "telegram_bot_token": "",
    "telegram_allowed_chat_id": "",
    "telegram_enabled": "false",
    "workspace_dir": BASE_DIR,
}


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _db_lock:
        conn = _get_conn()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL DEFAULT 'default',
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'web',
                    tool_name TEXT,
                    image_url TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS todos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'normal',
                    due_date TEXT,
                    completed INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fact TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            for k, v in DEFAULT_SETTINGS.items():
                cur.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (k, str(v)),
                )
            # Ensure default session exists if there are messages or no sessions yet
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            existing_sessions = cur.execute("SELECT COUNT(*) AS cnt FROM chat_sessions").fetchone()["cnt"]
            if existing_sessions == 0:
                first_msg = cur.execute(
                    "SELECT content FROM messages WHERE session_id = 'default' AND role = 'user' ORDER BY id ASC LIMIT 1"
                ).fetchone()
                default_title = (first_msg["content"][:38].strip() if first_msg else "Chat Utama")
                cur.execute(
                    "INSERT OR IGNORE INTO chat_sessions (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    ("default", default_title or "Chat Utama", now, now),
                )
            conn.commit()
        finally:
            conn.close()


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------- Settings ----------------

def get_settings() -> Dict[str, str]:
    with _db_lock:
        conn = _get_conn()
        try:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            result = dict(DEFAULT_SETTINGS)
            for r in rows:
                result[r["key"]] = r["value"]
            return result
        finally:
            conn.close()


def get_setting(key: str, default: str = "") -> str:
    settings = get_settings()
    return settings.get(key, default)


def update_settings(updates: Dict[str, Any]) -> Dict[str, str]:
    with _db_lock:
        conn = _get_conn()
        try:
            for k, v in updates.items():
                if v is None:
                    continue
                conn.execute(
                    "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                    (k, str(v)),
                )
            conn.commit()
        finally:
            conn.close()
    return get_settings()


# ---------------- Chat Sessions (Rooms) & Messages ----------------

def list_sessions() -> List[Dict[str, Any]]:
    with _db_lock:
        conn = _get_conn()
        try:
            rows = conn.execute(
                """
                SELECT s.id, s.title, s.created_at, s.updated_at,
                       (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count
                FROM chat_sessions s
                ORDER BY s.updated_at DESC, s.created_at DESC
                """
            ).fetchall()
            if not rows:
                now = now_str()
                conn.execute(
                    "INSERT OR IGNORE INTO chat_sessions (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    ("default", "Chat Baru", now, now),
                )
                conn.commit()
                return [{"id": "default", "title": "Chat Baru", "created_at": now, "updated_at": now, "message_count": 0}]
            return [dict(r) for r in rows]
        finally:
            conn.close()


def create_session(title: str = "Chat Baru") -> Dict[str, Any]:
    now = now_str()
    session_id = f"room_{int(datetime.now().timestamp() * 1000)}"
    clean_title = (title or "Chat Baru").strip()[:45]
    with _db_lock:
        conn = _get_conn()
        try:
            conn.execute(
                "INSERT INTO chat_sessions (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (session_id, clean_title, now, now),
            )
            conn.commit()
            return {
                "id": session_id,
                "title": clean_title,
                "created_at": now,
                "updated_at": now,
                "message_count": 0,
            }
        finally:
            conn.close()


def rename_session(session_id: str, title: str) -> bool:
    clean_title = (title or "").strip()[:45]
    if not clean_title:
        return False
    with _db_lock:
        conn = _get_conn()
        try:
            cur = conn.execute(
                "UPDATE chat_sessions SET title = ?, updated_at = ? WHERE id = ?",
                (clean_title, now_str(), session_id),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def delete_session(session_id: str) -> Dict[str, Any]:
    with _db_lock:
        conn = _get_conn()
        try:
            conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))
            conn.commit()
        finally:
            conn.close()
    remaining = list_sessions()
    return {"ok": True, "sessions": remaining, "active_session_id": remaining[0]["id"]}


def add_message(
    role: str,
    content: str,
    source: str = "web",
    session_id: str = "default",
    tool_name: Optional[str] = None,
    image_url: Optional[str] = None,
) -> Dict[str, Any]:
    created = now_str()
    with _db_lock:
        conn = _get_conn()
        try:
            # Ensure session row exists
            sess = conn.execute("SELECT title FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
            if not sess:
                auto_title = content.strip().replace("\n", " ")[:38] if role == "user" else "Chat Baru"
                conn.execute(
                    "INSERT INTO chat_sessions (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    (session_id, auto_title or "Chat Baru", created, created),
                )
            else:
                # Auto-title if still named "Chat Baru" and this is a user message
                if role == "user" and sess["title"] in ("Chat Baru", "Percakapan Baru"):
                     clean_t = content.strip().replace("\n", " ")
                     if len(clean_t) > 36:
                         clean_t = clean_t[:36] + "..."
                     conn.execute(
                         "UPDATE chat_sessions SET title = ?, updated_at = ? WHERE id = ?",
                         (clean_t or "Chat Baru", created, session_id),
                     )
                else:
                    conn.execute(
                        "UPDATE chat_sessions SET updated_at = ? WHERE id = ?",
                        (created, session_id),
                    )

            cur = conn.execute(
                """
                INSERT INTO messages (session_id, role, content, source, tool_name, image_url, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, role, content, source, tool_name, image_url, created),
            )
            msg_id = cur.lastrowid
            conn.commit()
            return {
                "id": msg_id,
                "session_id": session_id,
                "role": role,
                "content": content,
                "source": source,
                "tool_name": tool_name,
                "image_url": image_url,
                "created_at": created,
            }
        finally:
            conn.close()


def get_messages(session_id: str = "default", limit: int = 50) -> List[Dict[str, Any]]:
    with _db_lock:
        conn = _get_conn()
        try:
            rows = conn.execute(
                """
                SELECT id, session_id, role, content, source, tool_name, image_url, created_at
                FROM messages
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
            return [dict(r) for r in reversed(rows)]
        finally:
            conn.close()


def clear_messages(session_id: str = "default") -> None:
    with _db_lock:
        conn = _get_conn()
        try:
            conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            conn.commit()
        finally:
            conn.close()


# ---------------- To-Do List ----------------

def add_todo(title: str, priority: str = "normal", due_date: Optional[str] = None) -> Dict[str, Any]:
    created = now_str()
    priority = priority.lower() if priority else "normal"
    if priority not in ("low", "normal", "high"):
        priority = "normal"
    with _db_lock:
        conn = _get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO todos (title, priority, due_date, completed, created_at)
                VALUES (?, ?, ?, 0, ?)
                """,
                (title.strip(), priority, due_date, created),
            )
            todo_id = cur.lastrowid
            conn.commit()
            return {
                "id": todo_id,
                "title": title.strip(),
                "priority": priority,
                "due_date": due_date,
                "completed": False,
                "created_at": created,
            }
        finally:
            conn.close()


def list_todos(include_completed: bool = True) -> List[Dict[str, Any]]:
    with _db_lock:
        conn = _get_conn()
        try:
            if include_completed:
                rows = conn.execute(
                    "SELECT * FROM todos ORDER BY completed ASC, id DESC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM todos WHERE completed = 0 ORDER BY id DESC"
                ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["completed"] = bool(d["completed"])
                result.append(d)
            return result
        finally:
            conn.close()


def toggle_todo(todo_id: int, completed: Optional[bool] = None) -> Optional[Dict[str, Any]]:
    with _db_lock:
        conn = _get_conn()
        try:
            row = conn.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
            if not row:
                return None
            new_val = (0 if row["completed"] else 1) if completed is None else (1 if completed else 0)
            conn.execute("UPDATE todos SET completed = ? WHERE id = ?", (new_val, todo_id))
            conn.commit()
            updated = dict(row)
            updated["completed"] = bool(new_val)
            return updated
        finally:
            conn.close()


def complete_todo_by_query(query: str) -> Optional[Dict[str, Any]]:
    todos = list_todos(include_completed=False)
    q = query.lower().strip()
    for t in todos:
        if q in t["title"].lower() or str(t["id"]) == q:
            return toggle_todo(t["id"], completed=True)
    return None


def delete_todo(todo_id: int) -> bool:
    with _db_lock:
        conn = _get_conn()
        try:
            cur = conn.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


# ---------------- Notes ----------------

def save_note(title: str, content: str, tags: str = "", note_id: Optional[int] = None) -> Dict[str, Any]:
    updated = now_str()
    with _db_lock:
        conn = _get_conn()
        try:
            if note_id:
                conn.execute(
                    "UPDATE notes SET title = ?, content = ?, tags = ?, updated_at = ? WHERE id = ?",
                    (title.strip(), content.strip(), tags.strip(), updated, note_id),
                )
                nid = note_id
            else:
                existing = conn.execute(
                    "SELECT id FROM notes WHERE lower(title) = lower(?)",
                    (title.strip(),),
                ).fetchone()
                if existing:
                    nid = existing["id"]
                    conn.execute(
                        "UPDATE notes SET content = ?, tags = ?, updated_at = ? WHERE id = ?",
                        (content.strip(), tags.strip(), updated, nid),
                    )
                else:
                    cur = conn.execute(
                        "INSERT INTO notes (title, content, tags, updated_at) VALUES (?, ?, ?, ?)",
                        (title.strip(), content.strip(), tags.strip(), updated),
                    )
                    nid = cur.lastrowid
            conn.commit()
            return {
                "id": nid,
                "title": title.strip(),
                "content": content.strip(),
                "tags": tags.strip(),
                "updated_at": updated,
            }
        finally:
            conn.close()


def list_notes(search: str = "") -> List[Dict[str, Any]]:
    with _db_lock:
        conn = _get_conn()
        try:
            if search.strip():
                q = f"%{search.strip()}%"
                rows = conn.execute(
                    "SELECT * FROM notes WHERE title LIKE ? OR content LIKE ? OR tags LIKE ? ORDER BY updated_at DESC",
                    (q, q, q),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM notes ORDER BY updated_at DESC").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def delete_note(note_id: int) -> bool:
    with _db_lock:
        conn = _get_conn()
        try:
            cur = conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


# ---------------- Long-Term Facts ----------------

def add_fact(fact: str) -> Dict[str, Any]:
    created = now_str()
    with _db_lock:
        conn = _get_conn()
        try:
            cur = conn.execute(
                "INSERT INTO facts (fact, created_at) VALUES (?, ?)",
                (fact.strip(), created),
            )
            fid = cur.lastrowid
            conn.commit()
            return {"id": fid, "fact": fact.strip(), "created_at": created}
        finally:
            conn.close()


def list_facts() -> List[Dict[str, Any]]:
    with _db_lock:
        conn = _get_conn()
        try:
            rows = conn.execute("SELECT * FROM facts ORDER BY id DESC LIMIT 30").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def delete_fact(fact_id: int) -> bool:
    with _db_lock:
        conn = _get_conn()
        try:
            cur = conn.execute("DELETE FROM facts WHERE id = ?", (fact_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


init_db()
