import os
import socket
import subprocess
import sys
import time
import webbrowser

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PYTHONW_EXE = os.path.join(BASE_DIR, "venv", "Scripts", "pythonw.exe")
PYTHON_EXE = os.path.join(BASE_DIR, "venv", "Scripts", "python.exe")
APP_PY = os.path.join(BASE_DIR, "app.py")
HOST = "127.0.0.1"
PORT = 8000
APP_URL = f"http://{HOST}:{PORT}"


def is_server_running() -> bool:
    try:
        with socket.create_connection((HOST, PORT), timeout=0.6):
            return True
    except OSError:
        return False


def start_background_server() -> None:
    exe = PYTHONW_EXE if os.path.exists(PYTHONW_EXE) else PYTHON_EXE
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(
        subprocess, "DETACHED_PROCESS", 0x00000008
    )
    subprocess.Popen(
        [exe, APP_PY, "--host", HOST, "--port", str(PORT), "--no-browser"],
        cwd=BASE_DIR,
        creationflags=creationflags,
        close_fds=True,
    )
    for _ in range(30):
        if is_server_running():
            return
        time.sleep(0.15)


def open_standalone_app_window() -> None:
    """
    Open WALLE in a dedicated chromeless desktop application window (--app=...)
    using Microsoft Edge, Google Chrome, or Brave.
    """
    browser_candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
        r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        os.path.expandvars(r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe"),
    ]
    for browser_path in browser_candidates:
        if os.path.exists(browser_path):
            try:
                subprocess.Popen(
                    [
                        browser_path,
                        f"--app={APP_URL}",
                        "--window-size=1220,800",
                    ],
                    cwd=BASE_DIR,
                )
                return
            except Exception:
                continue

    webbrowser.open(APP_URL)


def ensure_desktop_shortcut() -> None:
    """Ensure WALLE.lnk shortcut exists on the user's Windows Desktop."""
    try:
        import win32com.client

        shell = win32com.client.Dispatch("WScript.Shell")
        desktop = shell.SpecialFolders("Desktop") or os.path.join(os.path.expanduser("~"), "Desktop")
        if not os.path.isdir(desktop):
            return
        lnk_path = os.path.join(desktop, "WALLE.lnk")
        if os.path.exists(lnk_path):
            return
        sc = shell.CreateShortCut(lnk_path)
        sc.TargetPath = PYTHONW_EXE if os.path.exists(PYTHONW_EXE) else PYTHON_EXE
        sc.Arguments = os.path.join(BASE_DIR, "walle_app.pyw")
        sc.WorkingDirectory = BASE_DIR
        ico_path = os.path.join(BASE_DIR, "WALLE.ico")
        if os.path.exists(ico_path):
            sc.IconLocation = f"{ico_path},0"
        sc.Description = "WALLE - Hybrid AI Productivity Agent"
        sc.Save()
    except Exception:
        pass


def stop_existing_server() -> None:
    """Kill any old python/pythonw process listening on PORT (8000) so updated code always loads fresh."""
    try:
        ps_cmd = (
            f"Get-NetTCPConnection -LocalPort {PORT} -State Listen -ErrorAction SilentlyContinue | "
            f"ForEach-Object {{ Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }}"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            timeout=5,
        )
        time.sleep(0.3)
    except Exception:
        pass


if __name__ == "__main__":
    ensure_desktop_shortcut()
    if is_server_running():
        stop_existing_server()
    start_background_server()
    open_standalone_app_window()
