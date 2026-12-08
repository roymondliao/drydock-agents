import asyncio
import json
import tomllib

import pytest
from tasks_stdio import TASKS, mcp_stdio
from test_cli import PROMPT, RESPONSE
from test_worker_profiles import ENTER, run_init
from test_worker_profiles import profile_workers as profile_workers

FORM = {"elicitation": {"form": {}}}
TASKS_ONLY = {"extensions": {TASKS: {}}}
CONFIGURE = "configure_workers"
DISCOVER = "get_worker_selection"


async def call(mcp, name, *, caps=FORM, **params):
    return await mcp.request(
        "tools/call", {"name": name, "arguments": {}, **params}, capabilities=caps
    )


def structured(reply):
    return reply["result"]["structuredContent"]


def continuation(form, *, action="accept", names=None, key=None):
    response = {"action": action}
    if action == "accept":
        response["content"] = {"enabled_backends": names}
    return {
        "requestState": form["requestState"],
        "inputResponses": {key or next(iter(form["inputRequests"])): response},
    }


@pytest.fixture
def launch_log(fixture_env, monkeypatch):
    path = fixture_env / "launches.txt"
    monkeypatch.setenv("FIXTURE_LAUNCH_LOG", str(path))
    return path


@pytest.mark.asyncio
async def test_onboarding_round_trip_then_one_standard_dispatch(
    fixture_env,
    fixture_entry,
    account_profiles,
    worker_cli,
    launch_log,
):
    codex = fixture_env / "bin/codex"
    codex.write_text("#!/bin/sh\n[ \"$1\" = --version ] && echo 'codex 1.2.3'\n")
    codex.chmod(0o700)
    for profile in account_profiles.iterdir():
        profile.rmdir()
    account_profiles.rmdir()
    config = account_profiles / "config.toml"
    other_cwd = fixture_env / "other"
    other_cwd.mkdir()

    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        await mcp.request("server/discover", {})
        await mcp.request("tools/list", {})
        # Existing discovery keeps the wire array shape.
        listing = await call(mcp, "list_backends")
        assert [r["backend"] for r in structured(listing)["result"]] == [
            "codex",
            "claude",
            "agy",
        ]
        assert structured(await call(mcp, DISCOVER)) == {
            "selection_source": "unset",
            "enabled_backends": None,
            "available_backends": ["codex", "claude"],
        }
        async with mcp_stdio(fixture_entry, other_cwd) as second:
            assert (
                structured(await call(second, DISCOVER))["selection_source"] == "unset"
            )
            form = (await call(mcp, CONFIGURE))["result"]
            assert form["resultType"] == "input_required"
            assert "taskId" not in form
            form_request = form["inputRequests"]["worker-selection"]
            assert form_request["method"] == "elicitation/create"
            args = form_request["params"]
            assert args["mode"] == "form" and "OS account" in args["message"]
            assert args["requestedSchema"]["properties"]["enabled_backends"][
                "items"
            ] == {
                "anyOf": [
                    {"const": "codex", "title": "Codex"},
                    {"const": "claude", "title": "Claude Code"},
                ]
            }
            assert not (
                account_profiles.exists() or launch_log.exists() or mcp.other_messages
            )

            params = continuation(form, names=["claude", "codex"])
            assert (await call(second, CONFIGURE, **params))["error"]["code"] == -32602
            enabled = ["claude", "codex"]
            accepted = structured(await call(mcp, CONFIGURE, **params))
            assert accepted["status"] == "configured"
            assert accepted["enabled_backends"] == enabled
            inode = config.stat().st_ino
            assert structured(await call(mcp, CONFIGURE, **params)) == accepted
            assert config.stat().st_ino == inode
            assert tomllib.loads(config.read_text()) == {"enabled_backends": enabled}
            assert not (launch_log.exists() or (account_profiles / "claude").exists())
            assert (
                structured(await call(second, DISCOVER))["enabled_backends"] == enabled
            )
            assert structured(await call(second, CONFIGURE, caps={})) == accepted

        cli = worker_cli("backends", "--json")
        assert cli.returncode == 0
        assert {
            backend["backend"]
            for backend in json.loads(cli.stdout)
            if backend["enabled"]
        } == set(enabled)
        dispatch = {"name": "start", "arguments": {"task": PROMPT, "backend": "claude"}}
        refused = await mcp.request("tools/call", dispatch, capabilities=FORM)
        assert refused["error"]["code"] == -32021
        assert refused["error"]["data"]["requiredCapabilities"] == TASKS_ONLY
        assert not launch_log.exists()
        handle = await mcp.start(task=PROMPT, backend="claude")
        result = (await mcp.terminal(handle))["result"]["structuredContent"]
        assert result["response"]["answer"] == RESPONSE
        assert launch_log.read_text() == "started\n"

    async with mcp_stdio(fixture_entry, other_cwd) as restarted:
        assert (
            structured(await call(restarted, DISCOVER))["enabled_backends"] == enabled
        )
        assert structured(await call(restarted, CONFIGURE)) == accepted
        assert launch_log.read_text() == "started\n"


