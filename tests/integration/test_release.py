import json
import os
import subprocess
import sys
from pathlib import Path


import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_release_recovers_and_preserves_existing_tags(tmp_path):
    repo = tmp_path / "repo"
    remote = tmp_path / "remote.git"
    state = tmp_path / "release"
    gh = tmp_path / "gh"
    gh.write_text(
        '#!/bin/sh\nset -eu\ncase "$1" in\n'
        'api) test -z "${FAIL_API:-}"; if test -f "$STATE"; then cat "$STATE"; fi;;\n'
        'release) test "$2" = create; test ! -e "$STATE"; test -z "${FAIL_CREATE:-}"; '
        'test "$4" = --verify-tag; test "$5" = --target; test "$6" = "$(git rev-parse HEAD)"; '
        'test "$7" = --generate-notes; echo "$3" > "$STATE";;\n*) exit 1;;\nesac\n'
    )
    gh.chmod(0o700)
    env = os.environ | {"PATH": f"{tmp_path}:{os.environ['PATH']}", "STATE": str(state)}
    env.pop("BASE_SHA", None)
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = {
        step["name"]: step["run"]
        for step in workflow["jobs"]["release"]["steps"]
        if "run" in step
    }
    outputs = tmp_path / "outputs"
    env.update(
        RUNNER_TEMP=str(tmp_path),
        GITHUB_OUTPUT=str(outputs),
        UV_CACHE_DIR=str(tmp_path / "cache"),
    )

    def release(**variables):
        job_env = env | {"BASE_SHA": base} | variables

        def run_step(name):
            outputs.write_text("")
            return subprocess.run(
                ["bash", "-eo", "pipefail", "-c", steps[name]],
                cwd=repo,
                env=job_env,
                text=True,
                capture_output=True,
            )

        result = run_step("Determine release tag")
        tag = outputs.read_text().strip().removeprefix("tag=")
        if result.returncode or not tag:
            return result
        job_env["TAG"] = tag
        result = run_step("Inspect remote tag and release")
        if result.returncode:
            return result
        remote_state = dict(
            line.split("=", 1) for line in outputs.read_text().splitlines()
        )
        if not remote_state["target"]:
            result = run_step("Push annotated tag")
        if result.returncode or remote_state["released"] == "true":
            return result
        return run_step("Create GitHub Release")

    git("init", "--bare", str(remote))
    git("init")
    (repo / "scripts").symlink_to(ROOT / "scripts")
    (repo / ".venv").symlink_to(Path(sys.prefix))
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("remote", "add", "origin", str(remote))
    git("commit", "--allow-empty", "-m", "initial repository without project metadata")
    base = git("rev-parse", "HEAD")
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.1.0"\n'
    )
    for path in (
        "plugins/drydock-agents/.claude-plugin/plugin.json",
        "plugins/drydock-agents/.codex-plugin/plugin.json",
        ".antigravity-plugin/plugin.json",
    ):
        manifest = repo / path
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps({"version": "0.1.0"}))
    manifest.write_text('{"version":"0.0.1"}')
    assert (
        subprocess.run(
            [sys.executable, ROOT / "scripts/release.py"], cwd=repo
        ).returncode
        != 0
    )
    subprocess.run(
        [sys.executable, ROOT / "scripts/release.py", "--sync-version"],
        cwd=repo,
        check=True,
    )
    assert json.loads(manifest.read_text())["version"] == "0.1.0"
    git("add", ".")
    git("commit", "-m", "fixture")
    commit = git("rev-parse", "HEAD")
    ref = "refs/tags/v0.1.0"
    assert release(BASE_SHA=commit).returncode == 0
    assert release(FAIL_API="1").returncode != 0
    assert not git("ls-remote", "origin", ref)
    assert release(FAIL_CREATE="1").returncode != 0
    assert git("cat-file", "-t", ref) == "tag"
    assert git("ls-remote", "origin", ref + "^{}").split()[0] == commit
    assert not state.exists()
    assert release().returncode == 0 and state.read_text() == "v0.1.0\n"
    assert release().returncode == 0
    git("commit", "--allow-empty", "-m", "different commit")
    assert "already points to" in release().stderr
    assert git("ls-remote", "origin", ref + "^{}").split()[0] == commit
