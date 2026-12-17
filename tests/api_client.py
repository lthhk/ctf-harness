"""A test client that survives a sandbox without a cross-thread wake-up.

CPython's event loop wakes itself up from another thread by writing one byte
into an AF_UNIX socket pair.  A sandbox may forbid that write.  asyncio turns
the resulting ``PermissionError`` into a silently dropped wake-up, so the loop
stops running and every hop through a worker thread blocks forever.  The stock
``fastapi.testclient.TestClient`` starts the application in a portal thread, so
it never comes back from its first request, and FastAPI's synchronous endpoints
run in the anyio worker pool, so they hang in the same way.

The client below keeps the surface this suite uses and moves the work into the
caller's own event loop: the ASGI application is driven by httpx's ASGI
transport and the worker-pool hops run inline.  What the application does is
unchanged; only the thread it runs on is.
"""
from __future__ import annotations

import asyncio
import inspect
import socket
from typing import Any

import httpx


def cross_thread_wakeup_available() -> bool:
    """Whether a socket may carry the event loop's wake-up byte.

    This is the same write CPython performs in ``BaseEventLoop._write_to_self``.
    """
    try:
        reader, writer = socket.socketpair()
    except OSError:
        return False
    try:
        reader.setblocking(False)
        writer.setblocking(False)
        writer.send(b"\0")
    except OSError:
        return False
    finally:
        reader.close()
        writer.close()
    return True


async def run_sync_inline(func, *args, abandon_on_cancel: bool = False,
                          cancellable: bool | None = None, limiter: Any = None) -> Any:
    """``anyio.to_thread.run_sync`` without the worker thread.

    The arguments anyio accepts are kept so that the function can stand in for
    it; only the thread the callable runs on is different.
    """
    result = func(*args)
    if inspect.isawaitable(result):
        result = await result
    return result


class LocalTestClient:
    """The part of ``fastapi.testclient.TestClient`` this suite uses.

    Every request is driven by httpx's ASGI transport in an event loop of the
    calling thread, so no request ever needs a wake-up from another thread and
    several threads may use the client at the same time.  The application
    lifespan is entered around each request: the application under test has no
    startup or shutdown handler, so this is the same work the stock client
    does once.
    """

    __test__ = False  # not a test case, despite the name

    def __init__(self, app: Any, base_url: str = "http://testserver",
                 raise_server_exceptions: bool = True, **_: Any) -> None:
        self.app = app
        self.base_url = base_url
        self._raise_server_exceptions = raise_server_exceptions

    # -- the context manager the tests open the client with ------------------
    def __enter__(self) -> "LocalTestClient":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    # -- the request surface -------------------------------------------------
    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        return asyncio.run(self._request(method, url, **kwargs))

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        # httpx renamed the flag in 0.27; take the name this version knows.
        flag = "raise_app_exceptions"
        if flag not in inspect.signature(httpx.ASGITransport.__init__).parameters:
            flag = "raise_server_exceptions"
        transport = httpx.ASGITransport(app=self.app,
                                        **{flag: self._raise_server_exceptions})
        async with self.app.router.lifespan_context(self.app):
            async with httpx.AsyncClient(transport=transport, base_url=self.base_url,
                                         follow_redirects=True) as client:
                return await client.request(method, url, **kwargs)

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("POST", url, **kwargs)

    def put(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("PUT", url, **kwargs)

    def patch(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("PATCH", url, **kwargs)

    def delete(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("DELETE", url, **kwargs)

    def head(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("HEAD", url, **kwargs)

    def options(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("OPTIONS", url, **kwargs)