@pytest.mark.asyncio
async def test_per_request_capabilities_and_unanswered_form(
    fixture_env,
    fixture_entry,
    account_profiles,
    launch_log,
):
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        for caps in (TASKS_ONLY, {}, {"elicitation": {"url": {}}}):
            result = structured(await call(mcp, CONFIGURE, caps=caps))
            assert result["status"] == "form_unsupported"
            assert "dry-worker init" in result["message"]
        both = (await call(mcp, CONFIGURE, caps=FORM | TASKS_ONLY))["result"]
        assert both["resultType"] == "input_required" and "taskId" not in both
        form = (await call(mcp, CONFIGURE, caps={"elicitation": {}}))["result"]
        assert form["resultType"] == "input_required"
        reply = await call(
            mcp, CONFIGURE, caps=TASKS_ONLY, **continuation(form, names=["claude"])
        )
        assert structured(reply)["status"] == "form_unsupported"
        # End STDIO with the form still unanswered.
    assert not (launch_log.exists() or (account_profiles / "config.toml").exists())


@pytest.mark.asyncio
async def test_cancel_decline_and_invalid_selection_leave_account_untouched(
    fixture_env,
    fixture_entry,
    account_profiles,
    launch_log,
):
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        for action, names, key in (
            ("cancel", None, None),
            ("decline", None, None),
            ("accept", [], None),
            ("accept", ["codex"], None),
            ("accept", ["Claude Code"], None),
            ("accept", ["claude", "claude"], None),
            ("accept", ["claude"], "wrong-key"),
        ):
            form = (await call(mcp, CONFIGURE))["result"]
            result = structured(
                await call(
                    mcp,
                    CONFIGURE,
                    **continuation(form, action=action, names=names, key=key),
                )
            )
            assert result["status"] == (
                "invalid_response" if action == "accept" else action
            )
        response = continuation(form, names=["claude"])
        assert (
            structured(
                await call(mcp, CONFIGURE, inputResponses=response["inputResponses"])
            )["status"]
            == "invalid_response"
        )
        assert (
            structured(
                await call(mcp, CONFIGURE, requestState=response["requestState"])
            )["status"]
            == "invalid_response"
        )
        assert (
            await call(mcp, CONFIGURE, **(response | {"requestState": "tampered"}))
        )["error"]["code"] == -32602
    assert not (launch_log.exists() or (account_profiles / "config.toml").exists())


@pytest.mark.asyncio
async def test_path_is_rechecked_before_saving(
    fixture_env,
    fixture_entry,
    account_profiles,
    launch_log,
):
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        form = (await call(mcp, CONFIGURE))["result"]
        (fixture_env / "bin/claude").unlink()
        result = structured(
            await call(mcp, CONFIGURE, **continuation(form, names=["claude"]))
        )
        assert result["status"] == "no_candidates"
        assert "Install" in result["message"]
        assert structured(await call(mcp, CONFIGURE)) == result
    assert not (launch_log.exists() or (account_profiles / "config.toml").exists())


@pytest.mark.asyncio
async def test_cli_init_wins_while_mcp_waits(
    fixture_env,
    fixture_entry,
    profile_workers,
    launch_log,
):
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        form = (await call(mcp, CONFIGURE))["result"]
        code, output = await asyncio.to_thread(
            run_init,
            fixture_entry,
            fixture_env,
            ("Select workers to enable", b" " + ENTER),
        )
        assert code == 0, output
        config = profile_workers / "config.toml"
        assert tomllib.loads(config.read_text()) == {"enabled_backends": ["codex"]}
        inode = config.stat().st_ino
        reply = structured(
            await call(mcp, CONFIGURE, **continuation(form, names=["claude"]))
        )
        assert reply["status"] == "configured" and reply["enabled_backends"] == [
            "codex"
        ]
        assert config.stat().st_ino == inode and not launch_log.exists()


