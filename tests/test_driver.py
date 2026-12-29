from http.cookies import SimpleCookie
import json
from typing import Any

from aiohttp import ClientSession, ClientWebSocketResponse, WSMessage, WSMsgType
import anyio
from nonebug import App
import pytest

from nonebot.adapters import Bot
from nonebot.dependencies import Dependent
from nonebot.drivers import (
    URL,
    ASGIMixin,
    Driver,
    HTTPClientMixin,
    HTTPServerSetup,
    Request,
    Response,
    Timeout,
    WebSocket,
    WebSocketClientMixin,
    WebSocketServerSetup,
)
from nonebot.drivers.aiohttp import Session as AiohttpSession
from nonebot.drivers.aiohttp import WebSocket as AiohttpWebSocket
from nonebot.exception import WebSocketClosed
from nonebot.params import Depends
from nonebot.utils import UNSET
from utils import FakeAdapter


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver", [pytest.param("nonebot.drivers.none:Driver", id="none")], indirect=True
)
async def test_lifespan(driver: Driver):
    adapter = FakeAdapter(driver)

    start_log = []
    ready_log = []
    shutdown_log = []

    @driver.on_startup
    async def _startup1():
        assert start_log == []
        start_log.append(1)

    @driver.on_startup
    async def _startup2():
        assert start_log == [1]
        start_log.append(2)

    @adapter.on_ready
    def _ready1():
        assert start_log == [1, 2]
        assert ready_log == []
        ready_log.append(1)

    @adapter.on_ready
    def _ready2():
        assert ready_log == [1]
        ready_log.append(2)

    @driver.on_shutdown
    async def _shutdown1():
        assert shutdown_log == [2]
        shutdown_log.append(1)

    @driver.on_shutdown
    async def _shutdown2():
        assert shutdown_log == []
        shutdown_log.append(2)

    async with driver._lifespan:
        assert start_log == [1, 2]
        assert ready_log == [1, 2]

    assert shutdown_log == [2, 1]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver", [pytest.param("nonebot.drivers.none:Driver", id="none")], indirect=True
)
async def test_lifespan_exception_group(driver: Driver):
    started = anyio.Event()

    async def background():
        started.set()
        try:
            await anyio.sleep_forever()
        finally:
            raise BaseExceptionGroup(
                "cleanup", [ValueError("cleanup failed"), BaseException("abort")]
            )

    with pytest.raises(BaseExceptionGroup) as exc_info:  # noqa: PT012
        async with driver._lifespan:
            driver.task_group.start_soon(background)
            await started.wait()

    assert exc_info.group_contains(BaseException, match="abort")
    assert not exc_info.group_contains(ValueError)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver",
    [
        pytest.param("nonebot.drivers.fastapi:Driver", id="fastapi"),
        pytest.param("nonebot.drivers.quart:Driver", id="quart"),
    ],
    indirect=True,
)
async def test_http_server(app: App, driver: Driver):
    assert isinstance(driver, ASGIMixin)

    async def _handle_http(request: Request) -> Response:
        assert request.content in (b"test", "test")
        return Response(200, content="test")

    http_setup = HTTPServerSetup(URL("/http_test"), "POST", "http_test", _handle_http)
    driver.setup_http_server(http_setup)

    async with app.test_server(driver.asgi) as ctx:
        client = ctx.get_client()
        response = await client.post("/http_test", data="test")
        assert response.status_code == 200
        assert response.text == "test"

    await anyio.sleep(1)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver",
    [
        pytest.param("nonebot.drivers.fastapi:Driver", id="fastapi"),
        pytest.param("nonebot.drivers.quart:Driver", id="quart"),
    ],
    indirect=True,
)
async def test_websocket_server(app: App, driver: Driver):
    assert isinstance(driver, ASGIMixin)

    async def _handle_ws(ws: WebSocket) -> None:
        await ws.accept()
        data = await ws.receive()
        assert data == "ping"
        await ws.send("pong")

        data = await ws.receive()
        assert data == b"ping"
        await ws.send(b"pong")

        data = await ws.receive_text()
        assert data == "ping"
        await ws.send("pong")

        data = await ws.receive_bytes()
        assert data == b"ping"
        await ws.send(b"pong")

        with pytest.raises(WebSocketClosed, match=r"code=1000"):
            await ws.receive()

    ws_setup = WebSocketServerSetup(URL("/ws_test"), "ws_test", _handle_ws)
    driver.setup_websocket_server(ws_setup)

    async with app.test_server(driver.asgi) as ctx:
        client = ctx.get_client()

        async with client.websocket_connect("/ws_test") as ws:
            await ws.send_text("ping")
            assert await ws.receive_text() == "pong"
            await ws.send_bytes(b"ping")
            assert await ws.receive_bytes() == b"pong"

            await ws.send_text("ping")
            assert await ws.receive_text() == "pong"

            await ws.send_bytes(b"ping")
            assert await ws.receive_bytes() == b"pong"

            await ws.close(code=1000)

    await anyio.sleep(1)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver",
    [
        pytest.param("nonebot.drivers.fastapi:Driver", id="fastapi"),
        pytest.param("nonebot.drivers.quart:Driver", id="quart"),
    ],
    indirect=True,
)
async def test_cross_context(app: App, driver: Driver):
    assert isinstance(driver, ASGIMixin)

    ws: WebSocket | None = None
    ws_ready = anyio.Event()
    ws_should_close = anyio.Event()

    # create a background task before the ws connection established
    async def background_task():
        try:
            await ws_ready.wait()
            assert ws is not None

            await ws.send("ping")
            data = await ws.receive()
            assert data == "pong"
        finally:
            ws_should_close.set()

    async def _handle_ws(websocket: WebSocket) -> None:
        nonlocal ws
        await websocket.accept()
        ws = websocket
        ws_ready.set()

        await ws_should_close.wait()
        await websocket.close()

    ws_setup = WebSocketServerSetup(URL("/ws_test"), "ws_test", _handle_ws)
    driver.setup_websocket_server(ws_setup)

    async with anyio.create_task_group() as tg, app.test_server(driver.asgi) as ctx:
        tg.start_soon(background_task)

        client = ctx.get_client()

        async with client.websocket_connect("/ws_test") as websocket:
            try:
                data = await websocket.receive_text()
                assert data == "ping"
                await websocket.send_text("pong")
            except Exception as e:
                if not e.args or "websocket.close" not in str(e.args[0]):
                    raise

    await anyio.sleep(1)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver",
    [
        pytest.param("nonebot.drivers.httpx:Driver", id="httpx"),
        pytest.param("nonebot.drivers.httpx2:Driver", id="httpx2"),
        pytest.param("nonebot.drivers.aiohttp:Driver", id="aiohttp"),
    ],
    indirect=True,
)
async def test_http_client(driver: Driver, server_url: URL):
    assert isinstance(driver, HTTPClientMixin)

    # simple post with query, headers, cookies and content
    request = Request(
        "POST",
        server_url,
        params={"param": "test"},
        headers={"X-Test": "test"},
        cookies={"session": "test"},
        content="test",
        timeout=Timeout(total=4, connect=2, read=2),
    )
    response = await driver.request(request)
    assert server_url.host is not None
    request_raw_url = Request(
        "POST",
        (
            server_url.scheme.encode("ascii"),
            server_url.host.encode("ascii"),
            server_url.port,
            server_url.path.encode("ascii"),
        ),
        params={"param": "test"},
        headers={"X-Test": "test"},
        cookies={"session": "test"},
        content="test",
        timeout=Timeout(total=4, connect=2, read=2),
    )
    assert request.url == request_raw_url.url, (
        "request.url should be equal to request_raw_url.url"
    )
    assert response.status_code == 200
    assert response.content
    data = json.loads(response.content)
    assert data["method"] == "POST"
    assert data["args"] == {"param": "test"}
    assert data["headers"].get("X-Test") == "test"
    assert data["headers"].get("Cookie") == "session=test"
    assert data["data"] == "test"

    # post with data body
    request = Request("POST", server_url, data={"form": "test"})
    response = await driver.request(request)
    assert response.status_code == 200
    assert response.content
    data = json.loads(response.content)
    assert data["method"] == "POST"
    assert data["form"] == {"form": "test"}

    # post with json body
    request = Request("POST", server_url, json={"json": "test"})
    response = await driver.request(request)
    assert response.status_code == 200
    assert response.content
    data = json.loads(response.content)
    assert data["method"] == "POST"
    assert data["json"] == {"json": "test"}

    # post with files and form data
    request = Request(
        "POST",
        server_url,
        data={"form": "test"},
        files=[
            ("test1", b"test"),
            ("test2", ("test.txt", b"test")),
            ("test3", ("test.txt", b"test", "text/plain")),
        ],
    )
    response = await driver.request(request)
    assert response.status_code == 200
    assert response.content
    data = json.loads(response.content)
    assert data["method"] == "POST"
    assert data["form"] == {"form": "test"}
    assert data["files"] == {
        "test1": "test",
        "test2": "test",
        "test3": "test",
    }, "file parsing error"

    # post stream request with query, headers, cookies and content
    request = Request(
        "POST",
        server_url,
        params={"param": "stream"},
        headers={"X-Test": "stream"},
        cookies={"session": "stream"},
        content="stream_test" * 1024,
        timeout=Timeout(total=4, connect=2, read=2),
    )
    chunks = []
    async for resp in driver.stream_request(request, chunk_size=4):
        assert resp.status_code == 200
        assert resp.content
        chunks.append(resp.content)
    assert all(len(chunk) == 4 for chunk in chunks[:-1])
    data = json.loads(b"".join(chunks))
    assert data["method"] == "POST"
    assert data["args"] == {"param": "stream"}
    assert data["headers"].get("X-Test") == "stream"
    assert data["headers"].get("Cookie") == "session=stream"
    assert data["data"] == "stream_test" * 1024

    # post stream request with data body
    request = Request("POST", server_url, data={"form": "test"})
    chunks = []
    async for resp in driver.stream_request(request, chunk_size=4):
        assert resp.status_code == 200
        assert resp.content
        chunks.append(resp.content)
    assert all(len(chunk) == 4 for chunk in chunks[:-1])
    data = json.loads(b"".join(chunks))
    assert data["method"] == "POST"
    assert data["form"] == {"form": "test"}

    # post stream request with json body
    request = Request("POST", server_url, json={"json": "test"})
    chunks = []
    async for resp in driver.stream_request(request, chunk_size=4):
        assert resp.status_code == 200
        assert resp.content
        chunks.append(resp.content)
    assert all(len(chunk) == 4 for chunk in chunks[:-1])
    data = json.loads(b"".join(chunks))
    assert data["method"] == "POST"
    assert data["json"] == {"json": "test"}

    # post stream request with files and form data
    request = Request(
        "POST",
        server_url,
        data={"form": "test"},
        files=[
            ("test1", b"test"),
            ("test2", ("test.txt", b"test")),
            ("test3", ("test.txt", b"test", "text/plain")),
        ],
    )
    chunks = []
    async for resp in driver.stream_request(request, chunk_size=4):
        assert resp.status_code == 200
        assert resp.content
        chunks.append(resp.content)
    assert all(len(chunk) == 4 for chunk in chunks[:-1])
    data = json.loads(b"".join(chunks))
    assert data["method"] == "POST"
    assert data["form"] == {"form": "test"}
    assert data["files"] == {
        "test1": "test",
        "test2": "test",
        "test3": "test",
    }, "file parsing error"

    await anyio.sleep(1)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver",
    [
        pytest.param("nonebot.drivers.httpx:Driver", id="httpx"),
        pytest.param("nonebot.drivers.httpx2:Driver", id="httpx2"),
        pytest.param("nonebot.drivers.aiohttp:Driver", id="aiohttp"),
    ],
    indirect=True,
)
async def test_http_client_redirects(driver: Driver, server_url: URL):
    assert isinstance(driver, HTTPClientMixin)

    redirect_url = server_url.join(URL("/redirect"))

    # follow redirects by default
    request = Request("GET", redirect_url)
    assert request.auto_redirects is UNSET
    response = await driver.request(request)
    assert response.status_code == 200
    assert response.content
    data = json.loads(response.content)
    assert data["method"] == "GET"
    assert URL(data["url"]).path == "/"

    # disable auto redirects
    request = Request("GET", redirect_url, auto_redirects=False)
    assert request.auto_redirects is False
    response = await driver.request(request)
    assert response.status_code == 302
    assert response.headers["Location"] == "/"
    assert response.content == b"redirecting"

    # stream request following redirects
    request = Request("GET", redirect_url)
    chunks = []
    async for resp in driver.stream_request(request, chunk_size=4):
        assert resp.status_code == 200
        assert resp.content
        chunks.append(resp.content)
    data = json.loads(b"".join(chunks))
    assert data["method"] == "GET"
    assert URL(data["url"]).path == "/"

    # stream request without auto redirects
    request = Request("GET", redirect_url, auto_redirects=False)
    chunks = []
    async for resp in driver.stream_request(request, chunk_size=4):
        assert resp.status_code == 302
        assert resp.content
        chunks.append(resp.content)
    assert b"".join(chunks) == b"redirecting"

    await anyio.sleep(1)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver",
    [
        pytest.param("nonebot.drivers.httpx:Driver", id="httpx"),
        pytest.param("nonebot.drivers.httpx2:Driver", id="httpx2"),
        pytest.param("nonebot.drivers.aiohttp:Driver", id="aiohttp"),
    ],
    indirect=True,
)
async def test_http_client_session(driver: Driver, server_url: URL):
    assert isinstance(driver, HTTPClientMixin)

    session = driver.get_session(
        params={"session": "test"},
        headers={"X-Session": "test"},
        cookies={"session": "test"},
    )
    request = Request("GET", server_url)
    with pytest.raises(RuntimeError):
        await session.request(request)

    with pytest.raises(RuntimeError):  # noqa: PT012
        async with session:
            async with session:
                ...

    async with session as session:
        # simple post with query, headers, cookies and content
        request = Request(
            "POST",
            server_url,
            params={"param": "test"},
            headers={"X-Test": "test"},
            cookies={"cookie": "test"},
            content="test",
            timeout=Timeout(total=4, connect=2, read=2),
        )
        response = await session.request(request)
        assert response.status_code == 200
        assert response.content
        data = json.loads(response.content)
        assert data["method"] == "POST"
        assert data["args"] == {"session": "test", "param": "test"}
        assert data["headers"].get("X-Session") == "test"
        assert data["headers"].get("X-Test") == "test"
        assert {
            key: cookie.value
            for key, cookie in SimpleCookie(data["headers"].get("Cookie")).items()
        } == {
            "session": "test",
            "cookie": "test",
        }
        assert data["data"] == "test"

        # post with data body
        request = Request("POST", server_url, data={"form": "test"})
        response = await session.request(request)
        assert response.status_code == 200
        assert response.content
        data = json.loads(response.content)
        assert data["method"] == "POST"
        assert data["args"] == {"session": "test"}
        assert data["headers"].get("X-Session") == "test"
        assert {
            key: cookie.value
            for key, cookie in SimpleCookie(data["headers"].get("Cookie")).items()
        } == {"session": "test"}
        assert data["form"] == {"form": "test"}

        # post with json body
        request = Request("POST", server_url, json={"json": "test"})
        response = await session.request(request)
        assert response.status_code == 200
        assert response.content
        data = json.loads(response.content)
        assert data["method"] == "POST"
        assert data["args"] == {"session": "test"}
        assert data["headers"].get("X-Session") == "test"
        assert {
            key: cookie.value
            for key, cookie in SimpleCookie(data["headers"].get("Cookie")).items()
        } == {"session": "test"}
        assert data["json"] == {"json": "test"}

        # post with files and form data
        request = Request(
            "POST",
            server_url,
            data={"form": "test"},
            files=[
                ("test1", b"test"),
                ("test2", ("test.txt", b"test")),
                ("test3", ("test.txt", b"test", "text/plain")),
            ],
        )
        response = await session.request(request)
        assert response.status_code == 200
        assert response.content
        data = json.loads(response.content)
        assert data["method"] == "POST"
        assert data["args"] == {"session": "test"}
        assert data["headers"].get("X-Session") == "test"
        assert {
            key: cookie.value
            for key, cookie in SimpleCookie(data["headers"].get("Cookie")).items()
        } == {"session": "test"}
        assert data["form"] == {"form": "test"}
        assert data["files"] == {
            "test1": "test",
            "test2": "test",
            "test3": "test",
        }, "file parsing error"

        # post stream request with query, headers, cookies and content
        request = Request(
            "POST",
            server_url,
            params={"param": "stream"},
            headers={"X-Test": "stream"},
            cookies={"cookie": "stream"},
            content="stream_test" * 1024,
            timeout=Timeout(total=4, connect=2, read=2),
        )
        chunks = []
        async for resp in session.stream_request(request, chunk_size=4):
            assert resp.status_code == 200
            assert resp.content
            chunks.append(resp.content)
        assert all(len(chunk) == 4 for chunk in chunks[:-1])
        data = json.loads(b"".join(chunks))
        assert data["method"] == "POST"
        assert data["args"] == {"session": "test", "param": "stream"}
        assert data["headers"].get("X-Session") == "test"
        assert data["headers"].get("X-Test") == "stream"
        assert {
            key: cookie.value
            for key, cookie in SimpleCookie(data["headers"].get("Cookie")).items()
        } == {"session": "test", "cookie": "stream"}
        assert data["data"] == "stream_test" * 1024

        # post stream request with data body
        request = Request("POST", server_url, data={"form": "test"})
        chunks = []
        async for resp in session.stream_request(request, chunk_size=4):
            assert resp.status_code == 200
            assert resp.content
            chunks.append(resp.content)
        assert all(len(chunk) == 4 for chunk in chunks[:-1])
        data = json.loads(b"".join(chunks))
        assert data["method"] == "POST"
        assert data["args"] == {"session": "test"}
        assert data["headers"].get("X-Session") == "test"
        assert {
            key: cookie.value
            for key, cookie in SimpleCookie(data["headers"].get("Cookie")).items()
        } == {"session": "test"}
        assert data["form"] == {"form": "test"}

        # post stream request with json body
        request = Request("POST", server_url, json={"json": "test"})
        chunks = []
        async for resp in session.stream_request(request, chunk_size=4):
            assert resp.status_code == 200
            assert resp.content
            chunks.append(resp.content)
        assert all(len(chunk) == 4 for chunk in chunks[:-1])
        data = json.loads(b"".join(chunks))
        assert data["method"] == "POST"
        assert data["args"] == {"session": "test"}
        assert data["headers"].get("X-Session") == "test"
        assert {
            key: cookie.value
            for key, cookie in SimpleCookie(data["headers"].get("Cookie")).items()
        } == {"session": "test"}
        assert data["json"] == {"json": "test"}

        # post stream request with files and form data
        request = Request(
            "POST",
            server_url,
            data={"form": "test"},
            files=[
                ("test1", b"test"),
                ("test2", ("test.txt", b"test")),
                ("test3", ("test.txt", b"test", "text/plain")),
            ],
        )
        chunks = []
        async for resp in session.stream_request(request, chunk_size=4):
            assert resp.status_code == 200
            assert resp.content
            chunks.append(resp.content)
        assert all(len(chunk) == 4 for chunk in chunks[:-1])
        data = json.loads(b"".join(chunks))
        assert data["method"] == "POST"
        assert data["args"] == {"session": "test"}
        assert data["headers"].get("X-Session") == "test"
        assert {
            key: cookie.value
            for key, cookie in SimpleCookie(data["headers"].get("Cookie")).items()
        } == {"session": "test"}
        assert data["form"] == {"form": "test"}
        assert data["files"] == {
            "test1": "test",
            "test2": "test",
            "test3": "test",
        }, "file parsing error"

    await anyio.sleep(1)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver",
    [
        pytest.param("nonebot.drivers.httpx:Driver", id="httpx"),
        pytest.param("nonebot.drivers.httpx2:Driver", id="httpx2"),
        pytest.param("nonebot.drivers.aiohttp:Driver", id="aiohttp"),
    ],
    indirect=True,
)
async def test_http_client_session_redirects(driver: Driver, server_url: URL):
    assert isinstance(driver, HTTPClientMixin)

    redirect_url = server_url.join(URL("/redirect"))

    session = driver.get_session()
    async with session:
        # follow redirects by default
        request = Request("GET", redirect_url)
        assert request.auto_redirects is UNSET
        response = await session.request(request)
        assert response.status_code == 200
        assert response.content
        data = json.loads(response.content)
        assert data["method"] == "GET"
        assert URL(data["url"]).path == "/"

        # disable auto redirects
        request = Request("GET", redirect_url, auto_redirects=False)
        assert request.auto_redirects is False
        response = await session.request(request)
        assert response.status_code == 302
        assert response.headers["Location"] == "/"
        assert response.content == b"redirecting"

        # stream request following redirects
        request = Request("GET", redirect_url)
        chunks = []
        async for resp in session.stream_request(request, chunk_size=4):
            assert resp.status_code == 200
            assert resp.content
            chunks.append(resp.content)
        data = json.loads(b"".join(chunks))
        assert data["method"] == "GET"
        assert URL(data["url"]).path == "/"

        # stream request without auto redirects
        request = Request("GET", redirect_url, auto_redirects=False)
        chunks = []
        async for resp in session.stream_request(request, chunk_size=4):
            assert resp.status_code == 302
            assert resp.content
            chunks.append(resp.content)
        assert b"".join(chunks) == b"redirecting"

    await anyio.sleep(1)


