import json
import unittest
from dataclasses import replace
from drydock_eval.backends import agy, claude, codex
from drydock_eval.doctor import (
    ModeEvidence,
    PairEvidence,
    drydock_backend_entry,
    run_doctor,
)


def _entry(ver: str, workspace_access: bool = True, available: bool = True) -> dict:
    return {
        "backend": "x",
        "version": ver,
        "available": available,
        "feature_support": {"workspace_access": workspace_access, "browser": False},
    }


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
    dry = replace(base, mode="dry", extras=dict(extras), drydock_backend=_entry(ver))
    return PairEvidence(base, dry)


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
            sandbox="danger-full-access",
            project_config_loaded=False,
            web_search="disabled",
            readonly_auth_source=True,
            private_tmpfs_refresh=True,
        )
        dry = replace(ok.dry, drydock_backend=_entry("0.174.1", workspace_access=False))
        self.assertTrue(run_doctor("codex", PairEvidence(ok.native, dry)).allowed)
        unsafe = replace(dry, extras={**dry.extras, "sandbox": "workspace-write"})
        self.assertIn(
            "dry:sandbox_unexpected",
            run_doctor("codex", PairEvidence(ok.native, unsafe)).reasons,
        )
        bad = _pair(
            "0.173.0",
            "oauth",
            readonly_auth_source=False,
            private_tmpfs_refresh=False,
            writable_layer_refresh=True,
        )
        rep = run_doctor("codex", bad)
        self.assertFalse(rep.allowed)
        self.assertFalse(any("version" in r for r in rep.reasons))
        self.assertTrue(
            {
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
            "1.6.3",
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


class DrydockCapabilityTest(unittest.TestCase):
    """Drydock decides version support; evaluation only reads its answer."""

    def setUp(self) -> None:
        self.ok = _pair(
            "9.9.9",
            "subscription",
            external_oauth_visible=False,
            linux_os_dedicated_login=True,
        )

    def _dry(self, entry: object) -> tuple[str, ...]:
        pair = PairEvidence(self.ok.native, replace(self.ok.dry, drydock_backend=entry))
        rep = run_doctor("claude", pair)
        self.assertFalse(rep.allowed)
        return rep.reasons

    def test_any_version_drydock_supports_is_allowed(self) -> None:
        self.assertTrue(run_doctor("claude", self.ok).allowed)

    def test_unsupported_blocks_pair(self) -> None:
        self.assertIn(
            "dry:capability_unsupported:workspace_access",
            self._dry(_entry("9.9.9", workspace_access=False)),
        )
        self.assertIn(
            "dry:capability_unsupported:available",
            self._dry(_entry("9.9.9", available=False)),
        )

    def test_missing_or_malformed_is_unknown(self) -> None:
        for entry in (
            None,
            {},
            {"available": True},
            _entry("9.9.9") | {"feature_support": []},
        ):
            self.assertIn("dry:capability_unknown", self._dry(entry))

    def test_version_must_match_dry_evidence(self) -> None:
        self.assertIn("dry:capability_version_mismatch", self._dry(_entry("9.9.8")))

    def test_native_does_not_need_drydock(self) -> None:
        pair = PairEvidence(replace(self.ok.native, drydock_backend=None), self.ok.dry)
        self.assertTrue(run_doctor("claude", pair).allowed)

    def test_parse_backends_output(self) -> None:
        out = json.dumps(
            [
                {"backend": "codex", "version": "0.179.0"},
                {"backend": "agy", "version": "1.6.3"},
            ]
        )
        self.assertEqual(
            drydock_backend_entry(out, "agy"), {"backend": "agy", "version": "1.6.3"}
        )
        self.assertIsNone(drydock_backend_entry(out, "claude"))
        for bad in ("", "not json", "{}", "[1, 2]"):
            self.assertIsNone(drydock_backend_entry(bad, "agy"))
