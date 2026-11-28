import base64
import ctypes
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np
import pyaudiowpatch as pyaudio
import requests
import win32con
import win32gui
import win32ui
from gtts import gTTS

sys.modules["pyaudio"] = pyaudio
import speech_recognition as sr

from core import memory

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAPTURES_DIR = os.path.join(BASE_DIR, "static", "captures")
os.makedirs(CAPTURES_DIR, exist_ok=True)

_tts_lock = threading.Lock()


def speak_tts(teks: str, force: bool = False, blocking: bool = False) -> None:
    """Play Indonesian TTS audio if tts_enabled is true or force=True."""
    if not force and memory.get_setting("tts_enabled", "false").lower() != "true":
        return

    def _worker(raw_text: str) -> None:
        teks_str = str(raw_text).replace("\n", " ").replace("\r", " ")
        teks_bersih = re.sub(r"[^\w\s.,?!]", "", teks_str).strip()
        if not teks_bersih:
            return
        if len(teks_bersih) > 450:
            teks_bersih = teks_bersih[:450] + "..."

        with _tts_lock:
            fd, file_audio = tempfile.mkstemp(suffix=".mp3", prefix="walle_tts_")
            os.close(fd)
            try:
                tts = gTTS(text=teks_bersih, lang="id", slow=False)
                tts.save(file_audio)

                uri_path = file_audio.replace("\\", "/")
                ps_script = f"""
                Add-Type -AssemblyName presentationCore
                $player = New-Object System.Windows.Media.MediaPlayer
                $player.Open([System.Uri]"file:///{uri_path}")
                $player.Play()
                Start-Sleep -Milliseconds 500
                while ($player.NaturalDuration.HasTimeSpan -and $player.Position -lt $player.NaturalDuration.TimeSpan) {{
                    Start-Sleep -Milliseconds 100
                }}
                $player.Close()
                """
                subprocess.run(
                    ["powershell", "-NoProfile", "-Command", ps_script],
                    check=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception as e:
                print(f"[TTS Error]: {e}")
            finally:
                time.sleep(0.2)
                if os.path.exists(file_audio):
                    try:
                        os.remove(file_audio)
                    except Exception:
                        pass

    if blocking:
        _worker(teks)
    else:
        threading.Thread(target=_worker, args=(teks,), daemon=True).start()


def listen_push_to_talk() -> Dict[str, Any]:
    """Record a single voice command using cafe-friendly thresholds (Push-to-Talk)."""
    recognizer = sr.Recognizer()
    try:
        min_energy = int(float(memory.get_setting("mic_energy_threshold", "1200")))
    except ValueError:
        min_energy = 1200
    try:
        pause_sec = float(memory.get_setting("mic_pause_threshold", "0.8"))
    except ValueError:
        pause_sec = 0.8
    try:
        phrase_limit = int(float(memory.get_setting("mic_phrase_limit", "7")))
    except ValueError:
        phrase_limit = 7

    recognizer.energy_threshold = min_energy
    recognizer.dynamic_energy_threshold = False
    recognizer.pause_threshold = max(0.5, pause_sec)
    recognizer.non_speaking_duration = min(0.5, recognizer.pause_threshold)

    try:
        with sr.Microphone() as source:
            recognizer.adjust_for_ambient_noise(source, duration=0.8)
            recognizer.energy_threshold = max(recognizer.energy_threshold, min_energy)
            audio = recognizer.listen(source, timeout=6, phrase_time_limit=phrase_limit)
        text = recognizer.recognize_google(audio, language="id-ID")
        return {
            "ok": True,
            "text": text,
            "energy_threshold": int(recognizer.energy_threshold),
        }
    except sr.WaitTimeoutError:
        return {
            "ok": False,
            "error": "Tidak ada suara yang terdeteksi (timeout). Coba bicara lebih dekat ke mikrofon.",
        }
    except sr.UnknownValueError:
        return {
            "ok": False,
            "error": "Suara tidak dapat dikenali dengan jelas (mungkin tertutup noise sekitar).",
        }
    except sr.RequestError as e:
        return {
            "ok": False,
            "error": f"Gagal menghubungi layanan Google Speech Recognition: {e}",
        }
    except Exception as e:
        return {
            "ok": False,
            "error": f"Gagal mengakses mikrofon: {e}",
        }


def _resize_for_vision(frame_bgr: np.ndarray, max_width: int = 1024) -> str:
    h, w = frame_bgr.shape[:2]
    if w > max_width:
        scale = float(max_width) / w
        small = cv2.resize(frame_bgr, (max_width, int(h * scale)), interpolation=cv2.INTER_AREA)
    else:
        small = frame_bgr
    _, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), 84])
    return base64.b64encode(buf.tobytes()).decode("utf-8")


