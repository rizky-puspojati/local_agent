import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import requests

from core import audio_vision, memory
from tools import notes_tools, system_tools, web_tools


def check_ollama_status() -> Dict[str, Any]:
    """Check if Ollama server is reachable, list installed models, and check loaded model in RAM."""
    ollama_url = memory.get_setting("ollama_url", "http://localhost:11434").rstrip("/")
    try:
        resp = requests.get(f"{ollama_url}/api/tags", timeout=3)
        resp.raise_for_status()
        data = resp.json()
        models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        running_models: List[str] = []
        try:
            ps_resp = requests.get(f"{ollama_url}/api/ps", timeout=2)
            if ps_resp.status_code == 200:
                running_models = [m.get("name", "") for m in ps_resp.json().get("models", []) if m.get("name")]
        except Exception:
            pass
        return {"online": True, "url": ollama_url, "models": models, "running_models": running_models}
    except Exception as e:
        return {"online": False, "url": ollama_url, "models": [], "running_models": [], "error": str(e)}


def _build_system_prompt(include_productivity_context: bool = False) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    base = (
        f"Nama kamu adalah WALLE, asisten AI pribadi lokal di PC Windows milik user (Waktu: {now}).\n"
        f"ATURAN UTAMA (SANGAT PENTING):\n"
        f"1. Kamu WAJIB selalu menjawab 100% dalam Bahasa Indonesia yang alami, luwes, sopan, dan mudah dipahami.\n"
        f"2. DILARANG menjawab dalam Bahasa Inggris (jangan pernah memakai kalimat pembuka seperti 'Here is', 'You can', 'Sure').\n"
        f"3. DILARANG KERAS mengarang/berhalusinasi daftar nama file fiktif (seperti 'JARKOM 101.pdf') atau berpura-pura sudah membuka file!\n"
        f"4. Jika user meminta daftar file, mencari file/PDF/dokumen/materi kuliah di laptop, kamu WAJIB menyertakan tag: [[SEARCH_FILE:kata kunci pencarian]].\n"
        f"5. Jika user meminta membuka file/dokumen tertentu di laptop, kamu WAJIB menyertakan tag: [[OPEN_FILE:nama file]]."
    )
    if not include_productivity_context:
        return base

    todos = memory.list_todos(include_completed=False)[:5]
    notes = memory.list_notes()[:3]
    facts = memory.list_facts()[:5]

    parts = [base]
    if todos:
        parts.append("Tugas aktif user: " + "; ".join(f"#{t['id']} {t['title']}" for t in todos))
    if notes:
        parts.append("Catatan user: " + "; ".join(f"{n['title']}: {n['content'][:60]}" for n in notes))
    if facts:
        parts.append("Fakta user: " + "; ".join(f["fact"] for f in facts))
    return "\n".join(parts)


def _looks_like_english(text: str) -> bool:
    """Detect when Llama3 accidentally replies in English instead of Indonesian."""
    sample = text.strip().lower()[:220]
    eng_starts = (
        "here is",
        "here's",
        "you can",
        "to add",
        "to create",
        "sure,",
        "sure!",
        "in html",
        "in python",
        "the ",
        "i can help",
        "certainly",
    )
    if any(sample.startswith(p) for p in eng_starts):
        return True
    eng_words = len(re.findall(r"\b(the|you|can|with|this|that|from|have|your|here|are|for|and|using)\b", sample))
    id_words = len(re.findall(r"\b(yang|dan|di|untuk|dengan|bisa|anda|kamu|ini|itu|adalah|pada|cara)\b", sample))
    return eng_words >= 4 and eng_words > id_words * 2


def _call_gemini_api(
    sys_prompt: str,
    history_messages: List[Dict[str, str]],
    final_prompt: str,
) -> Tuple[Optional[str], Optional[str]]:
    """Call Google Gemini generateContent REST API. Returns (answer, error)."""
    api_key = memory.get_setting("gemini_api_key", "").strip()
    if not api_key:
        return None, "Gemini API Key belum diisi di Pengaturan."
    model = memory.get_setting("gemini_model", "gemini-2.5-flash").strip() or "gemini-2.5-flash"

    contents: List[Dict[str, Any]] = []
    for msg in history_messages:
        g_role = "user" if msg["role"] == "user" else "model"
        contents.append({"role": g_role, "parts": [{"text": msg["content"]}]})
    contents.append({"role": "user", "parts": [{"text": final_prompt}]})

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "system_instruction": {"parts": [{"text": sys_prompt}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 1024},
    }
    try:
        resp = requests.post(url, json=payload, timeout=30)
        if resp.status_code != 200:
            err_detail = resp.json().get("error", {}).get("message", resp.text[:200])
            return None, f"Gemini API ({resp.status_code}): {err_detail}"
        data = resp.json()
        candidates = data.get("candidates", [])
        if candidates:
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts).strip()
            if text:
                return text, None
        return None, "Gemini tidak mengembalikan teks jawaban."
    except Exception as e:
        return None, f"Gagal menghubungi Gemini API: {e}"


