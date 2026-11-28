"""Shared bits: paths, env, LLM, browser, job ids, logging."""
import hashlib
import logging
import os
import shutil
import subprocess
import sys
import time
from contextlib import suppress
from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import urlopen

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = ROOT / "data"
LOGS = ROOT / "logs"
SHOTS = LOGS / "screens"
CV = DATA / "cv.pdf"
DB = DATA / "applied.db"
PROFILE = DATA / "chrome-profile"  # logins live in here, not in your main browser

for d in (DATA, LOGS, SHOTS):
    d.mkdir(parents=True, exist_ok=True)

load_dotenv(ROOT / ".env")

log = logging.getLogger("job-agent")


def setup_logging() -> None:
    if log.handlers:
        return
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
    out = logging.StreamHandler(sys.stdout)
    out.setFormatter(fmt)
    fh = logging.FileHandler(LOGS / f"run-{date.today()}.log", encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
    for h in (out, fh):
        log.addHandler(h)


def llm():
    """The model. DeepSeek if its key is set, otherwise OpenAI."""
    from browser_use import ChatOpenAI

    if os.getenv("DEEPSEEK_API_KEY"):
        return ChatOpenAI(
            model=os.getenv("DEEPSEEK_MODEL", "deepseek-flash"),
            api_key=os.environ["DEEPSEEK_API_KEY"],
            base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        )
    if os.getenv("OPENAI_API_KEY"):
        return ChatOpenAI(model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    raise SystemExit("No DEEPSEEK_API_KEY or OPENAI_API_KEY in .env")


_browser = None
_helpers = None
_chrome = None
PORT = 9222  # ponytail: fixed debug port, one run at a time. Make it per-run if runs ever overlap.


def _chrome_up() -> bool:
    with suppress(Exception), urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=1) as r:
        return r.status == 200
    return False


async def browser_ready(headless: bool = False):
    """The one browser for this process, started once, plus the page helpers.

    Chrome is launched plainly (no automation flags) and we attach over CDP: Cloudflare's
    human check and Google sign-in reject a browser that browser-use launched itself.
    """
    global _browser, _helpers, _chrome
    if headless:
        log.warning("--headless ignored: the attached Chrome is always visible, that is what gets past Cloudflare")
    if _browser is None:
        from browser_use import Browser

        if not _chrome_up():
            exe = os.getenv("CHROME_PATH") or shutil.which("google-chrome-stable") or shutil.which("chromium")
            _chrome = subprocess.Popen([exe, f"--remote-debugging-port={PORT}", f"--user-data-dir={PROFILE}",
                                        "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(40):
                if _chrome_up():
                    break
                time.sleep(0.5)
            else:
                raise SystemExit(f"chrome never answered on port {PORT}")
        _browser = Browser(cdp_url=f"http://127.0.0.1:{PORT}", keep_alive=True)
    if _helpers is None:
        os.environ.update({str(k): str(v) for k, v in (await _browser.start()).items()})
        from browser_harness import helpers

        _helpers = helpers
    return _helpers, _browser


async def close() -> None:
    global _browser, _helpers, _chrome
    if _browser is not None:
        with suppress(Exception):
            await _browser.stop()
    if _chrome is not None:  # only the Chrome we launched; an already-running one yours stays up
        with suppress(Exception):
            _chrome.terminate()
    _browser = _helpers = _chrome = None


_DROP = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "trk", "trkinfo", "from", "src", "ref", "refid", "v", "sid", "fbclid", "gclid",
}


def job_id(url: str) -> str:
    """Stable id for a posting: the url minus tracking junk, hashed."""
    p = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(p.query) if k.lower() not in _DROP]
    canon = urlunsplit(("https", p.netloc.lower().removeprefix("www."), p.path.rstrip("/"), urlencode(query), ""))
    return hashlib.sha1(canon.encode()).hexdigest()[:16]
