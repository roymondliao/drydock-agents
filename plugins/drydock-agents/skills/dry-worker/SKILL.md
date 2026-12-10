---
name: dry-worker
description: Delegates a task to a dry-mode worker, a fresh Claude Code, Codex, or agy (Antigravity) session started through Drydock with minimal custom context and tools, resumes that worker for follow-ups, and records or updates local Drydock bug reports. Use when the user asks to delegate through Drydock or dry-worker, send work to Codex, Claude Code, or agy as a separate worker, get an independent second opinion, ask the same worker a follow-up question, or report or append to a Drydock issue. Inside a worker, do not use this skill; complete the assigned task directly.
---

# Delegate a task with Drydock

Run this workflow from the main agent. For a follow-up to an existing worker, go to [Resume a worker](#resume-a-worker). To file or update a local Drydock bug report without dispatching a worker, go to [Report a Drydock issue](#report-a-drydock-issue).

This page covers the flow, the available features, and when to use them. The manual for the chosen dispatch path covers how to call each step, the details to get right, and how to read the result.

## What a worker is

A worker is a separate agent in a fresh session. Three things define it. Anything not listed here is not the worker's: it stays with you.

- **What it is responsible for:** the task as the request states it. The request is all the worker knows: it sees nothing from this conversation. It applies its own judgment to that task, and may report a conflict between the request and what it finds instead of finishing.
- **What it can do:** work in its private workspace. Each option you grant for a round adds to that: read and change the directories you grant in the checkout, run the command you permit, use web tools, or trigger the project's browser test. [Step 4](#4-decide-this-rounds-options) covers the options.
- **What it gives back:** its answer, the files it lists, and, for work in the checkout, the changes on disk. The harness adds warnings and errors about the round. Nothing records the commands the worker ran.

## 1. Choose the dispatch path

- **MCP:** use it when the `dry-worker` MCP tools are available. Manual: [MCP reference](reference/mcp.md).
- **Background CLI:** use it when the MCP tools are not available, or when MCP refuses a request before launch and the user allows falling back to the CLI. Manual: [CLI reference](reference/cli.md).

Read the manual before the first call. After a round is accepted, stay on its path.

## 2. Choose the backend

Pick one backend that is enabled, available, and suited to the task. Honor a backend the user names. If it is unavailable, report the reason and stop. If no backend is enabled, the user has disabled all workers, so stop.

If the user has never chosen which backends to enable, let them choose through first-use selection. If they decline, stop this round.

## 3. Write the request

The worker starts a fresh session and sees nothing from this conversation. A request has three parts:

- **Task:** what the user wants back. A standalone question is enough when it is self-contained. Resolve references such as "the second proposal" by quoting the excerpt or naming a file the worker can read.
- **Context:** facts and decisions the work depends on.
- **Requirements:** the user's constraints and acceptance criteria, in order.

Leave out unrelated history. If a missing fact would materially change the deliverable, ask the user before dispatch.

## 4. Decide this round's options

Options apply only to the round that carries them. When an option is omitted, the runner uses the saved Drydock preference, then the native profile default. Pass each option only when the user asks for it or the task needs it.

- **Model and effort:** only when the user explicitly asks for them for this round.
- **Timeout:** raise it only for a task expected to outlast the default round time.
- **Workspace access:** use it when the worker must read, change, or run code in the user's checkout. By default the worker works only in its private workspace.
  - Grant the checkout, and name its path in the task.
  - Add a scratch directory when the task needs a specific `TMPDIR`.
  - Add a runtime directory when an interpreter lives outside the checkout, such as a virtual environment that links to a system Python.
  - Permit one exact command when the backend needs permission to run it, such as the project's test command. Put the command and its working directory in the task too.

Grant only what the task needs, within what the user authorized. If the runner refuses access, keep any new grant within that same scope.

These grants define the worker's scope in the checkout: read and change the granted directories, and run the permitted command. Ask only for work within that scope.

### Optional features

Two features open extra capability for one round. Both are off by default. Enable each only when its condition below holds, and enable it again on each resume that needs it. They are independent: web access does not affect the browser test, and the browser test does not give the worker web tools.

- **Web access:** gives the worker web tools such as page fetch and search, within the native harness policy. Use it when the user asks for web access, or the task needs current external information and the user allows it. How to enable: [CLI](reference/cli.md#web-access) · [MCP](reference/mcp.md#web-access).
- **Browser test:** Drydock runs the project's own test command in the real worktree with the runner's host permissions. The worker triggers it, fixes code, and runs it again, so this also runs code the worker just changed. Use it only when the user authorizes running the project's browser or end-to-end test as part of the task. How to enable: [CLI](reference/cli.md#browser-tests) · [MCP](reference/mcp.md#browser-tests).

## 5. Dispatch and wait

Dispatch the round as the manual describes. Continue other work while it runs, and collect the final result.

## 6. Evaluate the result

The manual explains each result field. Judge the result this way:

- **Answer:** a successful round certifies the format, not the content. Review the answer against the user's request.
- **Artifacts:** confirm each requested artifact exists before linking it.
- **Changes:** for work in the checkout, read the diff. It is the record of what the worker changed.
- **Tests:** a test result in the answer is the worker's claim. Report a test as verified only after you run it yourself or check a test artifact the worker listed. Otherwise report it as unverified.
- **Failure:** keep any text in `error.raw_output` (in older round results, `response`), and report the diagnostic and its remedy to the user.
- **Unknown outcome:** if observation was interrupted, report that the outcome is unknown and let the user decide whether to send another round. Do not dispatch again on your own.

## Resume a worker

For a request such as "ask the same worker which design is easier to test", use the same dispatch path and skip backend selection and first-use setup. Resume with the binding from the original result: its backend, session, and workspace. The worker keeps its own conversation, so send only:

- the follow-up question;
- new facts or changed requirements from this conversation that affect the round;
- this round's options and optional features. Earlier grants do not carry over, and omitted workspace access falls back to the backend's baseline permissions.

When correcting an answer, name the specific gap and what would resolve it.

## Report a Drydock issue

When you observe a concrete Drydock problem during dispatch or evaluation (including after a `completed` round, or when a round fails before creating a session), you can record a local bug report and append follow-up findings to the same report.

- **How to call:** [CLI](reference/cli.md#report-a-drydock-issue) · [MCP](reference/mcp.md#report-a-drydock-issue). Both paths write to the same account store and accept each other's `report_id`. Reporting works even when no native worker is installed or enabled.
- **Four required questions:**
  1. `what_happened`: observable symptoms, expected vs. actual behavior, and known trigger steps.
  2. `impact`: which work was affected.
  3. `action_taken`: what you did and observed, or note that no action has been taken yet.
  4. `evidence_location`: the `backend`, the native `session_id` from the round result (or explicit `null` with a `reference` explaining why no session was obtained), and optional `reference` clues such as round number, timestamp, keywords, or local log/artifact paths.
- **IDs and boundaries:** `report_id` identifies the bug report for later updates; `session_id` identifies the worker session in the native harness. Summarize symptoms and cite local paths instead of pasting credentials or full tool dumps, because free-form reports are not automatically redacted. Drydock stores paths as text only and does not copy or extend the retention of native logs or artifacts.
- **Storage and retries:** reports are saved under `~/.drydock-agents/bug-reports/YYYY-MM/<report_id>.md` (by UTC creation month) and kept until the user manually deletes them. If a reply is lost after submission, check that directory before resubmitting to avoid duplicate reports or updates.
- **When to file:** the create and update operations are ready whenever the user asks to report an issue or a concrete Drydock problem needs tracking; a fixed rule for when to proactively remind the user to file reports is not yet defined.
