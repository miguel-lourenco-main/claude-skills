#!/usr/bin/env python3
"""Which Claude Code account this session runs under, and what its plan allows.

Two facts the router needs and Claude Code does not hand to hooks directly:

- the config folder: `$CLAUDE_CONFIG_DIR` when set (a second account, e.g. a `claude-work` alias
  with `CLAUDE_CONFIG_DIR=~/.claude-work`), else `~/.claude`. Settings, transcripts and this
  plugin's per-account state live there.
- the plan: read from the account profile Claude Code caches in `.claude.json` (inside the config
  folder when `CLAUDE_CONFIG_DIR` is set, else `~/.claude.json`). Only plan fields are read:
  organizationType, organizationRateLimitTier, planDisplayName, seatTier, billingType and the
  extra-usage flags. Nothing here touches the network.

The plan decides how Fable is paid for (policy/plans.json): usage credits on Pro and Team
standard seats, a share of the weekly limit on Max, Ultra and Team premium seats, API rates under
an API key or usage-based Enterprise.

CLI: `account.py` prints the detected account as JSON (no names, emails or ids).
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get("CLAUDE_PLUGIN_ROOT", Path(__file__).resolve().parent.parent))
PLANS_FILE = ROOT / "policy" / "plans.json"


def config_dir():
    """The active Claude Code config folder."""
    d = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(d).expanduser() if d else Path.home() / ".claude"


def is_default_config():
    """True for ~/.claude, whether or not CLAUDE_CONFIG_DIR names it explicitly."""
    return not os.environ.get("CLAUDE_CONFIG_DIR") or config_dir().resolve() == (Path.home() / ".claude").resolve()


def profile_file():
    d = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(d).expanduser() / ".claude.json" if d else Path.home() / ".claude.json"


def classify(oauth, api_key_set=False):
    """Plan key from the cached oauthAccount profile: pro, max, ultra, team-premium,
    team-standard, enterprise, free, api or unknown."""
    if api_key_set:
        return "api"
    if not isinstance(oauth, dict) or not oauth:
        return "unknown"
    org = str(oauth.get("organizationType") or "").lower()
    tier = str(oauth.get("organizationRateLimitTier") or oauth.get("userRateLimitTier") or "").lower()
    label = str(oauth.get("planDisplayName") or "").lower()
    seat = str(oauth.get("seatTier") or "").lower()
    if "ultra" in label or "20x" in tier:
        return "ultra"  # Max 20x was renamed Ultra; old profiles keep the claude_max type
    if "max" in org or "max" in label or "5x" in tier:
        return "max"
    if "pro" in org or label == "pro":
        return "pro"
    if "team" in org:
        return "team-premium" if "premium" in seat else "team-standard"
    if "enterprise" in org:
        return "enterprise"
    if "free" in org:
        return "free"
    return "unknown"


def plans():
    try:
        return json.loads(PLANS_FILE.read_text())["plans"]
    except (OSError, ValueError, KeyError):
        return {}


def detect():
    """{"plan", "label", "config_dir", "credits", "api_key_set", "profile"} for this session."""
    try:
        raw = json.loads(profile_file().read_text())
    except (OSError, ValueError):
        raw = {}
    oauth = raw.get("oauthAccount") or {} if isinstance(raw, dict) else {}
    api_key_set = bool(os.environ.get("ANTHROPIC_API_KEY"))
    plan = classify(oauth, api_key_set)
    if oauth.get("hasExtraUsageEnabled") is False or raw.get("cachedExtraUsageDisabledReason"):
        credits = f"off ({raw.get('cachedExtraUsageDisabledReason') or 'disabled'})"
    elif oauth.get("hasExtraUsageEnabled"):
        credits = "on"
    else:
        credits = "unknown"
    return {
        "plan": plan,
        "label": plans().get(plan, {}).get("label", plan),
        "config_dir": str(config_dir()),
        "credits": credits,
        "api_key_set": api_key_set,
        "subscription_plan": classify(oauth) if api_key_set else plan,
        "profile": str(profile_file()) if oauth else None,
    }


def policy_note(acct=None):
    """The per-account paragraph session_start.py appends to the routing policy."""
    acct = acct or detect()
    p = plans().get(acct["plan"]) or plans().get("unknown", {})
    lines = [f"\n## This account: {p.get('label', acct['plan'])} (config folder {acct['config_dir']})\n"]
    lines += [f"- {line}" for line in p.get("notes", [])]
    if p.get("fable") == "credits":
        if acct["credits"].startswith("off"):
            lines.append(f"- Usage credits are {acct['credits']} on this account, so a Fable request will be "
                         "refused or blocked until the user adds credits.")
        elif acct["credits"] == "on":
            lines.append("- Usage credits are on: Fable turns will be charged to them.")
    elif p.get("fable") == "quota" and acct["credits"].startswith("off"):
        lines.append(f"- Usage credits are {acct['credits']}: past a limit, work stops until it resets, so "
                     "do not spend the Fable limit on work Opus 5.5 does well.")
    if acct["api_key_set"] and acct["subscription_plan"] not in ("api", "unknown"):
        lines.append("- ANTHROPIC_API_KEY is set, so Claude Code bills this session at API rates instead "
                     f"of the {plans().get(acct['subscription_plan'], {}).get('label', 'subscription')} plan. "
                     "Tell the user once; unsetting it returns to the plan.")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    print(json.dumps(detect(), indent=2))
    if "--note" in sys.argv:
        print(policy_note())
