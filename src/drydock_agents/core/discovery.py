import asyncio
import re
import shutil
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from drydock_agents.core.adapter import Adapter, Command
from drydock_agents.core.execution import run_process
from drydock_agents.core.harness_support import FEATURES, supports
from drydock_agents.core.profiles import profile_command
from drydock_agents.core.errors import (
    WorkerError,
    backend_guidance,
    backend_unavailable,
)
from drydock_agents.core.schemas import BackendInfo, TaskResult

_VERSION = re.compile(r"\bv?(\d+\.\d+\.\d+(?:[-+][a-zA-Z0-9.\-]+)?)\b")


@dataclass(frozen=True)
class Backend:
    executable: str
    adapter: Adapter | None = None


class Discovery:
    def __init__(
        self,
        backends: Mapping[str, Backend],
        timeout: float = 3,
        *,
        enabled: Collection[str] | None = None,
    ):
        self.backends = backends
        self.timeout = timeout
        self.enabled = enabled

    async def list_backends(self) -> list[BackendInfo]:
        return list(
            await asyncio.gather(*(self.find(backend) for backend in self.backends))
        )

    def available_backends(self) -> list[str]:
        """List dispatchable IDs without starting harness version probes."""
        return [name for name in self.backends if self._locate(name).available]

    def _locate(self, backend: str) -> BackendInfo:
        entry = self.backends.get(backend)
        if entry is None:
            return BackendInfo(
                backend=backend,
                reason="unknown_backend",
                remedy=backend_guidance(backend, "unknown_backend")[1],
            )
        location = shutil.which(entry.executable)
        executable = str(Path(location).absolute()) if location else None
        enabled = entry.adapter is not None and (
            self.enabled is None or backend in self.enabled
        )
        info = BackendInfo(
            backend=backend,
            executable=executable,
            installed=location is not None,
            enabled=enabled,
            available=location is not None and enabled,
        )
        if entry.adapter is None:
            info.reason = "adapter_missing"
        elif not enabled:
            info.reason = "backend_disabled"
        elif location is None:
            info.reason = "cli_missing"
        if info.reason:
            info.remedy = " ".join(backend_guidance(backend, info.reason))
        return info

    def resolve(self, backend: str) -> tuple[Adapter, str]:
        info = self._locate(backend)
        entry = self.backends.get(backend)
        if (
            info.available
            and entry is not None
            and entry.adapter is not None
            and info.executable is not None
        ):
            return entry.adapter, info.executable
        assert info.reason is not None
        raise WorkerError(
            backend_unavailable(backend, info.reason, self.available_backends())
        )

    async def find(self, backend: str) -> BackendInfo:
        info = self._locate(backend)
        if info.executable is not None:
            info.version = await self.version(info.executable)
        info.feature_support = {
            feature: info.installed and supports(backend, feature, info.version)
            for feature in FEATURES
        }
        return info

    async def version(
        self, executable: str, *, task: TaskResult | None = None
    ) -> str | None:
        try:
            async with asyncio.timeout(self.timeout):
                command = Command((executable, "--version"), Path.cwd())
                output = await run_process(
                    profile_command(command, task) if task else command
                )
        except OSError, TimeoutError:
            return None
        if output.returncode == 0:
            # Some CLIs report their version on stderr.
            version = _VERSION.search(output.stdout.decode(errors="replace"))
            if version is None:
                version = _VERSION.search(output.stderr.decode(errors="replace"))
            if version is not None:
                return version[1]
        return None
