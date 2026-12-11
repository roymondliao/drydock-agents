import asyncio
import json
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

from drydock_agents.core.browser import retention


def main():
    fixtures = str(Path(__file__).resolve().parents[1])
    if fixtures not in sys.path:
        sys.path.insert(0, fixtures)

    if fake_now := os.environ.get("ACCEPTANCE_NOW"):
        fixed_now = int(fake_now)
        patch.object(retention, "utc_now_seconds", return_value=fixed_now).start()
        orig_init = retention.RetentionScanSession.__init__

        def patched_init(self, root, **kwargs):
            kwargs["now_fn"] = lambda: fixed_now
            if batch_env := os.environ.get("ACCEPTANCE_BATCH_SIZE"):
                kwargs["batch_size"] = int(batch_env)
            if budget_env := os.environ.get("ACCEPTANCE_BUDGET_SECONDS"):
                kwargs["budget_seconds"] = float(budget_env)
            orig_init(self, root, **kwargs)

        retention.RetentionScanSession.__init__ = patched_init

    if gate_env := os.environ.get("ACCEPTANCE_PAUSE_DIR"):
        gate = Path(gate_env)
        pause_after = int(os.environ.get("ACCEPTANCE_PAUSE_AT_BATCH", "1"))
        real_step = retention.RetentionScanSession.step_batch
        calls = [0]

        def gated_step(self):
            calls[0] += 1
            num = calls[0]
            if num == pause_after:
                (gate / "scan-entered").touch()
                deadline = time.monotonic() + 20
                while (
                    not (gate / "scan-release").exists() and time.monotonic() < deadline
                ):
                    if (
                        self._stop_event.is_set()
                        and not (gate / "stop-observed").exists()
                    ):
                        (gate / "stop-observed").touch()
                    time.sleep(0.01)
            return real_step(self)

        retention.RetentionScanSession.step_batch = gated_step

    if outcome_log_env := os.environ.get("ACCEPTANCE_OUTCOME_LOG"):
        outcome_log = Path(outcome_log_env)
        real_close = retention.RetentionScanSession.close

        def logged_close(self):
            was_closed = self._closed
            try:
                real_close(self)
            finally:
                if not was_closed:
                    record = {
                        "outcome": self.outcome,
                        "batches_run": self.batches_run,
                        "entries_processed": self.entries_processed,
                    }
                    with outcome_log.open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps(record) + "\n")
                        stream.flush()

                    if marker := os.environ.get("ACCEPTANCE_CLOSED"):
                        Path(marker).touch()

        retention.RetentionScanSession.close = logged_close

    if sigterm_marker_env := os.environ.get("ACCEPTANCE_SIGTERM_MARKER"):
        from drydock_agents.core.runner import Runner

        original_stop = Runner.stop_retention

        async def observed_stop(self):
            dispatch = asyncio.current_task()
            assert dispatch is not None

            async def notify_cancellation():
                while not dispatch.cancelling():
                    await asyncio.sleep(0.005)
                Path(sigterm_marker_env).touch()

            monitor = asyncio.create_task(notify_cancellation())
            try:
                await original_stop(self)
            finally:
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)

        Runner.stop_retention = observed_stop

    import cli_entry

    cli_entry.main()


if __name__ == "__main__":
    main()
