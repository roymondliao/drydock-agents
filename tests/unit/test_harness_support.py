import pytest

from drydock_agents.adapters.agy.workspace_access import scope_rules
from drydock_agents.adapters.codex.workspace_access import require_scoped_version
from drydock_agents.core.errors import WorkerError
from drydock_agents.core.harness_support import FEATURES, supported_versions, supports
from drydock_agents.core.schemas import Status, TaskResult, WorkspaceAccess


@pytest.mark.parametrize(
    "backend,versions",
    [
        (
            "codex",
            [f"0.{minor}.{patch}" for minor in range(172, 180) for patch in (0, 99)],
        ),
        ("agy", ["1.5.0", "1.5.21", "1.5.24", "1.5.999", "1.6.0", "1.6.1", "1.6.999"]),
        ("claude", ["2.1.0", "2.1.335", "2.1.336", "2.1.999"]),
    ],
)
@pytest.mark.parametrize("feature", FEATURES)
@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_supported_minors_accept_every_patch(backend, versions, feature, platform):
    for version in versions:
        assert supports(backend, feature, version, platform=platform)


@pytest.mark.parametrize(
    "backend,version",
    [
        ("codex", "0.171.99"),
        ("codex", "0.180.0"),
        ("codex", "1.174.0"),
        ("agy", "1.7.0"),
        ("agy", "2.5.24"),
        ("claude", "2.2.0"),
        ("claude", "3.1.336"),
    ],
)
def test_unlisted_major_or_minor_is_rejected(backend, version):
    assert not supports(backend, "browser", version, platform="darwin")
    if backend != "claude":
        assert not supports(backend, "workspace_access", version)


@pytest.mark.parametrize("version", [None, "", "unknown", "0.174", "codex 0.174.0"])
@pytest.mark.parametrize("feature", FEATURES)
def test_unknown_version_cannot_bypass_gates(version, feature):
    assert not supports("codex", feature, version, platform="darwin")
    assert not supports("agy", feature, version, platform="darwin")
    assert not supports("claude", "browser", version, platform="darwin")
    assert supports("claude", "workspace_access", version)


@pytest.mark.parametrize(
    "backend,version", [("codex", "0.174.0"), ("agy", "1.5.24"), ("claude", "2.1.336")]
)
@pytest.mark.parametrize("platform", ["freebsd", "win32"])
def test_browser_still_requires_supported_platform(backend, version, platform):
    assert not supports(backend, "browser", version, platform=platform)
    assert supports(backend, "workspace_access", version, platform=platform)


def test_unknown_backend_and_feature_fail_closed():
    assert not supports("unknown", "browser", "1.5.24")
    assert not supports("agy", "unknown", "1.5.24")
    assert supported_versions("codex", "workspace_access") == ", ".join(
        f"0.{minor}.x" for minor in range(172, 180)
    )


@pytest.mark.parametrize("backend,version", [("codex", "0.180.0"), ("agy", "1.7.0")])
def test_workspace_adapter_rejects_unlisted_minor(backend, version):
    task = TaskResult(
        backend=backend,
        executable=backend,
        version=version,
        status=Status.PREPARING,
        effort="backend_default",
        web=False,
        timeout_s=900,
        host="fixture",
    )
    with pytest.raises(WorkerError) as error:
        if backend == "codex":
            require_scoped_version(task)
        else:
            scope_rules(task, WorkspaceAccess(worktree="/project"))
    assert error.value.error.code == "workspace_access_unsupported"
    assert error.value.error.detail is not None
    assert supported_versions(backend, "workspace_access") in error.value.error.detail
