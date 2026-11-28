import ctypes
import os
import platform
import re
import shutil
import subprocess
import time
from datetime import datetime
from typing import Any, Dict, List, Set

import win32clipboard
import win32con
import win32gui

from core import memory

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

APP_REGISTRY: Dict[str, str] = {
    "notepad": "notepad",
    "chrome": "chrome",
    "kalkulator": "calc",
    "calculator": "calc",
    "calc": "calc",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "paint": "mspaint",
    "file explorer": "explorer",
    "explorer": "explorer",
    "cmd": "cmd",
    "powershell": "powershell",
    "terminal": "wt",
    "brave": "brave",
    "edge": "msedge",
    "capcut": "CapCut",
    "text editor": "code",
    "vscode": "code",
    "vs code": "code",
    "kamera": "microsoft.windows.camera:",
    "task manager": "taskmgr",
    "pengaturan": "ms-settings:",
    "settings": "ms-settings:",
    "spotify": "spotify:",
    "steam": "steam://open/main",
    "discord": "discord:",
    "whatsapp": "whatsapp:",
    "telegram": "tg:",
}

SKIP_DIRS: Set[str] = {
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "$recycle.bin",
    "system volume information",
    "appdata",
    "node_modules",
    "venv",
    ".venv",
    ".git",
    "__pycache__",
    ".cache",
    ".npm",
    ".gradle",
    ".cargo",
    ".rustup",
    "recovery",
    "perflogs",
    "msocache",
}


def open_application(query: str) -> Dict[str, Any]:
    q = query.lower().strip()
    matched_name = None
    matched_cmd = None

    for name in sorted(APP_REGISTRY.keys(), key=len, reverse=True):
        if name in q:
            matched_name = name
            matched_cmd = APP_REGISTRY[name]
            break

    if not matched_cmd:
        return {
            "ok": False,
            "message": (
                f"Aplikasi untuk '{query}' belum terdaftar. "
                f"Aplikasi yang tersedia: {', '.join(sorted(set(APP_REGISTRY.keys())))}."
            ),
        }

    try:
        subprocess.Popen(f"start {matched_cmd}", shell=True)
        return {
            "ok": True,
            "app": matched_name,
            "command": matched_cmd,
            "message": f"Berhasil membuka aplikasi **{matched_name}**.",
        }
    except Exception as e:
        return {"ok": False, "message": f"Gagal membuka {matched_name}: {e}"}


def open_file_or_folder(filepath: str, reveal_in_explorer: bool = False) -> Dict[str, Any]:
    """Open a file directly with its default Windows app, or highlight it in File Explorer."""
    target = os.path.abspath(filepath.strip().strip('"').strip("'"))
    if not os.path.exists(target):
        return {"ok": False, "error": f"Lokasi tidak ditemukan: `{target}`"}
    try:
        if reveal_in_explorer:
            if os.path.isdir(target):
                subprocess.Popen(["explorer.exe", target])
            else:
                subprocess.Popen(["explorer.exe", f"/select,{target}"])
            return {"ok": True, "path": target, "message": f"Membuka folder di File Explorer: `{target}`"}
        else:
            os.startfile(target)
            return {"ok": True, "path": target, "message": f"Membuka file: `{target}`"}
    except Exception as e:
        return {"ok": False, "error": f"Gagal membuka `{target}`: {e}"}


def _get_logical_drives() -> List[str]:
    drives: List[str] = []
    bitmask = ctypes.windll.kernel32.GetLogicalDrives()
    for i in range(26):
        if bitmask & (1 << i):
            letter = chr(65 + i)
            drive_path = f"{letter}:\\"
            if os.path.exists(drive_path):
                drives.append(drive_path)
    return drives


