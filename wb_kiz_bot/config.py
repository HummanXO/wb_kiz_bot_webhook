import os
import warnings
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from urllib3.util.retry import Retry
from requests.adapters import HTTPAdapter
import requests

# Load .env in main.py, but calling here is harmless if imported standalone
load_dotenv()

API_BASE = os.getenv("API_BASE", "https://marketplace-api.wildberries.ru").rstrip("/")
LABEL_SIZE = os.getenv("LABEL_SIZE", "58x40")
WORKDIR = Path(os.getenv("WORKDIR", "./work"))
WORKDIR.mkdir(parents=True, exist_ok=True)

CONTENT_TOKEN = os.getenv("CONTENT_TOKEN", "").strip()
ORDERS_LOOKBACK_DAYS = int(os.getenv("ORDERS_LOOKBACK_DAYS", "30"))

WB_CARD_HOST = os.getenv("CARD_HOST", "https://card.wb.ru").rstrip("/")
WB_CARD_DEST = os.getenv("WB_DEST", "-1257786")
WB_CARD_APPTYPE = os.getenv("WB_APPTYPE", "1")
WB_CARD_CURR = os.getenv("WB_CURR", "rub")
WB_CARD_LOCALE = os.getenv("WB_LOCALE", "ru")
WB_CARD_SPP = os.getenv("WB_SPP", "0")

PHOTO_DEBUG = os.getenv("PHOTO_DEBUG", "").strip().lower() in {"1","true","yes","on"}

BOT_TOKEN: Optional[str] = os.getenv("BOT_TOKEN")
DB_URL: str = os.getenv("DB_URL", str((WORKDIR / "app.db").resolve()))
ENCRYPTION_KEY: Optional[str] = os.getenv("ENCRYPTION_KEY")

WEBHOOK_URL: Optional[str] = os.getenv("WEBHOOK_URL")
WEBHOOK_SECRET: Optional[str] = os.getenv("WEBHOOK_SECRET")
WEBHOOK_PATH: str = os.getenv("WEBHOOK_PATH", "/bot").strip() or "/bot"
if not WEBHOOK_PATH.startswith("/"):
    WEBHOOK_PATH = "/" + WEBHOOK_PATH
WEB_SERVER_HOST: str = os.getenv("WEB_SERVER_HOST", "0.0.0.0")
WEB_SERVER_PORT: int = int(os.getenv("WEB_SERVER_PORT", "8080"))
WEBHOOK_DROP_PENDING: bool = os.getenv("WEBHOOK_DROP_PENDING_UPDATES", "true").strip().lower() in {"1", "true", "yes", "on"}


def build_session() -> requests.Session:
    s = requests.Session()
    retry = Retry(
        total=5,
        backoff_factor=0.6,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "POST"}),
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=20, pool_maxsize=20)
    s.mount("https://", adapter)
    s.mount("http://", adapter)

    s.verify = False
    warnings.filterwarnings("ignore", message="Unverified HTTPS request")
    try:
        requests.packages.urllib3.disable_warnings()  # type: ignore
    except Exception:
        pass
    return s


def build_content_session(content_token: str) -> requests.Session:
    s = build_session()
    if content_token:
        s.headers.update({
            "Authorization": content_token,
            "Content-Type": "application/json",
        })
    return s


# Shared HTTP session to be reused by API clients
HTTP = build_session()