def _call_groq_api(
    sys_prompt: str,
    history_messages: List[Dict[str, str]],
    final_prompt: str,
) -> Tuple[Optional[str], Optional[str]]:
    """Call Groq OpenAI-compatible chat completions API. Returns (answer, error)."""
    api_key = memory.get_setting("groq_api_key", "").strip()
    if not api_key:
        return None, "Groq API Key belum diisi di Pengaturan."
    model = memory.get_setting("groq_model", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile"

    messages: List[Dict[str, str]] = [{"role": "system", "content": sys_prompt}]
    messages.extend(history_messages)
    messages.append({"role": "user", "content": final_prompt})

    try:
        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": model, "messages": messages, "temperature": 0.4, "max_tokens": 1024},
            timeout=25,
        )
        if resp.status_code != 200:
            err_detail = resp.json().get("error", {}).get("message", resp.text[:200])
            return None, f"Groq API ({resp.status_code}): {err_detail}"
        data = resp.json()
        choices = data.get("choices", [])
        if choices:
            text = (choices[0].get("message", {}).get("content") or "").strip()
            if text:
                return text, None
        return None, "Groq tidak mengembalikan teks jawaban."
    except Exception as e:
        return None, f"Gagal menghubungi Groq API: {e}"


def call_ollama_chat(
    user_prompt: str,
    session_id: str = "default",
    extra_context: Optional[str] = None,
    use_history: bool = True,
) -> str:
    """
    Hybrid AI Brain Dispatcher:
    Supports 'hybrid' (Cloud Gemini/Groq -> Local Ollama fallback), 'gemini', 'groq', and 'ollama'.
    """
    provider = memory.get_setting("ai_provider", "hybrid").lower().strip()
    gemini_key = memory.get_setting("gemini_api_key", "").strip()
    groq_key = memory.get_setting("groq_api_key", "").strip()
    ollama_url = memory.get_setting("ollama_url", "http://localhost:11434").rstrip("/")
    chat_model = memory.get_setting("chat_model", "llama3")

    low_prompt = user_prompt.lower()
    needs_ctx = any(w in low_prompt for w in ("tugas", "todo", "catatan", "jadwal", "saya", "ingat", "memori", "siapa kamu", "fitur"))
    sys_prompt = _build_system_prompt(include_productivity_context=needs_ctx)

    history_messages: List[Dict[str, str]] = []
    if use_history and not extra_context:
        recent = memory.get_messages(session_id=session_id, limit=6)
        if recent and recent[-1]["role"] == "user" and recent[-1]["content"] == user_prompt:
            recent = recent[:-1]
        for msg in recent[-4:]:
            content = (msg.get("content") or "").strip()
            if not content or content.startswith("⚠️") or content.startswith("⏳"):
                continue
            if "tidak memiliki akses langsung" in content or "Maaf, saya tidak bisa membantu dalam menyediakan" in content:
                continue
            role = "user" if msg["role"] == "user" else "assistant"
            history_messages.append({"role": role, "content": content[:320]})

    if extra_context:
        trimmed_ctx = extra_context[:3500]
        cloud_prompt = (
            f"{user_prompt}\n\n"
            f"Berikut data referensinya:\n{trimmed_ctx}\n\n"
            f"Jelaskan dalam Bahasa Indonesia yang luwes dan alami:"
        )
    else:
        cloud_prompt = user_prompt

    # 1. Try Google Gemini API if selected or in Hybrid mode with key available
    if provider == "gemini" or (provider == "hybrid" and gemini_key):
        ans, err = _call_gemini_api(sys_prompt, history_messages, cloud_prompt)
        if ans:
            return ans
        if provider == "gemini":
            return f"⚠️ **Gagal menghubungi Google Gemini API:** {err}\n*(Periksa Gemini API Key di menu ⚙️ Pengaturan atau pilih mode **Hybrid** agar otomatis memakai Ollama lokal saat gagal).*"

    # 2. Try Groq API if selected or in Hybrid mode with key available
    if provider == "groq" or (provider == "hybrid" and groq_key):
        ans, err = _call_groq_api(sys_prompt, history_messages, cloud_prompt)
        if ans:
            return ans
        if provider == "groq":
            return f"⚠️ **Gagal menghubungi Groq API:** {err}\n*(Periksa Groq API Key di menu ⚙️ Pengaturan atau pilih mode **Hybrid**).*"

    # 3. Local Ollama Engine (Default for 'ollama' mode or fallback for 'hybrid')
    ollama_options = {
        "num_ctx": 2048,
        "num_predict": 380,
        "temperature": 0.35,
    }
    local_prompt = (
        cloud_prompt
        if extra_context
        else f"{user_prompt}\n\n(Jawab dalam Bahasa Indonesia yang alami dan luwes, jangan gunakan Bahasa Inggris)"
    )

    chat_messages: List[Dict[str, str]] = [{"role": "system", "content": sys_prompt}]
    chat_messages.extend(history_messages)
    chat_messages.append({"role": "user", "content": local_prompt})

    try:
        resp = requests.post(
            f"{ollama_url}/api/chat",
            json={
                "model": chat_model,
                "messages": chat_messages,
                "stream": False,
                "options": ollama_options,
            },
            timeout=(10, 240),
        )
        resp.raise_for_status()
        answer = (resp.json().get("message", {}).get("content") or "").strip()

        if answer and _looks_like_english(answer):
            rewrite_resp = requests.post(
                f"{ollama_url}/api/chat",
                json={
                    "model": chat_model,
                    "messages": [
                        {
                            "role": "system",
                            "content": "Kamu adalah penerjemah profesional. Ubah teks berikut menjadi Bahasa Indonesia yang luwes, alami, dan santai tanpa mengubah blok kode.",
                        },
                        {
                            "role": "user",
                            "content": f"Ubah jawaban berikut ke Bahasa Indonesia yang alami:\n\n{answer}",
                        },
                    ],
                    "stream": False,
                    "options": ollama_options,
                },
                timeout=(10, 180),
            )
            if rewrite_resp.status_code == 200:
                rewritten = (rewrite_resp.json().get("message", {}).get("content") or "").strip()
                if rewritten:
                    answer = rewritten

        return answer or "Maaf, model tidak mengembalikan jawaban."
    except requests.exceptions.ReadTimeout:
        return (
            f"⏳ **Ollama membutuhkan waktu terlalu lama (>240 detik)** untuk memuat model `{chat_model}`.\n"
            f"Hal ini biasanya terjadi saat RAM penuh (model `{chat_model}` butuh ~4.7 GB RAM). "
            f"Coba tutup aplikasi berat atau gunakan model yang lebih ringan."
        )
    except Exception as e:
        return (
            f"⚠️ **Tidak dapat terhubung ke Ollama** di `{ollama_url}` (model: `{chat_model}`).\n"
            f"Pastikan aplikasi Ollama sudah berjalan. *(Catatan: Fitur Pencarian File, To-Do, Catatan, Kontrol Aplikasi, Status PC, Screenshot, dan Clipboard tetap bisa digunakan tanpa Ollama!)*\n"
            f"Detail: `{e}`"
        )