def save_browser_webcam_frame(data_url_or_b64: str) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Save a base64 webcam frame captured from the browser's WebRTC live preview."""
    try:
        raw_b64 = data_url_or_b64.strip()
        if "," in raw_b64:
            raw_b64 = raw_b64.split(",", 1)[1]
        img_bytes = base64.b64decode(raw_b64)
        arr = np.frombuffer(img_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return None, None, None, "Format gambar kamera dari browser tidak valid."

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"webcam_{ts}.jpg"
        filepath = os.path.join(CAPTURES_DIR, filename)
        cv2.imwrite(filepath, frame, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
        cv2.imwrite(os.path.join(BASE_DIR, "mata_agent.jpg"), frame)

        b64_small = _resize_for_vision(frame, max_width=960)
        return filepath, f"/static/captures/{filename}", b64_small, None
    except Exception as e:
        return None, None, None, f"Gagal menyimpan gambar kamera browser: {e}"


def capture_webcam() -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """
    Capture frame from webcam on Windows trying multiple OpenCV backends
    (DirectShow CAP_DSHOW first to avoid Windows 11 MSMF lockups, then MSMF/ANY)
    with warm-up frames so auto-exposure adjusts properly.
    """
    attempts = [
        (0, cv2.CAP_DSHOW),
        (0, cv2.CAP_ANY),
        (1, cv2.CAP_DSHOW),
        (0, cv2.CAP_MSMF),
    ]
    frame = None
    for cam_idx, backend in attempts:
        cam = None
        try:
            cam = cv2.VideoCapture(cam_idx, backend)
            if not cam or not cam.isOpened():
                if cam:
                    cam.release()
                continue
            # Warm up sensor for auto-brightness
            for _ in range(6):
                ok, temp_frame = cam.read()
                if ok and temp_frame is not None and temp_frame.size > 0:
                    frame = temp_frame
                time.sleep(0.04)
            cam.release()
            if frame is not None and np.mean(frame) > 1.5:
                break
        except Exception:
            if cam:
                try:
                    cam.release()
                except Exception:
                    pass

    if frame is None:
        return (
            None,
            None,
            None,
            "Gagal mengakses webcam lewat driver OpenCV. Pastikan kamera tidak sedang dipakai aplikasi lain (seperti Zoom/Meet), atau gunakan tombol '📷 Live Kamera' di kiri atas dashboard.",
        )

    try:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"webcam_{ts}.jpg"
        filepath = os.path.join(CAPTURES_DIR, filename)
        cv2.imwrite(filepath, frame, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
        cv2.imwrite(os.path.join(BASE_DIR, "mata_agent.jpg"), frame)

        b64 = _resize_for_vision(frame, max_width=960)
        return filepath, f"/static/captures/{filename}", b64, None
    except Exception as e:
        return None, None, None, f"Error menyimpan foto webcam: {e}"


def capture_screenshot() -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Capture full screen screenshot on Windows using win32ui + OpenCV."""
    try:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

        hdesktop = win32gui.GetDesktopWindow()
        width = ctypes.windll.user32.GetSystemMetrics(0)
        height = ctypes.windll.user32.GetSystemMetrics(1)

        desktop_dc = win32gui.GetWindowDC(hdesktop)
        img_dc = win32ui.CreateDCFromHandle(desktop_dc)
        mem_dc = img_dc.CreateCompatibleDC()

        screenshot = win32ui.CreateBitmap()
        screenshot.CreateCompatibleBitmap(img_dc, width, height)
        mem_dc.SelectObject(screenshot)
        mem_dc.BitBlt((0, 0), (width, height), img_dc, (0, 0), win32con.SRCCOPY)

        signed_ints = screenshot.GetBitmapBits(True)
        img = np.frombuffer(signed_ints, dtype="uint8")
        img.shape = (height, width, 4)

        mem_dc.DeleteDC()
        win32gui.DeleteObject(screenshot.GetHandle())
        img_dc.DeleteDC()
        win32gui.ReleaseDC(hdesktop, desktop_dc)

        frame_bgr = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"screen_{ts}.jpg"
        filepath = os.path.join(CAPTURES_DIR, filename)
        cv2.imwrite(filepath, frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 88])

        b64 = _resize_for_vision(frame_bgr, max_width=1024)
        return filepath, f"/static/captures/{filename}", b64, None
    except Exception as e:
        return None, None, None, f"Gagal mengambil screenshot layar: {e}"


def _clean_visual_question(user_prompt: str) -> str:
    """
    Strip command words like 'screenshot layar' or 'lihat kamera' so LLaVA does not
    think the user is asking LLaVA itself to operate hardware or refuse meta-instructions.
    """
    cleaned = re.sub(
        r"\b(tolong|coba|screenshot|tangkap|layar|lihat|liat|kamera|webcam|foto|dan|jelaskan|isinya|apa|yang|ada|di|depanmu|depanku)\b",
        " ",
        user_prompt.lower(),
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,?!")
    if len(cleaned) < 4:
        return "Jelaskan dengan singkat apa yang terlihat di dalam gambar ini dalam bahasa Indonesia."
    return f"Jelaskan apa yang terlihat di dalam gambar ini terkait: {cleaned} (jawab dalam bahasa Indonesia)."


def analyze_image_with_gemini(image_b64: str, prompt: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Analyze base64 JPEG image using Google Gemini Vision API (default: gemini-2.5-flash).
    Returns (response_text, error_str).
    """
    api_key = memory.get_setting("gemini_api_key", "").strip()
    if not api_key:
        return None, "Gemini API Key belum diatur."
    model = memory.get_setting("gemini_model", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
    visual_prompt = _clean_visual_question(prompt)

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "system_instruction": {
            "parts": [
                {
                    "text": (
                        "Kamu adalah WALLE, asisten AI berbahasa Indonesia. "
                        "Analisis gambar yang diberikan dan jawab dengan Bahasa Indonesia yang luwes, jelas, dan ringkas."
                    )
                }
            ]
        },
        "contents": [
            {
                "parts": [
                    {"text": visual_prompt},
                    {"inline_data": {"mime_type": "image/jpeg", "data": image_b64}},
                ]
            }
        ],
        "generationConfig": {"temperature": 0.3, "maxOutputTokens": 600},
    }
    try:
        resp = requests.post(url, json=payload, timeout=35)
        if resp.status_code != 200:
            err_msg = resp.json().get("error", {}).get("message", resp.text[:200])
            return None, f"Gemini API Error ({resp.status_code}): {err_msg}"
        data = resp.json()
        candidates = data.get("candidates", [])
        if candidates:
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts).strip()
            if text:
                return text, None
        return None, "Gemini tidak mengembalikan deskripsi gambar."
    except Exception as e:
        return None, f"Koneksi ke Gemini gagal: {e}"


def analyze_image_with_llava(image_b64: str, prompt: str) -> str:
    """
    Hybrid Vision Analyzer:
    - If ai_provider is 'gemini' or 'hybrid' (with gemini_api_key configured), uses Gemini Vision first.
    - Automatically falls back to local Ollama vision model (default: llava) if offline or in 'ollama' mode.
    """
    provider = memory.get_setting("ai_provider", "hybrid").lower().strip()
    gemini_key = memory.get_setting("gemini_api_key", "").strip()

    if provider in ("gemini", "hybrid") and gemini_key:
        gem_ans, gem_err = analyze_image_with_gemini(image_b64, prompt)
        if gem_ans:
            return gem_ans
        if provider == "gemini":
            return f"⚠️ **Gagal menganalisis gambar dengan Gemini API:** {gem_err}\n*(Tip: Ubah mode ke **Hybrid** di Pengaturan jika ingin otomatis fallback ke Ollama Lokal saat gagal).*"
        # In hybrid mode, silently fall back to local Ollama LLaVA

    ollama_url = memory.get_setting("ollama_url", "http://localhost:11434").rstrip("/")
    vision_model = memory.get_setting("vision_model", "llava")

    visual_prompt = _clean_visual_question(prompt)
    payload = {
        "model": vision_model,
        "prompt": visual_prompt,
        "images": [image_b64],
        "stream": False,
        "options": {
            "num_ctx": 2048,
            "num_predict": 220,
            "temperature": 0.2,
        },
    }
    try:
        resp = requests.post(f"{ollama_url}/api/generate", json=payload, timeout=(10, 240))
        resp.raise_for_status()
        answer = (resp.json().get("response") or "").strip()

        # Guard against LLaVA safety/meta-instruction confusion ("Maaf, saya tidak bisa membantu...")
        refusal_phrases = (
            "maaf, saya tidak bisa membantu",
            "saya tidak dapat membantu",
            "i cannot fulfill",
            "i'm sorry, i can't",
            "tidak memiliki akses",
        )
        if not answer or any(p in answer.lower() for p in refusal_phrases):
            fallback_payload = {
                "model": vision_model,
                "prompt": "Describe clearly what objects, text, or people are visible in this image.",
                "images": [image_b64],
                "stream": False,
                "options": {"num_ctx": 2048, "num_predict": 200, "temperature": 0.2},
            }
            resp2 = requests.post(f"{ollama_url}/api/generate", json=fallback_payload, timeout=(10, 180))
            if resp2.status_code == 200:
                eng_desc = (resp2.json().get("response") or "").strip()
                if eng_desc:
                    chat_model = memory.get_setting("chat_model", "llama3")
                    tr_resp = requests.post(
                        f"{ollama_url}/api/generate",
                        json={
                            "model": chat_model,
                            "prompt": f"Terjemahkan deskripsi visual berikut ke bahasa Indonesia yang alami dan ringkas:\n\n{eng_desc}\n\nHasil terjemahan:",
                            "stream": False,
                            "options": {"num_ctx": 1024, "num_predict": 220, "temperature": 0.3},
                        },
                        timeout=(10, 120),
                    )
                    if tr_resp.status_code == 200:
                        tr_text = (tr_resp.json().get("response") or "").strip()
                        if tr_text:
                            return tr_text
                    return eng_desc
        return answer or "Model vision tidak mengembalikan respons."
    except Exception as e:
        return (
            f"Gagal menghubungi model vision `{vision_model}` di Ollama ({ollama_url}). "
            f"Pastikan Ollama aktif atau isi **Google Gemini API Key** di menu ⚙️ Pengaturan agar analisis kamera/layar berjalan instan via Cloud. Detail: {e}"
        )
