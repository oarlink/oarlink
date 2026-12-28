"""The MCP server for AI assistants (open point 13, 21 Dec 2026): read only, home network only, with
the key from Settings, off by default."""

import asyncio

from test_coach_page import rowed_session
from test_web import PIN, run

from oarlink import mcp_server
from oarlink.people import People


def test_only_the_home_network_and_only_the_key(tmp_path):
    for ok in (
        "192.168.2.10",
        "10.0.0.5",
        "172.16.1.1",
        "127.0.0.1",
        "::1",
        "fe80::1%eth0",
        "::ffff:192.168.1.4",
    ):
        assert mcp_server.from_home(ok), ok
    for bad in ("8.8.8.8", "2a00:1450::1", "", None, "not an address"):
        assert not mcp_server.from_home(bad), bad
    assert not mcp_server.has_key(tmp_path)
    key = mcp_server.new_key(tmp_path)
    assert mcp_server.has_key(tmp_path) and key not in (tmp_path / mcp_server.KEY_FILE).read_text()
    assert mcp_server.key_ok(tmp_path, f"Bearer {key}") and mcp_server.key_ok(tmp_path, f"bearer {key}")
    assert not mcp_server.key_ok(tmp_path, f"Basic {key}") and not mcp_server.key_ok(tmp_path, "Bearer x")
    newer = mcp_server.new_key(tmp_path)  # a new key stops the old one
    assert not mcp_server.key_ok(tmp_path, f"Bearer {key}") and mcp_server.key_ok(tmp_path, f"Bearer {newer}")


def call(server, method, params=None, mid=1):
    return asyncio.run(server.handle({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}))


def test_the_protocol_and_the_tools(tmp_path):
    session_id, _ = rowed_session(tmp_path)
    server = mcp_server.McpServer(tmp_path)
    init = call(server, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})["result"]
    assert init["protocolVersion"] == "2025-06-18" and init["capabilities"] == {
        "tools": {"listChanged": False}
    }
    assert (
        call(server, "initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"]
        == "2025-11-25"
    )
    assert asyncio.run(server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})) is None
    assert call(server, "ping")["result"] == {}
    tools = call(server, "tools/list")["result"]["tools"]
    assert {t["name"] for t in tools} == {
        "search_sessions", "get_session", "force_at_position", "curves_by_quarter", "weekly_trends"
    }  # fmt: skip
    assert all(t["annotations"]["readOnlyHint"] for t in tools)

    found = call(server, "tools/call", {"name": "search_sessions", "arguments": {}})["result"]
    assert not found.get("isError") and found["structuredContent"]["sessions"][0]["id"] == session_id
    one = call(server, "tools/call", {"name": "get_session", "arguments": {"session_id": session_id}})[
        "result"
    ]
    assert one["structuredContent"]["intervals"] and "rows" not in one["structuredContent"]
    at = call(
        server,
        "tools/call",
        {"name": "force_at_position", "arguments": {"session_id": session_id, "position_pct": 30}},
    )
    assert len(at["result"]["structuredContent"]["quarters_mean_n"]) == 4
    q = call(server, "tools/call", {"name": "curves_by_quarter", "arguments": {"session_id": session_id}})
    assert len(q["result"]["structuredContent"]["quarters"]) == 4
    weeks = call(server, "tools/call", {"name": "weekly_trends", "arguments": {"weeks": 4}})["result"]
    assert "by_week" in weeks["structuredContent"]

    # Mistakes come back as the tool's error, for the assistant to read; unknown things as protocol errors.
    bad = call(server, "tools/call", {"name": "get_session", "arguments": {"session_id": "../../etc"}})[
        "result"
    ]
    assert bad["isError"]
    bad = call(server, "tools/call", {"name": "search_sessions", "arguments": {"since": "yesterday"}})[
        "result"
    ]
    assert bad["isError"] and "YYYY-MM-DD" in bad["content"][0]["text"]
    assert call(server, "tools/call", {"name": "delete_everything"})["error"]["code"] == -32602
    assert call(server, "resources/list")["error"]["code"] == -32601
    assert asyncio.run(server.handle([{"jsonrpc": "2.0"}]))["error"]["code"] == -32600