# Store last found file results per session so the user can say "buka nomor 1", "ya buka", or "buka file itu"
_LAST_FILE_RESULTS: Dict[str, List[Dict[str, Any]]] = {}


def _format_file_search_results(search_res: Dict[str, Any], session_id: str = "default") -> str:
    q = search_res.get("query", "")
    results = search_res.get("results", [])
    elapsed = search_res.get("elapsed_sec", 0)
    dirs_scanned = search_res.get("dirs_scanned", 0)

    _LAST_FILE_RESULTS[session_id] = results

    if not results:
        return (
            f"🔍 Tidak ditemukan file atau folder yang cocok dengan **`\"{q}\"`** di laptop Anda "
            f"*(memindai {dirs_scanned} folder dalam {elapsed} detik)*.\n"
            f"Tips: Coba ketik sebagian nama filenya saja atau ekstensinya (misal: `cari file pdf` atau `cari file laporan`)."
        )

    lines = [
        f"### 🔍 Ditemukan {len(results)} File/Folder untuk `\"{q}\"` *({elapsed} dtk)*\n"
        f"Klik tombol **📂 Buka File** di bawah ini, atau ketik **`\"buka nomor 1\"`** untuk membukanya langsung:"
    ]
    for idx, item in enumerate(results, start=1):
        icon = "📁" if item["is_dir"] else "📄"
        sz = f" • `{item['size_kb']} KB`" if not item["is_dir"] else " • `Folder`"
        lines.append(
            f"- **#{idx}** {icon} **{item['name']}**{sz} *({item['modified']})*\n"
            f"  `{item['path']}` [[FILE_ACTION:{item['path']}]]"
        )
    return "\n".join(lines)


