"""Synthetic offline campaign exports."""

import csv
import io
import json
from dataclasses import replace

import pytest

from drydock_eval.__main__ import main
from drydock_eval.export import aggregate, render_csv, render_markdown
from drydock_eval.manifest import MANIFEST_SHA256, load_manifest
from drydock_eval.measure import sample_trial_result
from drydock_eval.plan import expand
from drydock_eval.report import render_campaign_report
from drydock_eval.store import CampaignSnapshot, CampaignStore


def snapshot(name, harness):
    manifest = load_manifest()
    tasks = expand(manifest, name, harness=harness)
    plan = dict(
        campaign=name,
        schema_version=1,
        run_kind="fixture",
        harness=harness,
        manifest=manifest,
        manifest_sha256=MANIFEST_SHA256,
        evaluation_version="1",
        selection=[f"{t.pair_id}:{t.mode}" for t in tasks],
    )
    results = [
        sample_trial_result(
            campaign=name,
            harness=harness,
            pair_id=t.pair_id,
            suite=t.suite,
            task_id=t.task,
            ordinal=t.ordinal,
            mode=t.mode,
        )
        for t in tasks
    ]
    return CampaignSnapshot(name, "fixture", 2, plan, {}, results)


def save(root, s):
    store = CampaignStore(root, s.campaign)
    store.save_plan(s.plan)
    for r in s.results:
        if not store.pair_path(r.pair_id).exists():
            store.save_pair(
                r.pair_id,
                {
                    k: getattr(r, k)
                    for k in (
                        "schema_version",
                        "campaign",
                        "pair_id",
                        "harness",
                        "suite",
                        "task_id",
                        "ordinal",
                        "fingerprint",
                    )
                },
            )
        store.save_result(r)
    return store


def command(root, *args):
    return main(["report", "--results-dir", str(root), "--campaign", "A", *args])


def test_complete_and_partial(tmp_path, capsys):
    a, b, c = (
        snapshot(n, h) for n, h in zip("ABC", ("codex", "claude", "agy"), strict=True)
    )
    full = aggregate([a, b, c])
    assert len(full["trials"]) == 90
    assert len(full["groups"]) == 9
    assert sum(g["suite"] == "all" for g in full["groups"]) == 3
    assert all(g["pending"] == 0 for g in full["coverage"])
    a.results.reverse()
    reordered = aggregate([c, b, a])
    assert json.dumps(full) == json.dumps(reordered)
    assert render_markdown(full) == render_markdown(reordered)
    assert render_csv(full) == render_csv(reordered)
    save(tmp_path, a)
    save(tmp_path, b)
    assert command(tmp_path, "--campaign", "B", "--format", "json") == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["settings"]) == 2
    assert sorted(r["pending"] for r in data["coverage"] if r["harness"] == "agy") == [
        10,
        20,
    ]
    assert command(tmp_path, "--campaign", "B") == 0
    assert "## 判讀限制" in capsys.readouterr().out
    assert command(tmp_path, "--campaign", "B", "--format", "csv") == 0
    assert len(list(csv.DictReader(io.StringIO(capsys.readouterr().out)))) == 60


