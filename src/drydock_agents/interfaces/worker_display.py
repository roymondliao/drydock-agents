WORKER_COLORS = {"codex": "cyan", "claude": "magenta", "agy": "green"}
_WORKER_NAMES = {"claude": "Claude Code", "codex": "Codex", "agy": "Antigravity CLI"}


def worker_display_name(backend: str) -> str:
    return _WORKER_NAMES.get(backend, backend)


def backend_progress(backend: str) -> str:
    return f"Backend: {worker_display_name(backend)}"