@pytest.mark.anyio
async def test_aiohttp_stream_request_skip_empty_chunk() -> None:
    class _FakeContent:
        async def iter_chunked(self, _: int):
            for chunk in (b"ab", b"", b"cd", b"e"):
                yield chunk

    class _FakeResponse:
        def __init__(self) -> None:
            self.status = 200
            self.headers = {"x-test": "1"}
            self.content = _FakeContent()

    class _FakeRequestContext:
        async def __aenter__(self) -> _FakeResponse:
            return _FakeResponse()

        async def __aexit__(self, *args: object) -> bool:
            return False

    class _FakeClient:
        def request(self, *args: object, **kwargs: object) -> _FakeRequestContext:
            return _FakeRequestContext()

    session = AiohttpSession()
    session._client = _FakeClient()  # type: ignore[assignment]

    chunks = []
    async for resp in session.stream_request(
        Request("GET", "https://example.com"), chunk_size=2
    ):
        assert resp.status_code == 200
        assert resp.content
        chunks.append(resp.content)

    assert chunks == [b"ab", b"cd", b"e"]
    assert b"".join(chunks) == b"abcde"
    assert all(len(chunk) == 2 for chunk in chunks[:-1])


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver",
    [
        pytest.param("nonebot.drivers.websockets:Driver", id="websockets"),
        pytest.param("nonebot.drivers.aiohttp:Driver", id="aiohttp"),
    ],
    indirect=True,
)
async def test_websocket_client(driver: Driver, server_url: URL):
    assert isinstance(driver, WebSocketClientMixin)

    request = Request("GET", server_url.with_scheme("ws"))
    async with driver.websocket(request) as ws:
        await ws.send("test")
        assert await ws.receive() == "test"

        await ws.send(b"test")
        assert await ws.receive() == b"test"

        await ws.send_text("test")
        assert await ws.receive_text() == "test"

        await ws.send_bytes(b"test")
        assert await ws.receive_bytes() == b"test"

        await ws.send("quit")
        with pytest.raises(WebSocketClosed, match=r"code=1000"):
            await ws.receive()

    await anyio.sleep(1)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver",
    [
        pytest.param("nonebot.drivers.websockets:Driver", id="websockets"),
        pytest.param("nonebot.drivers.aiohttp:Driver", id="aiohttp"),
    ],
    indirect=True,
)
async def test_websocket_client_cookies(driver: Driver, server_url: URL):
    """WebSocket handshake carries both the headers and the cookies of the request."""
    assert isinstance(driver, WebSocketClientMixin)

    request = Request(
        "GET",
        server_url.with_scheme("ws"),
        headers={"X-Test": "test"},
        cookies={"session": "test"},
    )
    async with driver.websocket(request) as ws:
        await ws.send("headers")
        headers = json.loads(await ws.receive_text())
        assert headers.get("X-Test") == "test"
        assert headers.get("Cookie") == "session=test"

        await ws.send("quit")
        with pytest.raises(WebSocketClosed):
            await ws.receive()

    await anyio.sleep(1)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("msg_type"),
    [
        pytest.param("CLOSE", id="aiohttp-close"),
        pytest.param("CLOSING", id="aiohttp-closing"),
        pytest.param("CLOSED", id="aiohttp-closed"),
    ],
)
async def test_aiohttp_websocket_close_frame(msg_type: str) -> None:
    class DummyWS(ClientWebSocketResponse):
        def __init__(self) -> None:
            pass

        @property
        def close_code(self) -> None:
            return None

        @property
        def closed(self) -> bool:
            return True

        async def receive(self, timeout: float | None = None) -> WSMessage:  # noqa: ASYNC109
            return WSMessage(type=WSMsgType[msg_type], data=None, extra=None)

    async with ClientSession() as session:
        ws = AiohttpWebSocket(
            request=Request("GET", "ws://example.com"),
            session=session,
            websocket=DummyWS(),
        )

        with pytest.raises(WebSocketClosed, match=r"code=1006"):
            await ws.receive()