def _route_and_execute(text: str, session_id: str) -> Tuple[str, Optional[str], Optional[str], Optional[str]]:
    """
    WALLE Hybrid Smart Router:
    Returns (reply_text, tool_name, image_url, image_filepath)
    """
    raw = text.strip()
    low = raw.lower()

    # 1. Power / Shutdown protection
    if low in ("matikan komputer sekarang", "shutdown komputer sekarang"):
        return (
            "⚠️ Demi keamanan, perintah mematikan komputer otomatis dinonaktifkan di mode produktivitas WALLE. "
            "Gunakan menu Start Windows jika benar-benar ingin mematikan PC.",
            "system_guard",
            None,
            None,
        )

    # 2. Screen Vision / Screenshot ("screenshot", "lihat layar", "liat layar", "analisis layar", "tangkap layar")
    if any(
        kw in low
        for kw in (
            "screenshot",
            "lihat layar",
            "liat layar",
            "analisis layar",
            "apa di layar",
            "tangkap layar",
            "baca layar",
            "cek layar",
        )
    ):
        filepath, web_url, b64, err = audio_vision.capture_screenshot()
        if err or not b64:
            return f"❌ {err}", "screen_vision", None, None
        vision_reply = audio_vision.analyze_image_with_llava(b64, raw)
        reply = f"🖥️ **Hasil Screenshot & Analisis Layar (WALLE Vision):**\n\n{vision_reply}"
        return reply, "screen_vision", web_url, filepath

    # 3. Webcam Vision (including slang "liat kamera", "tes kamera", "cek kamera", "apa di depanmu", "fotoin")
    if (
        low in ("lihat", "liat", "foto", "kamera", "webcam", "cam")
        or any(
            kw in low
            for kw in (
                "lihat kamera",
                "liat kamera",
                "cek kamera",
                "tes kamera",
                "akses kamera",
                "nyalakan kamera",
                "lihat webcam",
                "liat webcam",
                "apa di depanmu",
                "apa di depanku",
                "apa yang ada di depan",
                "ambil foto",
                "foto dari kamera",
                "fotoin",
                "jepret",
                "lihat wajahku",
                "liat wajahku",
                "lihat mukaku",
                "liat mukaku",
            )
        )
    ):
        filepath, web_url, b64, err = audio_vision.capture_webcam()
        if err or not b64:
            return f"❌ {err}", "webcam_vision", None, None
        vision_reply = audio_vision.analyze_image_with_llava(b64, raw)
        reply = f"📷 **Hasil Kamera & Analisis Vision (WALLE):**\n\n{vision_reply}"
        return reply, "webcam_vision", web_url, filepath

    # 4. Follow-up Open from Previous File Search Results ("ya saya ingin membuka", "buka nomor 1", "buka file tersebut", "buka semuanya")
    last_files = _LAST_FILE_RESULTS.get(session_id, [])
    if last_files:
        # Check "buka nomor X" / "buka yang ke X" / "nomor X"
        num_match = re.search(r"\b(?:buka|pilih|nomor|no|urutan|#)\s*#?(\d+)\b", low)
        if num_match and any(w in low for w in ("buka", "pilih", "nomor", "no", "ya", "mau")):
            idx = int(num_match.group(1)) - 1
            if 0 <= idx < len(last_files):
                target_item = last_files[idx]
                open_res = system_tools.open_file_or_folder(target_item["path"], reveal_in_explorer=target_item["is_dir"])
                return (
                    f"✅ Membuka **#{idx+1} {target_item['name']}** di aplikasi bawaan Windows:\n"
                    f"`{target_item['path']}` [[FILE_ACTION:{target_item['path']}]]",
                    "file_open",
                    None,
                    None,
                )
        # Check "ya saya ingin membuka" / "buka file tersebut" / "saya ingin kamu membuka file file tersebut"
        if any(
            phrase in low
            for phrase in (
                "ya saya ingin membuka",
                "saya ingin membuka",
                "ingin kamu membuka",
                "buka file tersebut",
                "buka file file tersebut",
                "buka file itu",
                "membuka file tersebut",
                "membuka file file tersebut",
                "tolong buka filenya",
                "buka filenya",
                "buka yang pertama",
                "buka semuanya",
            )
        ):
            is_all = any(p in low for p in ("file file tersebut", "semuanya", "semua file"))
            to_open = last_files[:3] if is_all else [last_files[0]]
            opened_lines = []
            for idx, item in enumerate(to_open, start=1):
                system_tools.open_file_or_folder(item["path"], reveal_in_explorer=item["is_dir"])
                opened_lines.append(f"- **#{idx} {item['name']}** — `{item['path']}` [[FILE_ACTION:{item['path']}]]")
            return (
                f"✅ **Telah dibuka langsung di laptop Anda:**\n" + "\n".join(opened_lines),
                "file_open",
                None,
                None,
            )

    # 5. Global File Search Everywhere on PC
    is_workspace_only_list = low in ("daftar file", "lihat file", "liat file", "isi folder", "list file", "daftar file proyek")
    is_read_or_write_file = bool(
        re.match(r"^(?:tolong\s+)?(?:tulis|buat|baca|rangkum|jelaskan|analisis)\s+file\b", low)
    )
    is_explicit_open_cmd = bool(
        re.match(r"^(?:tolong\s+)?(?:buka|bukain|bukakan)\s+", low)
        or re.match(r"^(.+?)\s+(?:tolong\s+)?(?:dibuka|buka)$", low)
    )
    has_file_keyword = any(
        w in low
        for w in ("file", "folder", "dokumen", "pdf", "docx", "pptx", "xlsx", "word", "ppt", "excel", "materi", "modul", "laporan", "skripsi", "makalah")
    )
    has_search_intent = any(
        w in low
        for w in (
            "cari",
            "carikan",
            "dimana",
            "di mana",
            "temukan",
            "search",
            "list",
            "daftar",
            "berikan",
            "kasih",
            "tampilkan",
            "tunjukkan",
            "lihat",
            "liat",
            "ada",
            "maksud saya",
            "maksudku",
            "mana",
            "lokasi",
            "mata kuliah",
            "matkul",
            "di laptop",
            "di pc",
            "di komputer",
        )
    )
    if (
        not is_workspace_only_list
        and not is_read_or_write_file
        and not is_explicit_open_cmd
        and has_file_keyword
        and has_search_intent
    ):
        res = system_tools.search_files_everywhere(raw, max_results=20, timeout_sec=6.5)
        return _format_file_search_results(res, session_id=session_id), "file_search", None, None

    # 6. Open specific file directly ("buka file laporan.pdf", "buka folder ...", or "<nama file> buka")
    open_file_match = re.match(
        r"^(?:tolong\s+)?(?:buka|bukain|bukakan)\s+(?:(file|folder|dokumen|pdf|ppt|word)\s+)?(.+)$",
        raw,
        flags=re.IGNORECASE,
    )
    reverse_open_match = re.match(r"^(.+?)\s+(?:tolong\s+)?(?:dibuka|buka)$", raw, flags=re.IGNORECASE)
    if open_file_match or reverse_open_match:
        if open_file_match:
            kind_word = (open_file_match.group(1) or "").lower()
            target_q = open_file_match.group(2).strip().strip("\"'")
        else:
            kind_word = "file"
            target_q = reverse_open_match.group(1).strip().strip("\"'")

        # Check if target_q is a registered desktop application first (e.g. "buka kalkulator", "buka notepad")
        is_registered_app = any(app_k in target_q.lower() for app_k in system_tools.APP_REGISTRY.keys())
        if not kind_word and is_registered_app:
            res = system_tools.open_application(target_q)
            return res["message"], "open_application", None, None

        # Check if it matches one of the recently listed files in this session
        for item in last_files:
            if target_q.lower() in item["name"].lower() or item["name"].lower() in target_q.lower():
                system_tools.open_file_or_folder(item["path"], reveal_in_explorer=item["is_dir"])
                return (
                    f"✅ Membuka **{item['name']}** di aplikasi bawaan Windows:\n"
                    f"`{item['path']}` [[FILE_ACTION:{item['path']}]]",
                    "file_open",
                    None,
                    None,
                )

        # Otherwise search the PC and open if found (or if explicitly asked for file/folder/pdf or not a known app)
        if kind_word or not is_registered_app:
            if os.path.exists(target_q):
                res = system_tools.open_file_or_folder(target_q, reveal_in_explorer=(kind_word == "folder"))
                return (f"✅ {res['message']} [[FILE_ACTION:{target_q}]]" if res["ok"] else f"❌ {res['error']}"), "file_open", None, None

            found = system_tools.search_files_everywhere(target_q, max_results=8, timeout_sec=5.5)
            results = found.get("results", [])
            if results:
                _LAST_FILE_RESULTS[session_id] = results
                best = results[0]
                system_tools.open_file_or_folder(best["path"], reveal_in_explorer=(kind_word == "folder" or best["is_dir"]))
                msg = (
                    f"✅ Membuka **{best['name']}** secara langsung di laptop Anda:\n"
                    f"- **#1** `{best['path']}` [[FILE_ACTION:{best['path']}]]"
                )
                if len(results) > 1:
                    others = "\n".join(
                        f"- **#{i+2}** **{r['name']}** — `{r['path']}` [[FILE_ACTION:{r['path']}]]"
                        for i, r in enumerate(results[1:6])
                    )
                    msg += f"\n\n**File serupa lainnya yang ditemukan (klik untuk membuka):**\n{others}"
                return msg, "file_open", None, None
            elif kind_word:
                return f"❌ Tidak menemukan {kind_word} dengan kata kunci **`\"{target_q}\"`** di laptop Anda.", "file_open", None, None

    # 6. Open Application ("buka ...", "bukain ...", "jalankan aplikasi ...")
    open_match = re.match(r"^(?:tolong\s+)?(?:buka|bukain|jalankan(?:\s+aplikasi)?)\s+(.+)$", low)
    if open_match:
        target_app = open_match.group(1).strip()
        if not any(k in target_app for k in ("file", "catatan", "todo", "tugas", "folder")):
            res = system_tools.open_application(target_app)
            return res["message"], "open_application", None, None

    # 7. System Status / PC Info
    if any(
        kw in low
        for kw in (
            "status pc",
            "status sistem",
            "status komputer",
            "cek ram",
            "cek baterai",
            "cek cpu",
            "cek disk",
            "info pc",
            "info sistem",
            "kondisi pc",
            "spek pc",
        )
    ):
        return system_tools.format_system_status_markdown(), "system_status", None, None

    # 8. To-Do List: Add
    todo_add_match = re.match(
        r"^(?:tolong\s+)?(?:tambah(?:kan)?\s+(?:tugas|todo)|ingatkan\s+saya(?:\s+untuk)?|buat\s+(?:tugas|todo))\s*[:\-]?\s*(.+)$",
        raw,
        flags=re.IGNORECASE,
    )
    if todo_add_match:
        task_text = todo_add_match.group(1).strip()
        prio = "normal"
        if any(w in task_text.lower() for w in ("penting", "urgent", "prioritas tinggi", "[high]")):
            prio = "high"
        elif any(w in task_text.lower() for w in ("santai", "prioritas rendah", "[low]")):
            prio = "low"
        res = notes_tools.add_todo_item(title=task_text, priority=prio)
        return res["message"], "todo_add", None, None

    # 9. To-Do List: Complete
    todo_done_match = re.match(
        r"^(?:tolong\s+)?(?:selesaikan\s+(?:tugas|todo)|tandai\s+selesai|tugas\s+selesai|done\s+todo)\s*[:\-#]?\s*(.+)$",
        raw,
        flags=re.IGNORECASE,
    )
    if todo_done_match:
        q = todo_done_match.group(1).strip()
        res = notes_tools.complete_todo_item(q)
        return res["message"], "todo_complete", None, None

    # 10. To-Do List: Show
    if any(
        kw in low
        for kw in (
            "lihat tugas",
            "liat tugas",
            "daftar tugas",
            "lihat todo",
            "liat todo",
            "daftar todo",
            "todo list",
            "apa tugas saya",
            "cek tugas",
        )
    ):
        return notes_tools.get_todos_markdown(include_completed=True), "todo_list", None, None

    # 11. Notes: Create / Save
    note_add_match = re.match(
        r"^(?:tolong\s+)?(?:buat\s+catatan|simpan\s+catatan|catat)\s*[:\-]?\s*(.+)$",
        raw,
        flags=re.IGNORECASE,
    )
    if note_add_match:
        body = note_add_match.group(1).strip()
        if ":" in body:
            title, content = body.split(":", 1)
        elif "-" in body and len(body.split("-", 1)[0]) < 45:
            title, content = body.split("-", 1)
        else:
            words = body.split()
            title = " ".join(words[:4]) + ("..." if len(words) > 4 else "")
            content = body
        res = notes_tools.create_or_update_note(title=title.strip(), content=content.strip())
        return res["message"], "note_save", None, None

    # 12. Notes: List / Search
    if any(kw in low for kw in ("lihat catatan", "liat catatan", "daftar catatan", "buka catatan", "cari catatan")):
        search_q = ""
        m = re.search(r"cari\s+catatan\s+(.+)$", raw, flags=re.IGNORECASE)
        if m:
            search_q = m.group(1).strip()
        return notes_tools.get_notes_markdown(search=search_q), "note_list", None, None

    # 13. Long-Term Memory Fact ("ingat bahwa ...")
    fact_match = re.match(r"^(?:tolong\s+)?(?:ingat\s+bahwa|simpan\s+ke\s+memori)\s+(.+)$", raw, flags=re.IGNORECASE)
    if fact_match:
        fact_str = fact_match.group(1).strip()
        memory.add_fact(fact_str)
        return f"🧠 Siap, WALLE telah menyimpan ke memori jangka panjang: **\"{fact_str}\"**.", "memory_fact", None, None

    # 14. Clipboard Tools
    if "clipboard" in low:
        clip_text = system_tools.get_clipboard_text()
        if not clip_text.strip():
            return "📋 **Clipboard Anda saat ini kosong** (atau tidak berisi teks).", "clipboard", None, None
        if any(w in low for w in ("rangkum", "jelaskan", "terjemahkan", "analisis", "perbaiki")):
            ans = call_ollama_chat(
                user_prompt=raw,
                session_id=session_id,
                extra_context=f"Isi Clipboard User:\n{clip_text[:4000]}",
                use_history=False,
            )
            return f"📋 **Analisis Isi Clipboard:**\n\n{ans}", "clipboard_ai", None, None
        return f"📋 **Isi Clipboard Saat Ini:**\n```\n{clip_text[:3000]}\n```", "clipboard", None, None

    # 15. File System: List workspace files (ONLY when user asks for workspace file list specifically)
    if low in ("daftar file", "lihat file", "liat file", "isi folder", "list file", "daftar file proyek"):
        files = system_tools.list_local_files("")
        if not files:
            return "📂 Folder kerja tidak ditemukan atau kosong.", "file_list", None, None
        lines = [f"### 📂 Daftar File di Folder Proyek (`{memory.get_setting('workspace_dir')}`)"]
        for f in files:
            icon = "📁" if f["is_dir"] else "📄"
            sz = f" *({f['size_kb']} KB)*" if not f["is_dir"] else ""
            lines.append(f"- {icon} `{f['name']}`{sz} [[FILE_ACTION:{f['path']}]]")
        return "\n".join(lines), "file_list", None, None

    # 16. File System: Write file ("tulis file nama.txt: isi...")
    write_match = re.match(
        r"^(?:tolong\s+)?(?:tulis|buat)\s+file\s+([^\s:]+)\s*[:\-]\s*(.+)$",
        raw,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if write_match:
        fname, fcontent = write_match.group(1).strip(), write_match.group(2).strip()
        res = system_tools.write_local_file(fname, fcontent)
        return (res["message"] if res["ok"] else f"❌ {res['error']}"), "file_write", None, None

    # 17. File System: Read / Summarize file ("baca file ...", "rangkum file ...")
    read_match = re.search(
        r"(?:baca|rangkum|jelaskan|analisis)\s+file\s+(.+)$",
        raw,
        flags=re.IGNORECASE,
    )
    if read_match:
        fname = read_match.group(1).strip().strip("\"'")
        res = system_tools.read_local_file(fname)
        if not res["ok"]:
            return f"❌ {res['error']}", "file_read", None, None
        if any(w in low for w in ("rangkum", "jelaskan", "analisis", "apa isi")):
            ans = call_ollama_chat(
                user_prompt=f"Jelaskan secara ringkas isi file {fname} berikut.",
                session_id=session_id,
                extra_context=f"Lokasi File: {res['path']}\nIsi File:\n{res['content']}",
                use_history=False,
            )
            return f"📄 **Analisis File `{res['path']}`:** [[FILE_ACTION:{res['path']}]]\n\n{ans}", "file_read_ai", None, None
        return f"📄 **Isi File `{res['path']}`:** [[FILE_ACTION:{res['path']}]]\n```\n{res['content'][:4000]}\n```", "file_read", None, None

    # 18. Web URL Reader / Summarizer
    url_match = re.search(r"(https?://[^\s]+)", raw)
    if url_match and any(w in low for w in ("baca", "rangkum", "buka", "jelaskan", "apa isi", "ringkas")):
        target_url = url_match.group(1)
        page = web_tools.fetch_webpage_text(target_url)
        if not page["ok"]:
            return f"❌ {page['error']}", "web_fetch", None, None
        ans = call_ollama_chat(
            user_prompt=f"Rangkum halaman web ini: {raw}",
            session_id=session_id,
            extra_context=f"Judul: {page['title']}\nURL: {page['url']}\nIsi:\n{page['content']}",
            use_history=False,
        )
        return f"🌐 **Ringkasan Web ({page['title']}):**\n\n{ans}", "web_fetch", None, None

    # 19. Web Search (DuckDuckGo / Wikipedia)
    web_search_match = re.match(
        r"^(?:tolong\s+)?(?:cari\s+di\s+(?:internet|web|google)|cari(?:kan)?\s+info(?:rmasi)?\s+tentang|googling|search|berita\s+terbaru)\s*[:\-]?\s*(.+)$",
        raw,
        flags=re.IGNORECASE,
    )
    if web_search_match:
        query = web_search_match.group(1).strip()
        results = web_tools.search_web(query, max_results=5)
        if not results:
            return f"🌐 Tidak ditemukan hasil pencarian web untuk `'{query}'`.", "web_search", None, None
        snippets_text = "\n\n".join(
            f"[{i+1}] {r['title']}\nURL: {r['url']}\nRingkasan: {r['snippet']}"
            for i, r in enumerate(results)
        )
        ans = call_ollama_chat(
            user_prompt=f"Jawab pertanyaan tentang '{query}' berdasarkan hasil pencarian web berikut.",
            session_id=session_id,
            extra_context=snippets_text,
            use_history=False,
        )
        sources_md = "\n".join(f"- [{r['title']}]({r['url']})" for r in results[:4] if r.get("url"))
        full_reply = f"🌐 **Hasil Pencarian Web: `{query}`**\n\n{ans}\n\n**Sumber:**\n{sources_md}"
        return full_reply, "web_search", None, None

    # 20. Built-in Skill Help / Identity
    if any(kw in low for kw in ("apa yang bisa kamu lakukan", "fitur kamu apa", "skill kamu apa", "bantuan", "cara pakai")):
        help_md = (
            "### 🤖 Daftar Skill & Kemampuan WALLE\n"
            "- **🔍 Cari File di Seluruh PC:** `\"Cari file laporan\"`, `\"Dimana file skripsi.pdf\"`, `\"Buka file agent_utama.py\"`\n"
            "- **📷 Kamera & Vision (LLaVA):** `\"Liat kamera\"`, `\"Apa di depanmu\"`, atau klik tombol **📷 Live Kamera**\n"
            "- **🖥️ Screenshot & Analisis Layar:** `\"Screenshot layar\"`, `\"Lihat layar\"`\n"
            "- **📋 To-Do List & Catatan:** `\"Tambah tugas: ...\"`, `\"Lihat tugas\"`, `\"Catat ide: ...\"`\n"
            "- **💻 Kontrol Aplikasi & Status PC:** `\"Status PC\"`, `\"Buka kalkulator\"`, `\"Buka vscode\"`, `\"Baca clipboard\"`\n"
            "- **🌐 Pencarian Web:** `\"Cari di internet tentang ...\"`"
        )
        return help_md, "walle_skills", None, None

    # 21. General Multi-Turn Chat with Hybrid AI (Gemini / Groq / Ollama)
    reply = call_ollama_chat(user_prompt=raw, session_id=session_id, use_history=True)

    # Intercept LLM tool tags if the LLM realized the user wanted to search or open local files!
    search_tag = re.search(r"\[\[SEARCH_FILE:([^\]]+)\]\]", reply)
    if search_tag:
        q_from_llm = search_tag.group(1).strip()
        res = system_tools.search_files_everywhere(q_from_llm, max_results=20, timeout_sec=6.5)
        return _format_file_search_results(res, session_id=session_id), "file_search", None, None

    open_tag = re.search(r"\[\[OPEN_FILE:([^\]]+)\]\]", reply)
    if open_tag:
        q_open = open_tag.group(1).strip()
        found = system_tools.search_files_everywhere(q_open, max_results=6, timeout_sec=5.5)
        results = found.get("results", [])
        if results:
            _LAST_FILE_RESULTS[session_id] = results
            best = results[0]
            system_tools.open_file_or_folder(best["path"], reveal_in_explorer=best["is_dir"])
            msg = f"✅ Membuka **{best['name']}** secara langsung di laptop Anda:\n- **#1** `{best['path']}` [[FILE_ACTION:{best['path']}]]"
            if len(results) > 1:
                others = "\n".join(
                    f"- **#{i+2}** **{r['name']}** — `{r['path']}` [[FILE_ACTION:{r['path']}]]"
                    for i, r in enumerate(results[1:5])
                )
                msg += f"\n\n**File serupa lainnya yang ditemukan (klik untuk membuka):**\n{others}"
            return msg, "file_open", None, None
        return f"❌ Tidak ditemukan file **`\"{q_open}\"`** di laptop Anda.", "file_open", None, None

    provider = memory.get_setting("ai_provider", "hybrid").lower()
    if provider == "gemini" or (provider == "hybrid" and memory.get_setting("gemini_api_key", "").strip()):
        active_tag = "gemini_ai"
    elif provider == "groq" or (provider == "hybrid" and memory.get_setting("groq_api_key", "").strip()):
        active_tag = "groq_ai"
    else:
        active_tag = "ollama_local"
    return reply, active_tag, None, None


def process_browser_webcam_snapshot(
    image_data_url: str,
    prompt: str = "Jelaskan apa yang terlihat di kamera ini",
    session_id: str = "default",
) -> Dict[str, Any]:
    """Process a webcam frame captured directly from the browser's WebRTC Live Camera modal."""
    user_text = (prompt or "Lihat kamera").strip()
    user_msg = memory.add_message(
        role="user",
        content=f"📷 [Live Kamera] {user_text}",
        source="web",
        session_id=session_id,
    )

    filepath, web_url, b64, err = audio_vision.save_browser_webcam_frame(image_data_url)
    if err or not b64:
        reply_text = f"❌ {err}"
    else:
        vision_ans = audio_vision.analyze_image_with_llava(b64, user_text)
        reply_text = f"📷 **Hasil Live Kamera & Analisis Vision (WALLE):**\n\n{vision_ans}"

    assistant_msg = memory.add_message(
        role="assistant",
        content=reply_text,
        source="web",
        session_id=session_id,
        tool_name="webcam_vision",
        image_url=web_url,
    )
    audio_vision.speak_tts(reply_text, force=False, blocking=False)
    return {
        "ok": True,
        "user_message": user_msg,
        "assistant_message": assistant_msg,
        "tool_name": "webcam_vision",
        "image_url": web_url,
        "image_filepath": filepath,
    }


def process_user_message(
    user_text: str,
    source: str = "web",
    session_id: str = "default",
    speak_reply: bool = False,
) -> Dict[str, Any]:
    """
    Main entry point for Web UI, Voice Push-to-Talk, and Telegram Bot.
    Saves user message, executes hybrid router/tool/LLM, saves assistant reply, and triggers optional TTS.
    """
    cleaned = (user_text or "").strip()
    if not cleaned:
        return {"ok": False, "error": "Pesan tidak boleh kosong."}

    user_msg = memory.add_message(
        role="user",
        content=cleaned,
        source=source,
        session_id=session_id,
    )

    reply_text, tool_name, image_url, image_filepath = _route_and_execute(cleaned, session_id=session_id)

    assistant_msg = memory.add_message(
        role="assistant",
        content=reply_text,
        source=source,
        session_id=session_id,
        tool_name=tool_name,
        image_url=image_url,
    )

    audio_vision.speak_tts(reply_text, force=speak_reply, blocking=False)

    return {
        "ok": True,
        "user_message": user_msg,
        "assistant_message": assistant_msg,
        "tool_name": tool_name,
        "image_url": image_url,
        "image_filepath": image_filepath,
    }
