"""For hosts that start an ASGI app themselves, e.g.

    uvicorn olympus.asgi:app --host 0.0.0.0 --port 8080

(PythonAnywhere's ASGI websites use uvicorn with --uds ${DOMAIN_SOCKET}.)
Run one worker only: calls, caps and tokens live in this one process."""

from .server import build_app

_app = build_app()


async def app(scope, receive, send):
    await _app.asgi(scope, receive, send)
