import unittest
from dataclasses import replace
from drydock_eval.backends import agy, claude, codex
from drydock_eval.doctor import ModeEvidence, PairEvidence, run_doctor


def _pair(ver: str, auth: str, **extras: object) -> PairEvidence:
    base = ModeEvidence(
        "native",
        ver,
        auth,
        True,
        True,
        True,
        True,
        True,
        "m",
        "high",
        "rw",
        "sha256:a",
        dict(extras),
    )
    return PairEvidence(base, replace(base, mode="dry", extras=dict(extras)))


class DoctorTest(unittest.TestCase):
    def test_fail_closed_and_unsupported(self) -> None:
        self.assertFalse(run_doctor("claude").allowed)
        self.assertIn("isolation_unverified", run_doctor("claude").reasons)
        self.assertIn("unsupported:other", run_doctor("other").reasons)

    def test_claude_gate_and_usage(self) -> None:
        ok = _pair(
            "2.1.4",
            "subscription",
            external_oauth_visible=False,
            linux_os_dedicated_login=True,
        )
        self.assertTrue(run_doctor("claude", ok).allowed)
        bad = PairEvidence(
            ok.native,
            replace(
                ok.dry,
                auth_kind="api_key",
                config_digest="drift",
                extras={"external_oauth_visible": True},
            ),
        )
        rep = run_doctor("claude", bad)
        self.assertFalse(rep.allowed)
        self.assertTrue(
            {
                "dry:api_key_blocked",
                "dry:external_oauth_leaked",
                "parity_mismatch:config_digest",
            }
            <= set(rep.reasons)
        )
        u = claude.normalize_usage(
            {
                "input_tokens": 10,
                "cache_creation_input_tokens": 5,
                "cache_read_input_tokens": 3,
                "output_tokens": 7,
            },
            version="2.1.4",
        )
        self.assertEqual(
            (u.input_tokens, u.cached_input_tokens, u.status), (18, 3, "ok")
        )
        self.assertEqual(
            claude.normalize_usage({"input_tokens": 10}, version="2.1.4").status,
            "missing",
        )
        self.assertEqual(
            claude.normalize_usage(
                {
                    "input_tokens": 10,
                    "cache_creation_input_tokens": -1,
                    "cache_read_input_tokens": 0,
                },
                version="2.1.4",
            ).status,
            "anomaly",
        )

    def test_codex_gate_and_usage(self) -> None:
        ok = _pair(
            "0.174.1",
            "chatgpt_subscription",
            readonly_auth_source=True,
            private_tmpfs_refresh=True,
        )
        self.assertTrue(run_doctor("codex", ok).allowed)
        bad = _pair(
            "0.173.0",
            "oauth",
            readonly_auth_source=False,
            private_tmpfs_refresh=False,
            writable_layer_refresh=True,
        )
        rep = run_doctor("codex", bad)
        self.assertFalse(rep.allowed)
        self.assertTrue(
            {
                "native:unsupported_version",
                "native:invalid_auth_kind",
                "native:writable_layer_refresh_blocked",
            }
            <= set(rep.reasons)
        )
        u = codex.normalize_usage(
            {"input_tokens": 20, "cached_input_tokens": 8, "output_tokens": 4},
            scope="session",
            fresh_single_turn=True,
            version="0.174.1",
        )
        self.assertEqual(
            (u.input_tokens, u.cached_input_tokens, u.status), (20, 8, "ok")
        )
        self.assertEqual(
            codex.normalize_usage(
                {"input_tokens": 20}, scope="session", fresh_single_turn=False
            ).status,
            "missing",
        )
        self.assertEqual(
            codex.normalize_usage(
                {"input_tokens": 5, "cached_input_tokens": 9},
                scope="session",
                fresh_single_turn=True,
            ).status,
            "anomaly",
        )

    def test_agy_gate_and_usage(self) -> None:
        ok = _pair(
            "1.5.2",
            "subscription",
            keyring_portable=True,
            readonly_external_store=True,
            web_hook_ok=True,
        )
        self.assertTrue(run_doctor("agy", ok).allowed)
        bad = PairEvidence(
            ok.native,
            replace(
                ok.dry,
                auth_kind="api_key",
                refresh_ok=False,
                extras={"keyring_portable": False, "web_hook_ok": False},
            ),
        )
        rep = run_doctor("agy", bad)
        self.assertFalse(rep.allowed)
        self.assertTrue(
            {
                "dry:api_key_blocked",
                "dry:refresh_failed",
                "dry:keyring_not_portable",
                "dry:web_hook_missing",
            }
            <= set(rep.reasons)
        )
        u = agy.normalize_usage(
            {"input_tokens": 10, "cache_read_tokens": 4, "output_tokens": 2},
            scope="round",
            version="1.5.2",
        )
        self.assertEqual(
            (u.input_tokens, u.cached_input_tokens, u.precision, u.status),
            (14, 4, "inferred", "ok"),
        )
        self.assertTrue(
            {"inferred_input_plus_cache_read", "thinking_tokens_attribution_unknown"}
            <= set(u.notes)
        )
