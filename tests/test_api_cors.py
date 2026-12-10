import asyncio

from aiohttp.test_utils import TestClient, TestServer

from api import create_app


def test_cors_allows_tauri_origin(tmp_path):
    async def scenario():
        client = TestClient(TestServer(create_app(None, tmp_path)))
        await client.start_server()
        try:
            response = await client.get("/api/ping", headers={"Origin": "http://tauri.localhost"})
            assert response.headers["Access-Control-Allow-Origin"] == "http://tauri.localhost"

            preflight = await client.options(
                "/api/config",
                headers={
                    "Origin": "http://localhost:1420",
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "content-type, x-su-token",
                },
            )
            assert preflight.status == 204
            assert preflight.headers["Access-Control-Allow-Origin"] == "http://localhost:1420"
            assert "X-SU-Token" in preflight.headers["Access-Control-Allow-Headers"]
        finally:
            await client.close()

    asyncio.run(scenario())


def test_cors_rejects_foreign_origin(tmp_path):
    async def scenario():
        client = TestClient(TestServer(create_app(None, tmp_path)))
        await client.start_server()
        try:
            response = await client.get("/api/ping", headers={"Origin": "http://evil.example"})
            assert "Access-Control-Allow-Origin" not in response.headers
        finally:
            await client.close()

    asyncio.run(scenario())


def test_token_is_required(tmp_path):
    async def scenario():
        client = TestClient(TestServer(create_app(None, tmp_path)))
        await client.start_server()
        try:
            response = await client.get("/api/status")
            assert response.status == 401
        finally:
            await client.close()

    asyncio.run(scenario())
