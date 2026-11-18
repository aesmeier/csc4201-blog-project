import os

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

SERVICE_NAME = os.getenv("SERVICE_NAME", "service")
API_PREFIX = os.getenv("API_PREFIX", "")

# Interactive API docs live under the service's own prefix so they are
# reachable through the ingress (e.g. /api/auth/docs).
app = FastAPI(
    title=f"blog-{SERVICE_NAME}",
    docs_url=f"{API_PREFIX}/docs" if API_PREFIX else None,
    redoc_url=None,
    openapi_url=f"{API_PREFIX}/openapi.json" if API_PREFIX else None,
)


def health():
    return {"status": "ok", "service": SERVICE_NAME}


# Health checks. Register these BEFORE any /{id} style routes.
app.add_api_route("/healthz", health, methods=["GET"], include_in_schema=False)
if API_PREFIX:
    app.add_api_route(f"{API_PREFIX}/healthz", health, methods=["GET"])


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def index():
    return f"<h1>{SERVICE_NAME} service</h1>"