SEARCH_STOPWORDS: Set[str] = {
    "berikan", "kasih", "tampilkan", "tunjukan", "tunjukkan", "lihat", "liat",
    "cari", "carikan", "temukan", "dimana", "di", "mana", "lokasi", "saya",
    "aku", "kamu", "anda", "tolong", "coba", "maksud", "adalah", "itu", "ini",
    "nya", "dari", "untuk", "tentang", "mata", "kuliah", "matkul", "file",
    "files", "dokumen", "folder", "list", "daftar", "semua", "yang", "ada",
    "pada", "laptop", "komputer", "pc", "drive", "dong", "ya", "atau", "dan",
    "dengan", "nama", "bernama", "format", "tipe", "jenis", "ekstensi",
    "buka", "bukain", "bukakan", "ingin", "mau", "membuka", "tersebut",
    "berkaitan", "terkait", "hubungan", "berhubungan", "soal",
}

EXT_ALIASES: Dict[str, Set[str]] = {
    "pdf": {".pdf"},
    ".pdf": {".pdf"},
    "word": {".doc", ".docx"},
    "doc": {".doc", ".docx"},
    "docx": {".doc", ".docx"},
    ".docx": {".doc", ".docx"},
    "ppt": {".ppt", ".pptx"},
    "pptx": {".ppt", ".pptx"},
    "powerpoint": {".ppt", ".pptx"},
    "excel": {".xls", ".xlsx", ".csv"},
    "xls": {".xls", ".xlsx"},
    "xlsx": {".xls", ".xlsx"},
    "txt": {".txt", ".md"},
    "python": {".py"},
    "py": {".py"},
    "gambar": {".jpg", ".jpeg", ".png", ".webp"},
    "foto": {".jpg", ".jpeg", ".png", ".webp"},
}

TOPIC_SYNONYMS: Dict[str, List[str]] = {
    "kcb": ["kcb", "kecerdasan buatan", "artificial intelligence", "ai"],
    "jarkom": ["jarkom", "jaringan komputer", "computer network"],
    "basdat": ["basdat", "basis data", "database"],
    "pemweb": ["pemweb", "pemrograman web", "web"],
    "algoritma": ["algoritma", "alpro", "struktur data", "strukdat"],
    "rpl": ["rpl", "rekayasa perangkat lunak", "software engineering"],
    "sisop": ["sisop", "sistem operasi", "operating system"],
}


def _get_priority_search_roots() -> List[str]:
    user_home = os.path.expanduser("~")
    onedrive = os.path.join(user_home, "OneDrive")
    priority_candidates = [
        os.path.join(user_home, "Documents"),
        os.path.join(user_home, "Downloads"),
        os.path.join(user_home, "Desktop"),
        os.path.join(onedrive, "Documents"),
        os.path.join(onedrive, "Dokumen"),
        os.path.join(onedrive, "Desktop"),
        onedrive,
        os.path.join(user_home, "Pictures"),
        os.path.join(user_home, "Videos"),
        BASE_DIR,
        user_home,
    ]
    # Also add other drives (D:\, E:\) before C:\ root
    other_drives = [d for d in _get_logical_drives() if not d.upper().startswith("C:")]
    c_drives = [d for d in _get_logical_drives() if d.upper().startswith("C:")]

    roots: List[str] = []
    seen: Set[str] = set()
    for p in priority_candidates + other_drives + c_drives:
        if p and os.path.exists(p) and os.path.isdir(p):
            norm = os.path.normcase(os.path.abspath(p))
            if norm not in seen:
                seen.add(norm)
                roots.append(os.path.abspath(p))
    return roots


