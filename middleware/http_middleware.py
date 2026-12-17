"""HTTP Middleware & Global Exception Handlers."""
from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse


def register_middlewares(app: FastAPI):
    """Attach GZip compression, static cache-control headers, and safe 500 error handling."""
    app.add_middleware(GZipMiddleware, minimum_size=500)

    @app.exception_handler(Exception)
    async def _unhandled_exception_handler(request: Request, exc: Exception):
        print(f"[SERVER ERROR] {request.method} {request.url.path}: {exc}")
        return JSONResponse(status_code=500, content={"detail": "An unexpected server error occurred."})

    @app.middleware("http")
    async def add_no_cache_static_headers(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/static/img/"):
            response.headers["Cache-Control"] = "public, max-age=86400"
        elif request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        return response