def test_timeout_unset_vs_none():
    # default: all fields are UNSET
    t = Timeout()
    assert t.total is UNSET
    assert t.connect is UNSET
    assert t.read is UNSET
    assert t.close is UNSET

    # explicitly set to None
    t = Timeout(close=None)
    assert t.close is None
    assert t.close is not UNSET

    # explicitly set to a value
    t = Timeout(total=5.0, close=None)
    assert t.total == 5.0
    assert t.close is None
    assert t.connect is UNSET
    assert t.read is UNSET


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver",
    [
        pytest.param("nonebot.drivers.httpx:Driver", id="httpx"),
        pytest.param("nonebot.drivers.httpx2:Driver", id="httpx2"),
        pytest.param("nonebot.drivers.aiohttp:Driver", id="aiohttp"),
    ],
    indirect=True,
)
async def test_http_client_timeout(driver: Driver, server_url: URL):
    """HTTP requests work with fully unset, partial, and None timeout fields."""
    assert isinstance(driver, HTTPClientMixin)

    # timeout not set, default timeout should apply
    request = Request("POST", server_url, content="test")
    response = await driver.request(request)
    assert response.status_code == 200
    async for resp in driver.stream_request(request, chunk_size=1024):
        assert resp.status_code == 200

    # timeout is float or none
    request = Request("POST", server_url, content="test", timeout=10.0)
    response = await driver.request(request)
    assert response.status_code == 200
    async for resp in driver.stream_request(request, chunk_size=1024):
        assert resp.status_code == 200

    # all fields unset, default timeout should apply
    request = Request("POST", server_url, content="test", timeout=Timeout())
    response = await driver.request(request)
    assert response.status_code == 200
    async for resp in driver.stream_request(request, chunk_size=1024):
        assert resp.status_code == 200

    # only total set
    request = Request("POST", server_url, content="test", timeout=Timeout(total=10.0))
    response = await driver.request(request)
    assert response.status_code == 200
    async for resp in driver.stream_request(request, chunk_size=1024):
        assert resp.status_code == 200

    # explicit None (no timeout)
    request = Request(
        "POST",
        server_url,
        content="test",
        timeout=Timeout(total=None, connect=None, read=None),
    )
    response = await driver.request(request)
    assert response.status_code == 200
    async for resp in driver.stream_request(request, chunk_size=1024):
        assert resp.status_code == 200

    # session with timeout not set
    session = driver.get_session()
    async with session:
        request = Request("POST", server_url, content="test")
        response = await session.request(request)
        assert response.status_code == 200

    # session with float or none timeout
    session = driver.get_session(timeout=10.0)
    async with session:
        request = Request("POST", server_url, content="test")
        response = await session.request(request)
        assert response.status_code == 200

    # session with fully unset timeout
    session = driver.get_session(timeout=Timeout())
    async with session:
        request = Request("POST", server_url, content="test")
        response = await session.request(request)
        assert response.status_code == 200

    # session with timeout
    session = driver.get_session(timeout=Timeout(total=10.0, connect=5.0, read=5.0))
    async with session:
        request = Request("POST", server_url, content="test")
        response = await session.request(request)
        assert response.status_code == 200

    # session with timeout override
    session = driver.get_session(timeout=Timeout(total=10.0))
    async with session:
        request = Request(
            "POST", server_url, content="test", timeout=Timeout(total=20.0)
        )
        response = await session.request(request)
        assert response.status_code == 200

    # session with timeout float override
    session = driver.get_session(timeout=Timeout(total=10.0))
    async with session:
        request = Request("POST", server_url, content="test", timeout=20.0)
        response = await session.request(request)
        assert response.status_code == 200


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver",
    [
        pytest.param("nonebot.drivers.websockets:Driver", id="websockets"),
        pytest.param("nonebot.drivers.aiohttp:Driver", id="aiohttp"),
    ],
    indirect=True,
)
async def test_websocket_client_timeout(driver: Driver, server_url: URL):
    """WebSocket connections work with fully unset, partial, and None timeout fields."""
    assert isinstance(driver, WebSocketClientMixin)

    ws_url = server_url.with_scheme("ws")

    # timeout not set, default timeout should apply
    request = Request("GET", ws_url)
    async with driver.websocket(request) as ws:
        await ws.send("quit")
        with pytest.raises(WebSocketClosed):
            await ws.receive()

    await anyio.sleep(1)

    # timeout is float or none
    request = Request("GET", ws_url, timeout=10.0)
    async with driver.websocket(request) as ws:
        await ws.send("quit")
        with pytest.raises(WebSocketClosed):
            await ws.receive()

    await anyio.sleep(1)

    # all fields unset, default timeout should apply
    request = Request("GET", ws_url, timeout=Timeout())
    async with driver.websocket(request) as ws:
        await ws.send("quit")
        with pytest.raises(WebSocketClosed):
            await ws.receive()

    await anyio.sleep(1)

    # close explicitly set to None (no close timeout)
    request = Request("GET", ws_url, timeout=Timeout(close=None))
    async with driver.websocket(request) as ws:
        await ws.send("quit")
        with pytest.raises(WebSocketClosed):
            await ws.receive()

    await anyio.sleep(1)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver",
    [
        pytest.param("nonebot.drivers.websockets:Driver", id="websockets"),
        pytest.param("nonebot.drivers.aiohttp:Driver", id="aiohttp"),
    ],
    indirect=True,
)
async def test_websocket_client_ping_timeout(driver: Driver, server_url: URL):
    """WebSocket connections work with different ping_timeout settings."""
    assert isinstance(driver, WebSocketClientMixin)

    ws_url = server_url.with_scheme("ws")

    # ping timeout not set (UNSET), falls back to DEFAULT_TIMEOUT.ping
    request = Request("GET", ws_url, timeout=Timeout())
    async with driver.websocket(request) as ws:
        await ws.send("quit")
        with pytest.raises(WebSocketClosed):
            await ws.receive()

    await anyio.sleep(1)

    # ping timeout explicitly set to None (disable ping timeout)
    request = Request("GET", ws_url, timeout=Timeout(ping=None))
    async with driver.websocket(request) as ws:
        await ws.send("quit")
        with pytest.raises(WebSocketClosed):
            await ws.receive()

    await anyio.sleep(1)

    # ping timeout set to a float value
    request = Request("GET", ws_url, timeout=Timeout(ping=20.0))
    async with driver.websocket(request) as ws:
        await ws.send("quit")
        with pytest.raises(WebSocketClosed):
            await ws.receive()

    await anyio.sleep(1)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "driver",
    [
        pytest.param("nonebot.drivers.websockets:Driver", id="websockets"),
        pytest.param("nonebot.drivers.aiohttp:Driver", id="aiohttp"),
    ],
    indirect=True,
)
async def test_websocket_client_ping_interval(driver: Driver, server_url: URL):
    """WebSocket connections work with different ping_interval settings."""
    assert isinstance(driver, WebSocketClientMixin)

    ws_url = server_url.with_scheme("ws")

    # ping_interval not set (UNSET), default behavior
    request = Request("GET", ws_url)
    async with driver.websocket(request) as ws:
        await ws.send("quit")
        with pytest.raises(WebSocketClosed):
            await ws.receive()

    await anyio.sleep(1)

    # ping_interval explicitly set to None (disable ping)
    request = Request("GET", ws_url, ping_interval=None)
    async with driver.websocket(request) as ws:
        await ws.send("quit")
        with pytest.raises(WebSocketClosed):
            await ws.receive()

    await anyio.sleep(1)

    # ping_interval set to a float value
    request = Request("GET", ws_url, ping_interval=20.0)
    async with driver.websocket(request) as ws:
        await ws.send("quit")
        with pytest.raises(WebSocketClosed):
            await ws.receive()

    await anyio.sleep(1)