def parse_file_search_query(raw_query: str) -> Dict[str, Any]:
    """
    Extract meaningful search keywords and file extension filters from natural Indonesian sentences
    like 'berikan saya list file KCB atau kecerdasan buatan di laptop saya'
    or 'maksud saya adalah list file pdf nya dari mata kuliah jarkom'.
    """
    q_low = raw_query.lower().strip()
    raw_tokens = [t.strip(".,?!:;\"'()[]{}") for t in re.split(r"[\s/,]+", q_low) if t.strip(".,?!:;\"'()[]{}")]

    ext_filters: Set[str] = set()
    keywords: List[str] = []

    for tok in raw_tokens:
        if tok in EXT_ALIASES:
            ext_filters.update(EXT_ALIASES[tok])
            continue
        if tok in SEARCH_STOPWORDS:
            continue
        if len(tok) >= 2:
            keywords.append(tok)

    # Expand topic synonyms (e.g. 'jarkom' -> also matches 'jaringan', 'komputer')
    expanded_phrases: List[str] = list(keywords)
    for kw in list(keywords):
        if kw in TOPIC_SYNONYMS:
            for syn in TOPIC_SYNONYMS[kw]:
                if syn not in expanded_phrases:
                    expanded_phrases.append(syn)
    # Also check multi-word synonym triggers in the original query
    if "kecerdasan buatan" in q_low and "kcb" not in expanded_phrases:
        expanded_phrases.append("kcb")
    if "jaringan komputer" in q_low and "jarkom" not in expanded_phrases:
        expanded_phrases.append("jarkom")

    return {
        "keywords": keywords,
        "expanded_phrases": expanded_phrases,
        "ext_filters": ext_filters,
        "clean_display": " ".join(keywords) if keywords else (" ".join(ext_filters) or raw_query.strip()),
    }


