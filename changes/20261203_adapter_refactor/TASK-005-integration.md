---
id: TASK-005
title: 驗收跨入口行為與套件資源
status: completed
---

## 驗收跨入口行為與套件資源

前置任務：TASK-002、TASK-003、TASK-004。實作細節見 [LLD](LLD.md)。

## 工作內容

重跑 Runner、CLI、MCP、resume、discovery 測試；建 wheel 並在乾淨環境匯入三家 adapter、讀取 models.toml 與 dry-settings.json。依完成的目錄更新 docs/System-Design.md。

## 驗收條件

- [x] 記錄執行指令、結果與原生測試的版本或跳過原因；對照基準確認三家基本派工及 web 的行為，含並行回合。套件安裝後可從 BACKENDS 取得每家 adapter。

## 行為驗證

- 沿用 TASK-001 的三家 start／resume 和 web 開／關案例，核對原生 argv、設定、權限摘要及結果。跨入口 fixture 驗證三家續接與 profile 綁定、並行派工的子程序 profile 隔離，以及 CLI／MCP scoped argv 一致。全套測試也涵蓋 Runner、discovery、取消和診斷。[行為基準](TASK-001-baseline.md) · [跨入口及並行 fixture](../../tests/integration/test_worker_profiles.py) · [MCP fixture](../../tests/integration/test_mcp.py)
- 原生驗證沿用各 backend 搬移後已執行的結果：Codex 0.172.0 **8 passed**、Claude Code 2.1.335 **3 passed**、Agy 1.5.22 **4 passed**。TASK-005 的 fixture suite 關閉原生 opt-in，獨立的 native worker I/O 需要登入及 live harness，本輪未執行。[Codex 原生指令](TASK-002-codex.md#驗證證據) · [Claude Code 原生指令](TASK-003-claude.md#驗證證據) · [Agy 原生指令](TASK-004-agy.md#驗證證據)

## Wheel 安裝驗證

使用 uv 0.12.0、Python 3.14.8 離線建置並安裝 `drydock_agents-0.3.0-py3-none-any.whl`。在 repo 外以隔離模式匯入三家 adapter 與 web plugin，確認模組位於新 venv、套件匯出與 `BACKENDS` 實例的類別相同。兩份資源都可解析，內容逐位元組與 checkout 相同，安裝來源 metadata 指向 wheel。第一次 smoke check 在 `drydock_agents` 根套件下查找 `models.toml`；改用資源所在的 `drydock_agents.adapters` 後通過。

```sh
repo="$PWD"
scratch="$(mktemp -d /private/tmp/drydock-adapter-wheel.XXXXXX)"
env -u VIRTUAL_ENV uv build --offline --wheel --out-dir "$scratch/dist"
env -u VIRTUAL_ENV uv venv --python "$repo/.venv/bin/python" "$scratch/venv"
env -u VIRTUAL_ENV uv export --offline --frozen --no-dev --no-emit-project \
  --no-hashes --output-file "$scratch/requirements.txt"
env -u VIRTUAL_ENV uv pip install --offline --python "$scratch/venv/bin/python" \
  -r "$scratch/requirements.txt" "$scratch"/dist/*.whl
(cd "$scratch" && "$scratch/venv/bin/python" -I - "$repo") <<'PY'
import json
import sys
import tomllib
from importlib import import_module, metadata, resources
from pathlib import Path
from drydock_agents.adapters import BACKENDS

source = Path(sys.argv[1]) / "src/drydock_agents"
prefix = Path(sys.prefix).resolve()
for backend, name in {"codex": "CodexAdapter", "claude": "ClaudeAdapter", "agy": "AgyAdapter"}.items():
    package = f"drydock_agents.adapters.{backend}"
    exported = import_module(package)
    implementation = import_module(f"{package}.adapter")
    web = import_module(f"{package}.plugins.web")
    for module in (exported, implementation, web):
        assert Path(module.__file__).resolve().is_relative_to(prefix)
    assert type(BACKENDS[backend].adapter) is getattr(exported, name) is getattr(implementation, name)

for package, path, parse in (
    ("drydock_agents.adapters", "adapters/models.toml", tomllib.loads),
    ("drydock_agents.adapters.claude", "adapters/claude/dry-settings.json", json.loads),
):
    data = resources.files(package).joinpath(Path(path).name).read_bytes()
    assert data == (source / path).read_bytes()
    assert parse(data.decode())

origin = json.loads(metadata.distribution("drydock-agents").read_text("direct_url.json"))
assert origin["url"].endswith(".whl") and "dir_info" not in origin
PY
```

## 全套 fixture 與靜態檢查

在 repo 根目錄執行，`scratch` 沿用上方的 wheel 安裝目錄。

```sh
env -u DRY_WORKER_TEST_AGY_RUNTIME \
  DRY_WORKER_TEST_NATIVE_CLAUDE=0 DRY_WORKER_TEST_NATIVE_CODEX=0 \
  DRY_WORKER_TEST_NATIVE_AGY=0 DRY_WORKER_TEST_NATIVE_IO=0 \
  DRY_WORKER_TEST_SKILLS_WHEEL="$scratch/venv/bin/dry-worker" \
  .venv/bin/python -m pytest -q -rs

DRY_WORKER_TEST_SKILLS_WHEEL="$scratch/venv/bin/dry-worker" \
  .venv/bin/python -m pytest -q tests/integration/test_mcp_skills.py::test_installed_wheel_skill_catalog

ruff check src/drydock_agents/adapters
ruff format --check src/drydock_agents/adapters
env -u VIRTUAL_ENV uvx --offline --from ty==0.0.78 ty check
git diff --check
git diff --cached --check
```

全套 pytest 為 **247 passed、17 skipped**（12 分 39 秒）。跳過的是 Codex 原生設定、串流與 scope 8 項，Claude Code 原生 dry 與 scope 3 項，Agy 原生認證、runtime 與 scope 4 項，以及 native worker I/O 2 項。原生 CLI、loopback、sandbox 與 live 登入相關 opt-in 在本次 fixture suite 關閉。

已安裝 wheel 的 MCP skill catalog 已包含在全套結果中，單獨執行也為 **1 passed**。Ruff 0.15.5 lint 通過，21 個 adapter 檔案符合格式。ty 0.0.78 及兩種 diff 檢查均通過。
