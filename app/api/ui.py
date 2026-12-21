from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.config import FRONTEND_DIST

router = APIRouter()

_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Running Coach</title>
</head>
<body>
  <h1>Running Coach</h1>
  <p>The frontend is not built. Run <code>npm run build</code> in <code>frontend/</code>.</p>
</body>
</html>"""


@router.get("/", response_class=HTMLResponse)
async def connect_ui() -> Response:
    # With the SPA built, the front door is the SPA: it shows the dashboard when
    # signed in and the sign-in screen when not. The page below is the fallback
    # for a checkout without a frontend build.
    if FRONTEND_DIST.exists():
        return RedirectResponse(url="/app", status_code=302)
    return HTMLResponse(content=_PAGE)
