from gtts import gTTS
import time
import os
import subprocess 
import cv2
import base64
import requests
import pyaudiowpatch as pyaudio
import sys
import re

# Bridging PyAudioWPatch
sys.modules['pyaudio'] = pyaudio
import speech_recognition as sr


def bicara(teks):
    print(f"Agent: {teks}")

    teks_str = str(teks).replace('\n', ' ').replace('\r', ' ')
    teks_bersih = re.sub(r'[^\w\s.,?!]', '', teks_str).strip()

    if not teks_bersih:
        return

    file_audio = os.path.abspath("suara_agent.mp3")

    try:
        # Generate suara Bahasa Indonesia
        tts = gTTS(text=teks_bersih, lang='id', slow=False)
        tts.save(file_audio)

        # Perintah PowerShell yang lebih stabil dan kompatibel dengan Windows 10/11
        ps_script = f"""
        Add-Type -AssemblyName presentationCore
        $player = New-Object System.Windows.Media.MediaPlayer
        $player.Open([System.Uri]"{file_audio}")
        $player.Play()
        Start-Sleep -Milliseconds 500
        while ($player.NaturalDuration.HasTimeSpan -and $player.Position -lt $player.NaturalDuration.TimeSpan) {{
            Start-Sleep -Milliseconds 100
        }}
        $player.Close()
        """

        # Jalankan PowerShell dengan script blok di atas
        subprocess.run(["powershell", "-Command", ps_script], check=True)

    except Exception as e:
        print(f"Error memutar suara TTS: {e}")
    finally:
        time.sleep(0.3)
        if os.path.exists(file_audio):
            try:
                os.remove(file_audio)
            except Exception:
                pass


def eksekusi_sistem(perintah):
    if "matikan komputer" in perintah or "matiin komputer" in perintah:
        bicara("Mematikan komputer dalam 5 detik !!!")
        os.system("shutdown /s /t 5")
        return True

    if "buka" in perintah or "bukain" in perintah:
        daftar_aplikasi = {
            "notepad": "notepad",
            "chrome": "chrome",
            "kalkulator": "calc",        # Di Windows, kalkulator dipanggil dengan 'calc'
            "word": "winword",           # Microsoft Word dipanggil dengan 'winword'
            "excel": "excel",
            "paint": "mspaint",
            "file explorer": "explorer",
            "cmd": "cmd",
            "brave":"brave",
            "capcut":"CapCut",
            "text editor":"code",
            "kamera": "start microsoft.windows.camera:" # Aplikasi UWP Windows
        }

        for nama_aplikasi, eksekusi_perintah in daftar_aplikasi.items():
            if nama_aplikasi in perintah:
                bicara(f"Membuka aplikasi: {nama_aplikasi}")
                os.system(f"start {eksekusi_perintah}")
                return True

        bicara("Maaf aplikasi tersebut belum ada di daftar, mohon didaftarkan!!!")
        return True
    
    return False

def analisis_gambar():
    bicara("Sedang mengambil foto dari kamera, mohon ditunggu....")

    kamera = cv2.VideoCapture(0)
    berhasil, frame = kamera.read()
    kamera.release()

    if not berhasil:
        return "Gagal mengakses webcam"

    cv2.imwrite("mata_agent.jpg", frame)

    with open("mata_agent.jpg", "rb") as file_gambar:
        gambar_b64 = base64.b64encode(file_gambar.read()).decode("utf-8")

    url = "http://localhost:11434/api/generate"
    payload = {
        "model": "llava",
        "prompt": "Jelaskan dengan singkat apa yang ada di dalam gambar ini dalam bahasa indonesia",
        "images": [gambar_b64],
        "stream": False
    }

    try:
        respon = requests.post(url, json=payload)
        return respon.json()['response']

    except Exception:
        return "Gagal terhubung ke modul vision Ollama"

def tanya_ollama(pertanyaan):
    url = "http://localhost:11434/api/generate"
    payload = {
        "model": "llama3",
        "prompt": f"Jawab pertanyaan user dalam bahasa Indonesia secara singkat dan padat (maksimal 2 kalimat). pertanyaan: {pertanyaan}",
        "stream": False
    }
    
    try:
        respon = requests.post(url, json=payload)
        return respon.json()['response']

    except Exception:
        return "Pastikan Ollama sudah berjalan"

def jalankan_agent():
    pengenal_suara = sr.Recognizer()

    pengenal_suara.energy_threshold = 1200  # Ambang batas volume suara (makin tinggi = makin tidak sensitif noise)
    pengenal_suara.dynamic_energy_threshold = False  # Menyesuaikan sensitivitas suara secara otomatis
    pengenal_suara.pause_threshold = 0.8  # Jeda diam (dalam detik) sebelum dianggap selesai bicara
    pengenal_suara.non_speaking_duration = 0.5  # Beri ruang napas saat bicara

    with sr.Microphone() as sumber_suara:
        print("Mengkondisikan mikrofon dari kebisingan ruangan...")
        pengenal_suara.adjust_for_ambient_noise(sumber_suara, duration=2)
        pengenal_suara.energy_threshold = max(pengenal_suara.energy_threshold, 1200)

        bicara("Agent lokal siap digunakan. Silahkan bicara!!!")

        while True:
            print("\nMendengarkan......")
            try:
                audio = pengenal_suara.listen(sumber_suara, timeout=5, phrase_time_limit=7)
            except sr.WaitTimeoutError:
                continue

            try:
                teks_perintah = pengenal_suara.recognize_google(audio, language="id-ID").lower()
                print(f"Anda: {teks_perintah}")

                if "berhenti" in teks_perintah or "matikan agent" in teks_perintah:
                    bicara("Sampai jumpa!!!")
                    break

                if eksekusi_sistem(teks_perintah):
                    continue

                elif "lihat" in teks_perintah or "apa di depanmu" in teks_perintah or "foto" in teks_perintah:
                    hasil_penglihatan = analisis_gambar()
                    bicara(hasil_penglihatan)

                else:
                    jawaban = tanya_ollama(teks_perintah)
                    bicara(jawaban)

            except sr.UnknownValueError:
                pass
            except sr.RequestError:
                print("Error pada sistem pengenalan suara....")

if __name__ == "__main__":
    jalankan_agent()