@pytest.mark.parametrize(
    ("driver", "driver_type"),
    [
        pytest.param(
            "nonebot.drivers.fastapi:Driver+nonebot.drivers.aiohttp:Mixin",
            "fastapi+aiohttp",
            id="fastapi+aiohttp",
        ),
        pytest.param(
            "~httpx:Driver+~websockets",
            "none+httpx+websockets",
            id="httpx+websockets",
        ),
    ],
    indirect=["driver"],
)
def test_combine_driver(driver: Driver, driver_type: str):
    assert driver.type == driver_type


@pytest.mark.anyio
async def test_bot_connect_hook(app: App, driver: Driver):
    with pytest.MonkeyPatch.context() as m:
        conn_hooks: set[Dependent[Any]] = set()
        disconn_hooks: set[Dependent[Any]] = set()
        m.setattr(Driver, "_bot_connection_hook", conn_hooks)
        m.setattr(Driver, "_bot_disconnection_hook", disconn_hooks)

        conn_should_be_called = False
        disconn_should_be_called = False
        dependency_should_be_run = False
        dependency_should_be_cleaned = False

        async def dependency():
            nonlocal dependency_should_be_run, dependency_should_be_cleaned
            dependency_should_be_run = True
            try:
                yield 1
            finally:
                dependency_should_be_cleaned = True

        @driver.on_bot_connect
        async def conn_hook(foo: Bot, dep: int = Depends(dependency), default: int = 1):
            nonlocal conn_should_be_called

            if foo is not bot:
                pytest.fail("on_bot_connect hook called with wrong bot")
            if dep != 1:
                pytest.fail("on_bot_connect hook called with wrong dependency")
            if default != 1:
                pytest.fail("on_bot_connect hook called with wrong default value")

            conn_should_be_called = True

        @driver.on_bot_disconnect
        async def disconn_hook(
            foo: Bot, dep: int = Depends(dependency), default: int = 1
        ):
            nonlocal disconn_should_be_called

            if foo is not bot:
                pytest.fail("on_bot_disconnect hook called with wrong bot")
            if dep != 1:
                pytest.fail("on_bot_connect hook called with wrong dependency")
            if default != 1:
                pytest.fail("on_bot_connect hook called with wrong default value")

            disconn_should_be_called = True

        if conn_hook not in {hook.call for hook in conn_hooks}:  # type: ignore
            pytest.fail("on_bot_connect hook not registered")
        if disconn_hook not in {hook.call for hook in disconn_hooks}:  # type: ignore
            pytest.fail("on_bot_disconnect hook not registered")

        async with app.test_api() as ctx:
            bot = ctx.create_bot()

        await anyio.sleep(1)

        if not conn_should_be_called:
            pytest.fail("on_bot_connect hook not called")
        if not disconn_should_be_called:
            pytest.fail("on_bot_disconnect hook not called")
        if not dependency_should_be_run:
            pytest.fail("dependency not run")
        if not dependency_should_be_cleaned:
            pytest.fail("dependency not cleaned")