def search_files_everywhere(
    query: str,
    max_results: int = 20,
    timeout_sec: float = 6.5,
) -> Dict[str, Any]:
    """
    Fast multi-root file & folder search across User folders (Documents, Downloads, Desktop, OneDrive)
    and all mounted drives (D:\\, C:\\, ...) supporting natural language Indonesian queries,
    course/folder matching, and file extension filters (.pdf, .docx, etc.).
    """
    parsed = parse_file_search_query(query)
    keywords: List[str] = parsed["keywords"]
    expanded_phrases: List[str] = parsed["expanded_phrases"]
    ext_filters: Set[str] = parsed["ext_filters"]
    display_q: str = parsed["clean_display"]

    if not keywords and not ext_filters:
        return {"ok": False, "query": query, "results": [], "error": "Kata kunci pencarian file kosong."}

    start_time = time.time()
    visited_dirs: Set[str] = set()
    matches: List[Dict[str, Any]] = []
    dirs_scanned = 0
    joined_kw = " ".join(keywords)

    def _score_entry(name_low: str, parent_low: str, is_dir: bool) -> int:
        _, ext = os.path.splitext(name_low)
        if ext_filters:
            if is_dir:
                return 0
            if ext not in ext_filters:
                return 0

        # If user only asked for an extension (e.g. "cari semua file pdf") without keywords
        if not keywords and ext_filters and ext in ext_filters:
            return 60

        score = 0
        name_no_ext = os.path.splitext(name_low)[0]
        normalized_name = re.sub(r"[_\-\.]+", " ", name_no_ext)
        normalized_parent = re.sub(r"[_\-\.\\/]+", " ", parent_low)

        # Direct filename match
        if joined_kw and (name_low == joined_kw or name_no_ext == joined_kw):
            score = max(score, 100)
        elif joined_kw and joined_kw in normalized_name:
            score = max(score, 90)

        # Synonym phrase match in filename or parent folder name
        for phrase in expanded_phrases:
            if phrase in normalized_name:
                score = max(score, 85)
            elif phrase in normalized_parent:
                # File inside a folder named e.g. "Jarkom" or "Kecerdasan Buatan"!
                score = max(score, 72)

        # Individual keyword hits in filename + parent folder
        name_hits = sum(1 for kw in keywords if kw in normalized_name)
        parent_hits = sum(1 for kw in keywords if kw in normalized_parent)

        if name_hits == len(keywords) and len(keywords) > 0:
            score = max(score, 88)
        elif name_hits > 0:
            score = max(score, 55 + name_hits * 12)
        elif parent_hits == len(keywords) and len(keywords) > 0:
            score = max(score, 70)
        elif parent_hits > 0 and len(keywords) > 1:
            score = max(score, 45 + parent_hits * 10)

        if score > 0 and ext_filters and ext in ext_filters:
            score += 10
        return score

    def _scan_tree(root_dir: str, max_depth: int) -> None:
        nonlocal dirs_scanned
        queue: List[tuple[str, int]] = [(root_dir, 0)]
        while queue:
            if (time.time() - start_time) > timeout_sec or len(matches) >= max_results * 5:
                return
            curr_dir, depth = queue.pop(0)
            norm_curr = os.path.normcase(curr_dir)
            if norm_curr in visited_dirs:
                continue
            visited_dirs.add(norm_curr)
            dirs_scanned += 1
            parent_low = curr_dir.lower()

            try:
                with os.scandir(curr_dir) as it:
                    for entry in it:
                        name = entry.name
                        name_low = name.lower()
                        if name.startswith(".") and name_low not in (".env", ".gitignore"):
                            continue
                        try:
                            is_dir = entry.is_dir(follow_symlinks=False)
                        except Exception:
                            is_dir = False

                        if is_dir and name_low in SKIP_DIRS:
                            continue

                        score = _score_entry(name_low, parent_low, is_dir)
                        if score > 0:
                            try:
                                st = entry.stat(follow_symlinks=False)
                                size_kb = round(st.st_size / 1024, 1) if not is_dir else 0
                                mtime = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
                            except Exception:
                                size_kb = 0
                                mtime = "-"
                            matches.append(
                                {
                                    "name": name,
                                    "path": entry.path,
                                    "folder": curr_dir,
                                    "is_dir": is_dir,
                                    "size_kb": size_kb,
                                    "modified": mtime,
                                    "score": score,
                                }
                            )

                        if is_dir and depth < max_depth:
                            queue.append((entry.path, depth + 1))
            except (PermissionError, OSError):
                continue

    roots = _get_priority_search_roots()
    for idx, r in enumerate(roots):
        if (time.time() - start_time) > timeout_sec:
            break
        is_drive_root = len(r) <= 3 and r.endswith("\\")
        depth_limit = 4 if is_drive_root else 6
        _scan_tree(r, max_depth=depth_limit)
        if idx >= 8 and len([m for m in matches if m["score"] >= 80]) >= 10:
            break

    unique: Dict[str, Dict[str, Any]] = {}
    for m in matches:
        key = os.path.normcase(m["path"])
        if key not in unique or m["score"] > unique[key]["score"]:
            unique[key] = m

    sorted_results = sorted(
        unique.values(),
        key=lambda x: (x["score"], not x["is_dir"], x["modified"]),
        reverse=True,
    )[:max_results]

    elapsed = round(time.time() - start_time, 2)
    return {
        "ok": True,
        "query": display_q,
        "results": sorted_results,
        "dirs_scanned": dirs_scanned,
        "elapsed_sec": elapsed,
    }


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def get_system_status() -> Dict[str, Any]:
    """Gather Windows RAM, Disk, Battery, OS, and Active Window status."""
    mem = _MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))

    ram_total_gb = round(mem.ullTotalPhys / (1024**3), 2)
    ram_avail_gb = round(mem.ullAvailPhys / (1024**3), 2)
    ram_used_gb = round(ram_total_gb - ram_avail_gb, 2)
    ram_percent = int(mem.dwMemoryLoad)

    pwr = _SYSTEM_POWER_STATUS()
    ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(pwr))
    battery_percent = int(pwr.BatteryLifePercent) if pwr.BatteryLifePercent <= 100 else None
    charging = bool(pwr.ACLineStatus == 1)

    disk_total, disk_used, disk_free = shutil.disk_usage(BASE_DIR)
    disk_total_gb = round(disk_total / (1024**3), 1)
    disk_used_gb = round(disk_used / (1024**3), 1)
    disk_free_gb = round(disk_free / (1024**3), 1)
    disk_percent = round((disk_used / disk_total) * 100, 1)

    active_window = ""
    try:
        hwnd = win32gui.GetForegroundWindow()
        active_window = win32gui.GetWindowText(hwnd)
    except Exception:
        pass

    return {
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "processor": platform.processor() or "x64 Processor",
        "cpu_cores": os.cpu_count() or 1,
        "ram_used_gb": ram_used_gb,
        "ram_total_gb": ram_total_gb,
        "ram_percent": ram_percent,
        "disk_used_gb": disk_used_gb,
        "disk_total_gb": disk_total_gb,
        "disk_free_gb": disk_free_gb,
        "disk_percent": disk_percent,
        "battery_percent": battery_percent,
        "battery_charging": charging,
        "active_window": active_window,
    }