def test_the_route_is_off_until_turned_on_and_needs_the_key(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    rowed_session(sessions)
    hello = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}

    async def off(client, origin):
        assert (await client.post("/mcp", json=hello)).status == 404

    run(off, tmp_path, sessions_dir=sessions)

    key = mcp_server.new_key(tmp_path)

    async def on(client, origin):
        assert (await client.post("/mcp", json=hello)).status == 401
        r = await client.post("/mcp", json=hello, headers={"Authorization": "Bearer wrong"})
        assert r.status == 401 and r.headers["WWW-Authenticate"].startswith("Bearer")
        auth = {"Authorization": f"Bearer {key}"}
        r = await client.post("/mcp", json=hello, headers=auth)  # no Origin: an MCP client, not a browser
        assert r.status == 200 and len((await r.json())["result"]["tools"]) == 5
        r = await client.post("/mcp", json=hello, headers={**auth, "Origin": "http://evil.example"})
        assert r.status == 403  # a web page elsewhere can't use it through the browser
        note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        assert (await client.post("/mcp", json=note, headers=auth)).status == 202
        assert (await client.get("/mcp", headers=auth)).status == 405
        # The key is made and shown only when logged in.
        h = {"Origin": origin}
        assert (await client.post("/api/mcp/key", json={}, headers=h)).status == 401
        assert (await client.post("/api/login", json={"pin": PIN}, headers=h)).status == 200
        state = await (await client.get("/api/mcp")).json()
        assert state["enabled"] and state["key_set"]
        made = await (await client.post("/api/mcp/key", json={}, headers=h)).json()
        assert made["key"].startswith("oarlink_")
        assert (await client.post("/mcp", json=hello, headers=auth)).status == 401  # the old key stopped

    run(on, tmp_path, sessions_dir=sessions, tweak=lambda s: setattr(s.mcp, "enabled", True))


def test_the_key_keeps_when_it_was_made_and_last_used_and_can_be_removed(tmp_path):
    assert mcp_server.key_info(tmp_path) == {"key_set": False, "created_at": None, "last_used_at": None}
    mcp_server.note_use(tmp_path, now=1000.0)  # no key: nothing to note
    mcp_server.new_key(tmp_path)
    info = mcp_server.key_info(tmp_path)
    assert info["key_set"] and info["created_at"] and info["last_used_at"] is None
    mcp_server.note_use(tmp_path, now=2_000_000_000.0)
    mcp_server.note_use(tmp_path, now=2_000_000_100.0)  # within 10 minutes: not written again
    assert mcp_server.key_info(tmp_path)["last_used_at"] == 2_000_000_000.0
    mcp_server.note_use(tmp_path, now=2_000_000_700.0)
    assert mcp_server.key_info(tmp_path)["last_used_at"] == 2_000_000_700.0
    assert "oarlink_" not in (tmp_path / mcp_server.KEY_FILE).read_text()
    mcp_server.remove_key(tmp_path)
    assert not mcp_server.key_info(tmp_path)["key_set"]
    mcp_server.remove_key(tmp_path)  # twice: fine


def test_the_page_shows_the_dates_and_removes_the_key(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    key = mcp_server.new_key(tmp_path)
    hello = {"jsonrpc": "2.0", "id": 1, "method": "ping"}

    async def scenario(client, origin):
        h = {"Origin": origin}
        assert (
            await client.post("/mcp", json=hello, headers={"Authorization": f"Bearer {key}"})
        ).status == 200
        assert (await client.post("/api/mcp/remove", json={}, headers=h)).status == 401
        assert (await client.post("/api/login", json={"pin": PIN}, headers=h)).status == 200
        state = await (await client.get("/api/mcp")).json()
        assert state["key_set"] and state["created_at"] and state["last_used_at"]
        assert (await client.post("/api/mcp/remove", json={}, headers=h)).status == 200
        assert not (await (await client.get("/api/mcp")).json())["key_set"]
        assert (
            await client.post("/mcp", json=hello, headers={"Authorization": f"Bearer {key}"})
        ).status == 401

    run(scenario, tmp_path, sessions_dir=sessions, tweak=lambda s: setattr(s.mcp, "enabled", True))


def test_everyone_has_a_key_for_their_own_sessions(tmp_path):
    """Until 28 Dec 2026 there was one key, for the first person's sessions only."""
    people = People(tmp_path / "state" / "sessions", tmp_path)
    two = people.add("Bo", own="Ann")
    for person in ("1", two):
        people.folder(person).mkdir(parents=True)
        people.secrets(person).mkdir(parents=True, exist_ok=True)
    rowed_session(people.folder(two))
    ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search_sessions"}}

    async def scenario(client, origin):
        h = {"Origin": origin}

        async def rows(key):
            r = await client.post("/mcp", json=ask, headers={"Authorization": f"Bearer {key}"})
            if r.status != 200:
                return r.status
            return len((await r.json())["result"]["structuredContent"]["sessions"])

        async def key_of(person):
            assert (await client.post("/api/people/choose", json={"person": person}, headers=h)).status == 200
            return (await (await client.post("/api/mcp/key", json={}, headers=h)).json())["key"]

        assert (await client.post("/api/login", json={"pin": PIN}, headers=h)).status == 200
        bo, ann = await key_of(two), await key_of("1")
        assert (await rows(bo), await rows(ann)) == (1, 0)  # whoever rows
        assert (await client.post("/api/mcp/remove", json={}, headers=h)).status == 200  # Ann's
        assert (await rows(bo), await rows(ann)) == (1, 401)
        assert (await client.post("/api/people/remove", json={"person": two}, headers=h)).status == 200
        assert await rows(bo) == 401  # who is removed takes their assistant along

    run(
        scenario, tmp_path, sessions_dir=people.base, people=people,
        tweak=lambda s: setattr(s.mcp, "enabled", True),
    )  # fmt: skip
