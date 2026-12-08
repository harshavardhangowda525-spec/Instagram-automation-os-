"""Desktop popup for a finished edit, and the public link Sarvam posts call results to.

Popup: opens the review page as its own app window (Edge or Chrome `--app`, which Windows always
has), sized like a phone preview. Falls back to the default browser.

Webhook link: Sarvam needs a public https URL to send the call report to. The main studio is never
exposed. A second, tiny server on 127.0.0.1:8421 answers only the webhook path, and a Cloudflare
quick tunnel (cloudflared, free, no account) gives it a temporary https address. If you have your
own public URL that forwards to port 8421, set ICOS_PUBLIC_WEBHOOK_URL instead.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from . import config

log = logging.getLogger("icos.notify")
HOOK_PORT = int(os.getenv("ICOS_WEBHOOK_PORT", "8421"))
TUNNEL_RX = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def popups_on() -> bool:
    return os.getenv("ICOS_POPUP", "1").strip().lower() not in ("0", "false", "off", "no")


def _browser() -> str | None:
    if sys.platform.startswith("win"):
        roots = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        rels = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe",
                r"BraveSoftware\Brave-Browser\Application\brave.exe"]
        for rel in rels:
            for root in roots:
                if root and Path(root, rel).is_file():
                    return str(Path(root, rel))
        return shutil.which("msedge") or shutil.which("chrome")
    if sys.platform == "darwin":
        for app in ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium"):
            p = Path(f"/Applications/{app}.app/Contents/MacOS/{app}")
            if p.is_file():
                return str(p)
        return None
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"):
        if shutil.which(name):
            return shutil.which(name)
    return None


def popup(pid: str) -> str:
    """Opens the review window. Returns how it was opened: app | browser | off | failed."""
    if not popups_on():
        return "off"
    url = f"http://127.0.0.1:{config.PORT}/review/{pid}?popup=1"
    exe = _browser()
    if exe:
        try:
            flags = 0x00000008 if sys.platform.startswith("win") else 0  # DETACHED_PROCESS
            subprocess.Popen([exe, f"--app={url}", "--window-size=960,860", "--window-position=120,60",
                              "--autoplay-policy=no-user-gesture-required"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                             creationflags=flags, close_fds=True)
            return "app"
        except OSError:
            log.warning("couldn't start %s for the popup", exe)
    try:
        return "browser" if webbrowser.open(url, new=1) else "failed"
    except Exception:  # noqa: BLE001
        return "failed"


# ------------------------------------------------------------------ webhook server + tunnel
class HookServer:
    def __init__(self):
        self.lock = threading.Lock()
        self.server = None
        self.tunnel: subprocess.Popen | None = None
        self.tunnel_url = ""
        self.error = ""

    def start_server(self) -> None:
        with self.lock:
            if self.server:
                return
            import uvicorn

            from .webhook import hook_app
            cfg = uvicorn.Config(hook_app, host="127.0.0.1", port=HOOK_PORT, log_level="warning",
                                 lifespan="off", access_log=False)
            self.server = uvicorn.Server(cfg)
            self.server.install_signal_handlers = lambda: None
            threading.Thread(target=self.server.run, name="icos-webhook", daemon=True).start()

    def public_base(self, wait: float = 25) -> str:
        """The https base that reaches the webhook server, starting cloudflared if needed. '' if none."""
        fixed = os.getenv("ICOS_PUBLIC_WEBHOOK_URL", "").strip().rstrip("/")
        self.start_server()
        if fixed:
            return fixed
        with self.lock:
            if self.tunnel and self.tunnel.poll() is None and self.tunnel_url:
                return self.tunnel_url
            exe = os.getenv("ICOS_CLOUDFLARED", "").strip() or shutil.which("cloudflared") or _win_cloudflared()
            if not exe:
                self.error = ("cloudflared isn't installed, so the phone call can't report back. "
                              "Install it (Windows: winget install Cloudflare.cloudflared) or set ICOS_PUBLIC_WEBHOOK_URL.")
                return ""
            self.tunnel_url = ""
            flags = 0x08000000 if sys.platform.startswith("win") else 0  # CREATE_NO_WINDOW
            self.tunnel = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{HOOK_PORT}"],
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                           creationflags=flags)
            threading.Thread(target=self._read_tunnel, args=(self.tunnel,), daemon=True).start()
        end = time.time() + wait
        while time.time() < end and not self.tunnel_url:
            if self.tunnel.poll() is not None:
                break
            time.sleep(0.2)
        if not self.tunnel_url:
            self.error = "cloudflared started but didn't give a public link. Check your internet connection."
        return self.tunnel_url

    def _read_tunnel(self, proc: subprocess.Popen) -> None:
        for line in proc.stdout:  # keep draining so cloudflared never blocks on a full pipe
            m = TUNNEL_RX.search(line)
            if m and not self.tunnel_url:
                self.tunnel_url = m.group(0)
                self.error = ""

    def stop(self) -> None:
        if self.tunnel and self.tunnel.poll() is None:
            self.tunnel.terminate()
        if self.server:
            self.server.should_exit = True


def _win_cloudflared() -> str | None:
    if not sys.platform.startswith("win"):
        return None
    for root in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        p = Path(root, "cloudflared", "cloudflared.exe")
        if root and p.is_file():
            return str(p)
    local = Path(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Links", "cloudflared.exe")
    return str(local) if local.is_file() else None


hooks = HookServer()