def format_system_status_markdown() -> str:
    s = get_system_status()
    batt_str = (
        f"{s['battery_percent']}% ({'Charging ⚡' if s['battery_charging'] else 'Baterai 🔋'})"
        if s["battery_percent"] is not None
        else "Desktop / Tanpa Baterai"
    )
    return (
        f"### 💻 Status Sistem PC (WALLE Monitor)\n"
        f"- **OS:** {s['os']} ({s['cpu_cores']} Logical Cores)\n"
        f"- **RAM:** {s['ram_used_gb']} GB / {s['ram_total_gb']} GB ({s['ram_percent']}% terpakai)\n"
        f"- **Penyimpanan Disk:** {s['disk_used_gb']} GB / {s['disk_total_gb']} GB "
        f"(Sisa **{s['disk_free_gb']} GB**)\n"
        f"- **Baterai:** {batt_str}\n"
        f"- **Jendela Aktif:** `{s['active_window'] or '-'}`"
    )


def get_clipboard_text() -> str:
    try:
        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                data = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                return str(data or "")
            return ""
        finally:
            win32clipboard.CloseClipboard()
    except Exception as e:
        return f"[Gagal membaca clipboard: {e}]"


def set_clipboard_text(text: str) -> bool:
    try:
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, str(text))
            return True
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        return False


def _resolve_safe_path(path_str: str) -> str:
    workspace = memory.get_setting("workspace_dir", BASE_DIR)
    cleaned = path_str.strip().strip('"').strip("'")
    if os.path.isabs(cleaned):
        return os.path.abspath(cleaned)
    candidate = os.path.abspath(os.path.join(workspace, cleaned))
    if os.path.exists(candidate):
        return candidate
    # If relative filename doesn't exist in workspace, try quick global search
    found = search_files_everywhere(cleaned, max_results=1, timeout_sec=2.5)
    if found.get("results"):
        return found["results"][0]["path"]
    return candidate


def list_local_files(subdir: str = "") -> List[Dict[str, Any]]:
    target = _resolve_safe_path(subdir) if subdir else memory.get_setting("workspace_dir", BASE_DIR)
    if not os.path.exists(target) or not os.path.isdir(target):
        return []
    items = []
    for entry in sorted(os.listdir(target)):
        if entry in (".git", "venv", "__pycache__"):
            continue
        full = os.path.join(target, entry)
        is_dir = os.path.isdir(full)
        size_kb = round(os.path.getsize(full) / 1024, 1) if not is_dir else 0
        items.append({"name": entry, "is_dir": is_dir, "size_kb": size_kb, "path": full})
    return items[:60]


def read_local_file(filepath: str, max_chars: int = 8000) -> Dict[str, Any]:
    target = _resolve_safe_path(filepath)
    if not os.path.exists(target):
        return {"ok": False, "error": f"File tidak ditemukan: `{filepath}`"}
    if os.path.isdir(target):
        files = list_local_files(target)
        names = ", ".join(f["name"] + ("/" if f["is_dir"] else "") for f in files)
        return {"ok": True, "path": target, "content": f"Ini adalah direktori `{target}`. Isi folder: {names}"}

    try:
        with open(target, "r", encoding="utf-8", errors="replace") as f:
            content = f.read(max_chars + 100)
        truncated = len(content) > max_chars
        if truncated:
            content = content[:max_chars] + "\n...[dipotong karena file panjang]..."
        return {"ok": True, "path": target, "content": content, "truncated": truncated}
    except Exception as e:
        return {"ok": False, "error": f"Gagal membaca file `{target}`: {e}"}


def write_local_file(filepath: str, content: str, append: bool = False) -> Dict[str, Any]:
    target = _resolve_safe_path(filepath)
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        mode = "a" if append else "w"
        with open(target, mode, encoding="utf-8") as f:
            f.write(content)
        return {"ok": True, "path": target, "message": f"Berhasil menyimpan file ke `{target}`."}
    except Exception as e:
        return {"ok": False, "error": f"Gagal menulis file `{target}`: {e}"}