@pytest.mark.asyncio
async def test_concurrent_mcp_forms_keep_first_committed_selection(
    fixture_env, fixture_entry, profile_workers, launch_log
):
    async with (
        mcp_stdio(fixture_entry, fixture_env) as first,
        mcp_stdio(fixture_entry, fixture_env) as second,
    ):
        sessions = (first, second)
        forms = await asyncio.gather(*(call(mcp, CONFIGURE) for mcp in sessions))
        replies = await asyncio.gather(
            *(
                call(mcp, CONFIGURE, **continuation(form["result"], names=[name]))
                for mcp, form, name in zip(
                    sessions, forms, ("claude", "codex"), strict=True
                )
            )
        )
        results = [structured(reply) for reply in replies]
        assert all(result["status"] == "configured" for result in results)
        enabled = results[0]["enabled_backends"]
        assert enabled == results[1]["enabled_backends"]
        assert enabled in (["claude"], ["codex"])
        config = profile_workers / "config.toml"
        assert tomllib.loads(config.read_text()) == {"enabled_backends": enabled}
        assert not launch_log.exists()


@pytest.mark.asyncio
async def test_onboarding_preserves_worker_defaults(
    fixture_env, fixture_entry, account_profiles, launch_log
):
    path = account_profiles / "config.toml"
    path.write_text(
        '# Keep preferences\nbackends.claude.model = "vendor/preview"\n'
        'backends.codex.effort = "high"\n'
    )
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        form = (await call(mcp, CONFIGURE))["result"]
        result = structured(
            await call(mcp, CONFIGURE, **continuation(form, names=["claude"]))
        )
        assert result["enabled_backends"] == ["claude"]
    assert not launch_log.exists()
    assert tomllib.loads(path.read_text()) == {
        "enabled_backends": ["claude"],
        "backends": {
            "claude": {"model": "vendor/preview"},
            "codex": {"effort": "high"},
        },
    }


@pytest.mark.asyncio
async def test_direct_tasks_keep_manual_profile_and_resume_binding(
    fixture_env, fixture_entry, account_profiles, launch_log, monkeypatch
):
    monkeypatch.setenv("FIXTURE_SESSION_CONTINUATION", "1")
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        assert structured(await call(mcp, DISCOVER))["selection_source"] == "unset"
        started = await mcp.start(task=PROMPT, backend="claude")
        result = (await mcp.terminal(started))["result"]["structuredContent"]
        assert result["response"]["answer"] == RESPONSE
        binding = {key: result[key] for key in ("backend", "workspace", "session_id")}
        resumed = await mcp.call_task("resume", task="Follow-up", **binding)
        result = (await mcp.terminal(resumed))["result"]["structuredContent"]
        assert result["response"]["answer"] == PROMPT + "\n追問：Follow-up"
        assert {key: result[key] for key in binding} == binding
        assert launch_log.read_text() == "started\nstarted\n"
        assert not (account_profiles / "config.toml").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("override", "disk", "source", "enabled"),
    [
        ("", 'enabled_backends = ["claude"]', "env", []),
        ("claude", "broken = [", "env", ["claude"]),
        (None, "enabled_backends = []", "disk", []),
        (None, 'enabled_backends = ["unknown"]', None, None),
        ("unknown", 'enabled_backends = ["claude"]', None, None),
    ],
)
async def test_existing_selection_is_respected(
    fixture_env,
    fixture_entry,
    account_profiles,
    launch_log,
    monkeypatch,
    override,
    disk,
    source,
    enabled,
):
    if override is not None:
        monkeypatch.setenv("DRY_WORKER_BACKENDS", override)
    config = account_profiles / "config.toml"
    config.write_text(disk)
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        discovered = await call(mcp, DISCOVER)
        configured = await call(mcp, CONFIGURE)
        if source is None:
            for reply in (discovered, configured):
                assert reply["result"]["isError"]
                assert (
                    "backend_selection_invalid" in reply["result"]["content"][0]["text"]
                )
        else:
            assert structured(discovered)["selection_source"] == source
            assert structured(discovered)["enabled_backends"] == enabled
            assert structured(configured)["status"] == "configured"
            assert structured(configured)["enabled_backends"] == enabled
    assert config.read_text() == disk and not launch_log.exists()
