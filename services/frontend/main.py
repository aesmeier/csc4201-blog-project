"""Frontend service: serves the web app (a single-page app in /static).

It contains no business logic. The browser calls the Auth, Post, Comment and Notification
services directly through the gateway at /api/..., and this service only hands out the page.
Any non-API path returns index.html so deep links like /posts/<id> work on refresh.
"""
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

STATIC = Path(__file__).parent / "static"

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"status": "ok", "service": "frontend"}


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path == "api" or path.startswith("api/"):
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "Not found"}}, status_code=404)
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
