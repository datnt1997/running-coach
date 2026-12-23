"""`npm run dev` forwards the API to the backend and leaves the SPA's own routes to Vite."""
import re
from pathlib import Path

from app.main import app

CONFIG = Path(__file__).resolve().parent.parent / "frontend" / "vite.config.js"


def _proxied() -> list[str]:
    return re.findall(r"'(/[\w-]+)':\s*'http", CONFIG.read_text())


def test_every_api_path_is_proxied():
    # Vite forwards a request whose path starts with a key.
    missing = [path for path in app.openapi()["paths"]
               if not path.startswith("/app") and path != "/" and not any(path.startswith(p) for p in _proxied())]

    assert missing == []


def test_no_spa_route_is_proxied():
    assert not any("/app/runs".startswith(p) or "/app/connection".startswith(p) for p in _proxied())
