import base64
import hashlib
import json
import os
import shutil
import subprocess
from importlib.metadata import Distribution
from pathlib import Path

import pytest
from tasks_stdio import TASKS, mcp_stdio

from drydock_agents.interfaces import dispatch_skill

SOURCE = (
    Path(__file__).resolve().parents[2] / "plugins/drydock-agents/skills/dry-worker"
)
ENTRY_URI = "skill://dry-worker/SKILL.md"
SKILLS = "io.modelcontextprotocol/skills"
FILES = ("SKILL.md", "reference/cli.md", "reference/mcp.md")
SKILLS_CAPABILITIES = {"extensions": {SKILLS: {}}}


async def check_skills(mcp):
    discovery = await mcp.request(
        "server/discover", {}, capabilities=SKILLS_CAPABILITIES
    )
    assert {SKILLS, TASKS} <= discovery["result"]["capabilities"]["extensions"].keys()

    async def request(method, **params):
        return await mcp.request(method, params, capabilities=SKILLS_CAPABILITIES)

    listed = (await request("skills/list"))["result"]
    (skill,) = listed["skills"]
    assert skill["uri"] == ENTRY_URI
    assert skill["frontmatter"]["name"] == "dry-worker"
    assert skill["frontmatter"]["description"]
    assert (await request("skills/get", uri=ENTRY_URI))["result"]["skill"] == skill

    resources = {resource["uri"]: resource for resource in skill["resources"]}
    assert resources.keys() == {f"skill://dry-worker/{name}" for name in FILES}
    for name in FILES:
        uri = f"skill://dry-worker/{name}"
        expected = (SOURCE / name).read_bytes()
        resource = resources[uri]
        assert resource["size"] == len(expected)
        assert resource["digest"] == "sha256:" + hashlib.sha256(expected).hexdigest()
        (content,) = (await request("resources/read", uri=uri))["result"]["contents"]
        actual = (
            content["text"].encode("utf-8")
            if "text" in content
            else base64.b64decode(content["blob"], validate=True)
        )
        assert content["uri"] == uri
        assert actual == expected

    missing = await request(
        "resources/read", uri="skill://dry-worker/reference/missing.md"
    )
    assert isinstance(missing["error"]["code"], int)
    assert not mcp.other_messages


@pytest.fixture
def skills_environment(fixture_env, account_profiles, monkeypatch):
    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.setenv("HOME", str(account_profiles.parent))
    launch_log = fixture_env / "skill-worker-launches"
    monkeypatch.setenv("FIXTURE_LAUNCH_LOG", str(launch_log))
    yield
    assert not launch_log.exists()
    assert not (fixture_env / "workspaces").exists()
    assert not (account_profiles / "config.toml").exists()


@pytest.mark.asyncio
async def test_editable_skill_catalog_keeps_tools_available(
    fixture_entry, fixture_env, skills_environment
):
    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        await check_skills(mcp)
        # This modern call does not declare Skills. It still uses the plain
        # tool path and keeps the pre-launch Tasks diagnostic.
        tools = (await mcp.request("tools/list", {}, modern=False))["result"]["tools"]
        assert {"start", "resume", "list_backends"} <= {tool["name"] for tool in tools}
        reply = await mcp.request(
            "tools/call",
            {"name": "start", "arguments": {"backend": "claude", "task": "probe"}},
            modern=False,
        )
        assert reply["error"]["code"] == -32021
        assert reply["error"]["data"]["requiredCapabilities"] == {
            "extensions": {TASKS: {}}
        }


@pytest.mark.asyncio
async def test_installed_wheel_skill_catalog(
    fixture_env, skills_environment, monkeypatch
):
    wheel_entry = os.environ.get("DRY_WORKER_TEST_SKILLS_WHEEL")
    if not wheel_entry:
        pytest.skip("set DRY_WORKER_TEST_SKILLS_WHEEL to a wheel-installed dry-worker")
    entry = Path(wheel_entry).absolute()
    assert entry.is_file()
    assert not fixture_env.resolve().is_relative_to(SOURCE.parents[3])
    venv = entry.parent.parent.resolve()
    provenance = subprocess.check_output(
        [
            str(entry.with_name("python")),
            "-I",
            "-c",
            """
import drydock_agents
from importlib.resources import files
import importlib.metadata
import hashlib
import json
dist = importlib.metadata.distribution('drydock-agents')
snapshot = files('drydock_agents.adapters').joinpath('models.toml').read_bytes()
print(json.dumps({'module': drydock_agents.__file__,
                  'snapshot_sha256': hashlib.sha256(snapshot).hexdigest(),
                  'direct_url': json.loads(dist.read_text('direct_url.json') or '{}')}))
""",
        ],
        cwd=fixture_env,
        text=True,
    )
    installed = json.loads(provenance)
    assert Path(installed["module"]).resolve().is_relative_to(venv)
    assert installed["direct_url"].get("url", "").endswith(".whl")
    assert not installed["direct_url"].get("dir_info", {}).get("editable")
    snapshot_source = SOURCE.parents[3] / "src/drydock_agents/adapters/models.toml"
    assert (
        installed["snapshot_sha256"]
        == hashlib.sha256(snapshot_source.read_bytes()).hexdigest()
    )

    # Use the real wheel entry point. Select no worker for this process, so
    # account-level settings are neither needed nor involved in the probe.
    monkeypatch.setenv("DRY_WORKER_BACKENDS", "")
    async with mcp_stdio([str(entry)], fixture_env) as mcp:
        await check_skills(mcp)


@pytest.mark.parametrize("damage", ["record", "reference", "frontmatter"])
def test_packaged_skill_reports_installation_errors(tmp_path, monkeypatch, damage):
    info = tmp_path / "drydock_agents-0.1.0.dist-info"
    info.mkdir()
    skill = tmp_path / "dry-worker"
    shutil.copytree(SOURCE, skill)
    monkeypatch.setattr(
        dispatch_skill, "distribution", lambda name: Distribution.at(info)
    )

    if damage != "record":
        (info / "RECORD").write_text("dry-worker/SKILL.md,,\n")
    if damage == "reference":
        (skill / "reference/mcp.md").unlink()
    if damage == "frontmatter":
        (skill / "SKILL.md").write_text("# Missing frontmatter\n")

    with pytest.raises(
        RuntimeError, match=r"dry-worker/SKILL.md.*Reinstall drydock-agents"
    ) as error:
        dispatch_skill.dispatch_skill_provider()
    reason = {
        "record": "installed file list",
        "reference": "reference/mcp.md",
        "frontmatter": "frontmatter",
    }[damage]
    assert reason in str(error.value)