def test_metrics_and_attempts():
    s = snapshot("A", "codex")
    times = [(10, 8), (20, 30), (0, 1), (100, 100)]
    results = []
    for r in s.results[:6] + s.results[-2:]:
        seconds = times[len(results) // 2][r.mode == "dry"]
        results.append(replace(r, elapsed_ns=seconds * 10**9))
    results[0] = replace(
        results[0],
        usage=replace(results[0].usage, input=None),
        reason_code="FAKE_SECRET_xyz",
        observed={"model": "=1", "chat": "hidden"},
        overlaps=["a", "b"],
    )
    results.append(replace(results[0], attempt=2, elapsed_ns=0))
    s.plan["states"] = dict(
        zip(s.plan["selection"][6:9], ["blocked", "deferred", "unknown"], strict=True)
    )
    data = aggregate([replace(s, results=results)])
    row = next(r for r in data["coverage"] if r["harness"] == "codex" and r["reruns"])
    assert [row[k] for k in ("blocked", "deferred", "unknown", "reruns")] == [1] * 4
    metrics = {g["suite"]: {m["name"]: m for m in g["metrics"]} for g in data["groups"]}
    suite = metrics[results[0].suite]
    assert suite["elapsed_s"] == dict(
        name="elapsed_s",
        n=3,
        native_total=30,
        dry_total=39,
    )
    assert metrics["all"]["elapsed_s"]["n"] > suite["elapsed_s"]["n"]
    assert suite["input"]["n"] == suite["total"]["n"] == 2
    assert suite["output"]["n"] == 3
    assert (
        next(t for t in data["trials"] if t["observed_model"] == "=1")["input"] is None
    )
    assert [t["attempt"] for t in data["trials"] if not t["primary"]] == [2]
    for text in (render_csv(data), render_markdown(data), json.dumps(data)):
        assert "FAKE_SECRET" not in text and "hidden" not in text
    rows = list(csv.DictReader(io.StringIO(render_csv(data))))
    assert any(r["observed_model"] == "'=1" and r["overlaps"] == "a;b" for r in rows)


@pytest.mark.parametrize(
    "field,value",
    [
        ("duplicate", None),
        ("overlap", None),
        ("run_kind", "live"),
        ("evaluation_version", "2"),
        ("evaluation_version", None),
        ("manifest_sha256", "different"),
        ("manifest_sha256", None),
        ("schema_version", 99),
    ],
)
def test_refusal(tmp_path, capsys, field, value):
    a = snapshot("A", "claude")
    b = snapshot("B", "claude" if field == "overlap" else "codex")
    save(tmp_path, replace(a, results=[]))
    store = save(tmp_path, replace(b, results=[]))
    if value is None:
        b.plan.pop(field, None)
    else:
        b.plan[field] = value
    store.plan_path.write_text(json.dumps(b.plan))
    target = tmp_path / "out"
    target.write_text("old")
    name = "A" if field == "duplicate" else "B"
    for extra in ([], ["--output", str(target)]):
        assert command(tmp_path, "--campaign", name, *extra) == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        if field == "schema_version" or (field == "manifest_sha256" and value):
            assert "Invalid request or stored data" in captured.err
            assert "99" not in captured.err
        else:
            expected = {
                "duplicate": "Duplicate campaign A",
                "overlap": "Overlapping claude / humaneval in campaigns A and B",
            }.get(field, f"Conflicting {field} for A and B")
            assert captured.err.strip() == expected
        assert target.read_text() == "old"


@pytest.mark.parametrize("kind", ["fixture", "live"])
def test_files_and_legacy(tmp_path, capsys, monkeypatch, kind):
    monkeypatch.setenv("HOME", str(tmp_path))
    s = snapshot("A", "codex")
    s.plan["run_kind"] = kind
    store = save(
        tmp_path, replace(s, results=[replace(r, run_kind=kind) for r in s.results[:2]])
    )
    expected = render_campaign_report(store.load_snapshot()).encode()
    assert command(tmp_path) == 0
    assert store.report_path.read_bytes() == expected
    capsys.readouterr()
    folder = tmp_path / "exports"
    folder.mkdir()
    folder.chmod(0o755)
    target = folder / "output"
    link = folder / "link"
    link.symlink_to(target)
    private = tmp_path / ".drydock-eval"
    private.mkdir()
    for bad in (link, folder / "missing" / "out", private / "out", store.plan_path):
        assert command(tmp_path, "--output", str(bad)) == 2
        captured = capsys.readouterr()
        assert not captured.out
        assert (
            "Cannot write report"
            if bad.name == "out" and bad.parent.name == "missing"
            else "Unsafe report path"
        ) in captured.err
    assert command(tmp_path, "--output", str(target)) == 0
    assert capsys.readouterr().out == f"{target}\n"
    assert command(tmp_path, "--format", "markdown") == 0
    assert capsys.readouterr().out == target.read_text()
    assert folder.stat().st_mode & 0o777 == 0o755
    assert store.report_path.read_bytes() == expected


def test_readable_report():
    a = snapshot("A", "codex")
    b = snapshot("B", "claude")
    b.plan["blocked_reason"] = "gate closed"
    results = []
    for r in a.results[:12]:
        i = len(results) // 2
        r = replace(r, elapsed_ns=(10 if r.mode == "native" else 8) * 10**9)
        if r.mode == "dry":
            r = replace(r, usage=replace(r.usage, input=10))
            if i == 1:
                r = replace(
                    r, outcome="failed_verification", verified=False, reason_code="bad"
                )
            if i == 2:
                r = replace(
                    r, usage=replace(r.usage, input=None, missing_reason="no input")
                )
            if i == 4:
                r = replace(r, cleaned=False, overlaps=["other"])
            if i == 5:
                r = replace(r, fingerprint="different")
        elif i == 3:
            r = replace(
                r, elapsed_ns=0, usage=replace(r.usage, input=0, cached=0, output=0)
            )
        results.append(r)
    data = aggregate([replace(a, results=results), replace(b, results=[])])
    assert [s["blocked_reason"] for s in data["settings"]] == [None, "gate closed"]
    md = render_markdown(data)
    assert "gate closed" in md and "\n\n\n" not in md
    overview = md.split("## Harness overview")[1].split("## Metrics")[0]
    assert "| Harness | Model | Effort | Native pass | Dry pass |" in overview
    assert "| agy |" + " n/a |" * 14 in overview
    assert (
        "| codex | fixture-model | n/a | 6/6 (100.00%) | 5/6 (83.33%) | -16.67 |"
        in overview
    )
    assert "| 13 | 14 | 7.69 | 14 | 21 | 50.00 | 20.00 | 24.00 | 20.00 |" in overview
    metrics = md.split("## Metrics across suites")[1].split("## Suite")[0]
    names = [line.split(" | ")[0][2:] for line in metrics.splitlines()[6:12]]
    assert names == [
        "Uncached input tokens",
        "Output tokens",
        "Time (s)",
        "Cached input tokens (reference)",
        "Input tokens (reference)",
        "Total tokens (reference)",
    ]
    detail = md.split("## Primary trials")[1].split("## Reruns")[0]
    rows = [line for line in detail.splitlines() if "| passed |" in line]
    assert len(rows) == 6
    assert rows[0].endswith(
        "| 13 | 7 | -46.15 | 7 | 7 | 0.00 | 10.00 | 8.00 | -20.00 |  |"
    )
    assert rows[1].endswith(
        "| 13 | 7 | n/a | 7 | 7 | n/a | 10.00 | 8.00 | n/a | Dry bad |"
    )
    assert rows[2].endswith(
        "| 13 | n/a | n/a | 7 | 7 | 0.00 | 10.00 | 8.00 | -20.00 | Dry no input |"
    )
    assert rows[3].endswith("| 0 | 7 | n/a | 0 | 7 | n/a | 0.00 | 8.00 | n/a |  |")
    assert rows[4].endswith(
        "| n/a | Dry uncleaned; Dry overlaps other; Not comparable |"
    )
    assert rows[5].endswith("| 7 | 7 | n/a | 10.00 | 8.00 | n/a | Not comparable |")
    assert "eligible" not in json.dumps(data)
