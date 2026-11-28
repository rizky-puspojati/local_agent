import os
import re
from typing import Any, Dict

from core import memory

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOTES_EXPORT_DIR = os.path.join(BASE_DIR, "data", "notes")
os.makedirs(NOTES_EXPORT_DIR, exist_ok=True)


def add_todo_item(title: str, priority: str = "normal", due_date: str = "") -> Dict[str, Any]:
    item = memory.add_todo(title=title, priority=priority, due_date=due_date or None)
    return {
        "ok": True,
        "todo": item,
        "message": f"✅ Tugas ditambahkan ke To-Do List: **{item['title']}** (Prioritas: `{item['priority']}`)",
    }


def get_todos_markdown(include_completed: bool = True) -> str:
    todos = memory.list_todos(include_completed=include_completed)
    if not todos:
        return "📋 **To-Do List Anda masih kosong.** Anda bisa berkata: *\"Tambah tugas beli kopi jam 4 sore\"*."
    lines = ["### 📋 Daftar Tugas (To-Do List)"]
    for t in todos:
        status = "✅" if t["completed"] else "⬜"
        prio = f" `[{t['priority'].upper()}]`" if t["priority"] != "normal" else ""
        due = f" *(Target: {t['due_date']})*" if t.get("due_date") else ""
        lines.append(f"- {status} **#{t['id']}** {t['title']}{prio}{due}")
    return "\n".join(lines)


def complete_todo_item(query: str) -> Dict[str, Any]:
    updated = memory.complete_todo_by_query(query)
    if not updated:
        return {
            "ok": False,
            "message": f"Tidak menemukan tugas yang cocok dengan `'{query}'` pada daftar tugas aktif.",
        }
    return {
        "ok": True,
        "todo": updated,
        "message": f"🎉 Tugas **#{updated['id']} ({updated['title']})** telah ditandai selesai!",
    }


def create_or_update_note(title: str, content: str, tags: str = "") -> Dict[str, Any]:
    note = memory.save_note(title=title, content=content, tags=tags)
    # Also mirror as a Markdown file in data/notes/
    safe_name = re.sub(r"[^\w\-_ ]", "", title).strip().replace(" ", "_") or f"note_{note['id']}"
    md_path = os.path.join(NOTES_EXPORT_DIR, f"{safe_name}.md")
    try:
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(f"# {note['title']}\n\n")
            if note["tags"]:
                f.write(f"*Tags: {note['tags']}* | ")
            f.write(f"*Diperbarui: {note['updated_at']}*\n\n")
            f.write(note["content"] + "\n")
    except Exception:
        pass
    return {
        "ok": True,
        "note": note,
        "markdown_file": md_path,
        "message": f"📝 Catatan **{note['title']}** berhasil disimpan (juga diekspor ke `data/notes/{safe_name}.md`).",
    }


def get_notes_markdown(search: str = "") -> str:
    notes = memory.list_notes(search=search)
    if not notes:
        if search:
            return f"Tidak ada catatan yang cocok dengan pencarian `'{search}'`."
        return "📝 **Belum ada catatan tersimpan.** Anda bisa berkata: *\"Catat ide proyek: bikin fitur kamera pintar\"*."
    lines = ["### 📝 Daftar Catatan Harian"]
    for n in notes[:10]:
        preview = n["content"].replace("\n", " ")
        if len(preview) > 140:
            preview = preview[:140] + "..."
        lines.append(f"- **#{n['id']} {n['title']}** *({n['updated_at']})*: {preview}")
    return "\n".join(lines)
