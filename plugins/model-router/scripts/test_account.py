#!/usr/bin/env python3
"""Hermetic tests for account.py (plan detection, per-account folders) and the Fable cost warning
in advise_prompt.py. Each test points CLAUDE_CONFIG_DIR at a temporary folder with a fake profile.

    python3 scripts/test_account.py
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import account  # noqa: E402

PRO = {"organizationType": "claude_pro", "organizationRateLimitTier": "default_claude_ai",
       "billingType": "stripe_subscription", "hasExtraUsageEnabled": False}
ULTRA = {"organizationType": "claude_max", "organizationRateLimitTier": "default_claude_max_20x",
         "planDisplayName": "Ultra"}
OLD_MAX20 = {"organizationType": "claude_max", "organizationRateLimitTier": "default_claude_max_20x"}
MAX5 = {"organizationType": "claude_max", "organizationRateLimitTier": "default_claude_max_5x"}


class Classify(unittest.TestCase):
    def test_plans(self):
        self.assertEqual(account.classify(PRO), "pro")
        self.assertEqual(account.classify(ULTRA), "ultra")
        self.assertEqual(account.classify(OLD_MAX20), "ultra")
        self.assertEqual(account.classify(MAX5), "max")
        self.assertEqual(account.classify({"organizationType": "claude_team", "seatTier": "premium"}), "team-premium")
        self.assertEqual(account.classify({"organizationType": "claude_team"}), "team-standard")
        self.assertEqual(account.classify({"organizationType": "claude_enterprise"}), "enterprise")
        self.assertEqual(account.classify({}), "unknown")
        self.assertEqual(account.classify(None), "unknown")

    def test_api_key_wins(self):
        self.assertEqual(account.classify(ULTRA, api_key_set=True), "api")

    def test_every_plan_has_notes(self):
        plans = account.plans()
        for key in ("pro", "max", "ultra", "team-premium", "team-standard", "enterprise", "api", "free", "unknown"):
            self.assertIn(key, plans)
            self.assertTrue(plans[key]["notes"])
            self.assertIn(plans[key]["fable"], ("credits", "quota", "api", "none", "unknown"))


class WithProfile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        env["CLAUDE_CONFIG_DIR"] = str(self.dir)
        self.env = mock.patch.dict(os.environ, env, clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write(self, oauth, **extra):
        (self.dir / ".claude.json").write_text(json.dumps({"oauthAccount": oauth, **extra}))

    def test_config_dir_follows_env(self):
        self.assertEqual(account.config_dir(), self.dir)
        self.assertEqual(account.profile_file(), self.dir / ".claude.json")
        self.assertFalse(account.is_default_config())

    def test_decisions_filtered_by_session(self):
        import datetime as dt
        import analyze
        log = self.dir / "decisions.jsonl"
        log.write_text("\n".join(json.dumps({"ts": "2026-11-20T10:00:00", "event": "spawn", "session": s})
                                 for s in ("mine", "theirs", None)))
        day = dt.date(2026, 11, 20)
        self.assertEqual(analyze.collect_decisions(log, day, day)["spawns"], 3)
        self.assertEqual(analyze.collect_decisions(log, day, day, {"mine"})["spawns"], 2)

    def test_detect_pro_out_of_credits(self):
        self.write(PRO, cachedExtraUsageDisabledReason="out_of_credits")
        a = account.detect()
        self.assertEqual((a["plan"], a["credits"]), ("pro", "off (out_of_credits)"))
        note = account.policy_note(a)
        self.assertIn("pay-as-you-go usage credits", note)
        self.assertIn("out_of_credits", note)

    def test_detect_ultra(self):
        self.write(ULTRA)
        a = account.detect()
        self.assertEqual(a["plan"], "ultra")
        self.assertIn("no 5-hour window", account.policy_note(a))

    def test_api_key_note(self):
        self.write(ULTRA)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}):
            a = account.detect()
            self.assertEqual((a["plan"], a["subscription_plan"]), ("api", "ultra"))
            self.assertIn("ANTHROPIC_API_KEY is set", account.policy_note(a))

    def test_missing_profile_is_unknown(self):
        a = account.detect()
        self.assertEqual(a["plan"], "unknown")
        self.assertIn("could not be read", account.policy_note(a))

    def test_fable_warning(self):
        import advise_prompt
        self.write(PRO, cachedExtraUsageDisabledReason="out_of_credits")
        w = advise_prompt.fable_cost_warning("claude-fable-5-2[1m]", {})
        self.assertIn("usage credits", w)
        self.assertIsNone(advise_prompt.fable_cost_warning("claude-fable-5-2", {"fable_warned": True}))
        self.assertIsNone(advise_prompt.fable_cost_warning("claude-opus-5-5", {}))
        self.write(ULTRA)
        self.assertIsNone(advise_prompt.fable_cost_warning("claude-fable-5-2", {}))


if __name__ == "__main__":
    unittest.main(verbosity=1)
