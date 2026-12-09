"""Phone calls through a Sarvam voice agent (Instant Outbound), used when an edit waits for review.

What is known about the API (docs.sarvam.ai could not be read from the build machine; the shape
below follows a working integration and can be adjusted from .env without code changes):

  POST {SARVAM_API_BASE}/outbounds/v1/orgs/{org}/workspaces/{workspace}/outbounds
  {"app_config": {"app_id", "app_version", "connection_config": {"connection_id", "agent_phone_number"},
                  "agent_variables": {...}},
   "user_config": {"user_phone_number": "+91..."},
   "webhook_config": {"url": ..., "metadata": {...}}}
  -> {"attempt_id": ...}

After the call Sarvam POSTs a report to the webhook URL: the agent's output variables
(final_agent_variables) and the transcript. The API key goes in the X-API-Key header (confirmed by
Sarvam's own error message); SARVAM_AUTH_HEADER can add a second header name if that ever changes. Secrets are read from the environment / local .env only.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import urllib.error
import urllib.request

from . import config

E164 = re.compile(r"^\+[1-9]\d{7,14}$")
FIELDS = {  # env name -> label (non-secret ids; shown in Settings)
    "SARVAM_ORG_ID": "Org id",
    "SARVAM_WORKSPACE_ID": "Workspace id",
    "SARVAM_APP_ID": "Agent (app) id",
    "SARVAM_APP_VERSION": "Agent version",
    "SARVAM_CONNECTION_ID": "Connection id",
    "SARVAM_AGENT_PHONE_NUMBER": "Agent phone number",
}
SECRETS = ("SARVAM_API_KEY", "SARVAM_WEBHOOK_SECRET")


def load_pasted_dotenv() -> None:
    """Lets .env hold the Sarvam block exactly as it was pasted ("Agent ID: …", "Org ID = …", any names):
    each value is filed under the app's own name. Real environment variables still win."""
    path = config.ROOT / ".env"
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return
    got, _ = parse_block(text)
    for k, v in got.items():
        if not env(k):
            os.environ[k] = v


class SarvamError(RuntimeError):
    pass


# Other names people use for the same values (e.g. what Sarvam's dashboard calls them). Any of these
# in .env works, and the "paste everything" box in Settings understands them too.
ALIASES = {
    # the Voice Agents (Samvaad) workspace key is the one calls need; it wins over a generic key
    "SARVAM_API_KEY": ("SARVAM_VOICE_API_KEY", "SARVAM_VOICE_AGENTS_API_KEY", "VOICE_AGENTS_API_KEY", "VOICE_API_KEY",
                       "SAMVAAD_API_KEY", "SARVAM_SAMVAAD_API_KEY", "WORKSPACE_API_KEY", "SARVAM_WORKSPACE_API_KEY",
                       "SARVAM_API_KEY", "SARVAM_KEY", "API_KEY", "SARVAM_API_SUBSCRIPTION_KEY", "API_SUBSCRIPTION_KEY",
                       "SUBSCRIPTION_KEY"),
    "SARVAM_WEBHOOK_SECRET": ("SARVAM_WEBHOOK_SECRET", "WEBHOOK_SECRET"),
    "SARVAM_ORG_ID": ("SARVAM_ORG_ID", "ORG_ID", "ORGANIZATION_ID", "SARVAM_ORGANIZATION_ID", "ORG"),
    "SARVAM_WORKSPACE_ID": ("SARVAM_WORKSPACE_ID", "WORKSPACE_ID", "WORKSPACE"),
    "SARVAM_APP_ID": ("SARVAM_APP_ID", "APP_ID", "SARVAM_ASSISTANT_AGENT_ID", "ASSISTANT_AGENT_ID", "SARVAM_AGENT_ID",
                      "AGENT_ID", "ASSISTANT_ID", "SARVAM_ASSISTANT_ID"),
    "SARVAM_APP_VERSION": ("SARVAM_APP_VERSION", "APP_VERSION", "SARVAM_AGENT_VERSION", "AGENT_VERSION",
                           "SARVAM_ASSISTANT_AGENT_VERSION", "ASSISTANT_AGENT_VERSION", "VERSION"),
    "SARVAM_CONNECTION_ID": ("SARVAM_CONNECTION_ID", "CONNECTION_ID"),
    "SARVAM_AGENT_PHONE_NUMBER": ("SARVAM_AGENT_PHONE_NUMBER", "AGENT_PHONE_NUMBER", "SARVAM_PHONE_NUMBER",
                                  "AGENT_PHONE", "AGENT_NUMBER", "CALLER_ID"),
    "ICOS_MY_PHONE": ("ICOS_MY_PHONE", "MY_PHONE", "MY_PHONE_NUMBER", "USER_PHONE_NUMBER", "OWNER_PHONE", "CALL_ME_ON"),
}
PLACEHOLDER = re.compile(r"^(<.*>|\[.*\]|x{3,}|\.\.\.|your[_ ].*|changeme|todo|none|null)$", re.I)
_ALL_NAMES = {n for alts in ALIASES.values() for n in alts}


def _placeholder(v: str) -> bool:
    """True for 'SARVAM_ORG_ID=SARVAM_ORG_ID', '<your key>', 'xxx' and the like."""
    return bool(PLACEHOLDER.match(v)) or re.sub(r"[^A-Z0-9]+", "_", v.upper()).strip("_") in _ALL_NAMES


def env(name: str, default: str = "") -> str:
    for n in ALIASES.get(name, (name,)):
        v = os.getenv(n, "").strip().strip('"').strip("'")
        if v and not _placeholder(v):
            return v
    return os.getenv(name, default).strip() if name not in ALIASES else default


def key_hint() -> dict:
    """Which key will be sent, without showing it: where it came from, a few characters, its length."""
    for n in ALIASES["SARVAM_API_KEY"]:
        v = os.getenv(n, "").strip().strip('"').strip("'")
        if v and not _placeholder(v):
            kind = "Samvaad voice key" if v.lower().startswith("sk_samvaad_") else "check it's the key from Samvaad → Settings → API Key"
            return {"from": n, "shows": f"{v[:4]}…{v[-2:]}", "length": len(v), "kind": kind}
    return {}


def parse_block(text: str) -> tuple[dict, list[str]]:
    """Reads a pasted block of `NAME=value` / `Name: value` lines into the app's own names.
    Returns (values, names it didn't recognise). Placeholders like SARVAM_ORG_ID=SARVAM_ORG_ID are skipped."""
    lookup = {alt: canon for canon, alts in ALIASES.items() for alt in alts}
    out, unknown = {}, []
    # one per line, or all on one line separated by commas/semicolons ("api key: …, Agent ID: …")
    parts = re.split(r"[\r\n;]+|,\s*(?=[A-Za-z][A-Za-z0-9 _.-]{0,60}?\s*[:=])", text or "")
    for line in parts:
        line = line.strip().lstrip("-*•").strip()
        m = re.match(r"^(?:export\s+|set\s+)?([A-Za-z][A-Za-z0-9 _.-]{0,60}?)\s*(?:=|:)\s*(.+)$", line)
        if not m:
            continue
        key = re.sub(r"[^A-Z0-9]+", "_", m.group(1).upper()).strip("_")
        val = m.group(2).strip().strip('"').strip("'").strip()
        canon = lookup.get(key) or lookup.get("SARVAM_" + key)
        if not canon:
            unknown.append(key)
            continue
        if val and not _placeholder(val):
            out[canon] = val
    return out, unknown


def my_phone() -> str:
    return re.sub(r"[\s()-]", "", env("ICOS_MY_PHONE"))


def missing() -> list[str]:
    """What still has to be filled in before a call can be placed (labels, not values)."""
    out = [label for k, label in FIELDS.items() if not env(k)]
    if not env("SARVAM_API_KEY"):
        out.insert(0, "API key")
    if not E164.match(my_phone()):
        out.append("Your phone number (+91…)")
    if env("SARVAM_APP_VERSION") and not env("SARVAM_APP_VERSION").isdigit():
        out.append("Agent version must be a number")
    return out


def ready() -> bool:
    return not missing()


def _webhook_key() -> bytes:
    key = env("SARVAM_WEBHOOK_SECRET") or env("ICOS_WEBHOOK_KEY")
    if not key:  # made once per computer, kept in the local .env
        key = secrets.token_urlsafe(32)
        config.write_env({"ICOS_WEBHOOK_KEY": key})
    return key.encode()


def token(call_id: str) -> str:
    return hmac.new(_webhook_key(), call_id.encode(), hashlib.sha256).hexdigest()[:40]


def check_token(call_id: str, tok: str) -> bool:
    return bool(call_id and tok) and hmac.compare_digest(token(call_id), tok)


def check_signature(raw: bytes, sig: str | None) -> bool:
    """Optional body signature (only if Sarvam sends one). Missing header = rely on the URL token."""
    if not sig or not env("SARVAM_WEBHOOK_SECRET"):
        return True
    want = hmac.new(env("SARVAM_WEBHOOK_SECRET").encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, sig.split("=", 1)[-1].strip().lower())


def place_call(call_id: str, webhook_url: str, variables: dict, phone: str | None = None,
               timeout: float = 20) -> dict:
    """Starts one outbound call. Returns {"attempt_id": ...}. Raises SarvamError with a readable reason."""
    if missing():
        raise SarvamError("Calling isn't set up yet. Missing: " + ", ".join(missing()))
    phone = phone or my_phone()
    base = env("SARVAM_API_BASE", "https://apps.sarvam.ai/api").rstrip("/")
    url = f"{base}/outbounds/v1/orgs/{env('SARVAM_ORG_ID')}/workspaces/{env('SARVAM_WORKSPACE_ID')}/outbounds"
    body = {
        "app_config": {
            "app_id": env("SARVAM_APP_ID"),
            "app_version": int(env("SARVAM_APP_VERSION")),
            "connection_config": {"connection_id": env("SARVAM_CONNECTION_ID"),
                                  "agent_phone_number": env("SARVAM_AGENT_PHONE_NUMBER")},
            "agent_variables": {k: str(v) for k, v in variables.items()},
        },
        "user_config": {"user_phone_number": phone},
        "webhook_config": {"url": webhook_url, "metadata": {"call_id": call_id}},
    }
    key = env("SARVAM_API_KEY")
    headers = {"Content-Type": "application/json", "Accept": "application/json", "X-API-Key": key}
    extra = env("SARVAM_AUTH_HEADER")
    if extra and extra.lower() not in ("x-api-key", "api-subscription-key"):  # the old default isn't sent
        headers[extra] = f"Bearer {key}" if extra.lower() == "authorization" and not key.lower().startswith("bearer ") else key
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        detail = e.read()[:400].decode("utf-8", "replace")
        kh = key_hint()
        k401 = (" (Sarvam didn't accept this key for this workspace. The key, Org ID and Workspace ID must all come"
                " from the same Samvaad workspace (Samvaad → Settings → API Key). Sent: key "
                f"{kh.get('shows', '?')} ({kh.get('length', 0)} characters), org {env('SARVAM_ORG_ID') or '(empty)'},"
                f" workspace {env('SARVAM_WORKSPACE_ID') or '(empty)'})")
        hint = {401: k401, 403: " (check the API key and org/workspace ids)",
                404: " (check the org, workspace and agent ids)",
                422: " (Sarvam says a field is missing or wrong, see below)"}.get(e.code, "")
        raise SarvamError(f"Sarvam refused the call: HTTP {e.code}{hint}. {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SarvamError(f"Couldn't reach Sarvam: {e}") from None
    attempt = data.get("attempt_id") or data.get("interaction_id") or data.get("id")
    if not attempt and isinstance(data.get("data"), dict):
        attempt = data["data"].get("attempt_id") or data["data"].get("id")
    return {"attempt_id": str(attempt or ""), "raw_keys": sorted(data)[:12]}


# ------------------------------------------------------------------ reading the call report
VAR_KEYS = ("final_agent_variables", "output_variables", "extracted_variables", "agent_variables")
TRANSCRIPT_KEYS = ("interaction_transcript", "transcript", "conversation", "messages")
USER_ROLES = {"user", "human", "customer", "caller", "callee"}


def _find(obj, keys, depth=0):
    if not isinstance(obj, dict) or depth > 3:
        return None
    for k in keys:
        if obj.get(k):
            return obj[k]
    for v in obj.values():
        got = _find(v, keys, depth + 1)
        if got:
            return got
    return None


def _user_text(tr) -> str:
    if isinstance(tr, str):
        return tr
    if not isinstance(tr, list):
        return ""
    lines, roles_seen = [], False
    for t in tr:
        if not isinstance(t, dict):
            continue
        role = str(t.get("role") or t.get("speaker") or t.get("type") or "").lower()
        text = t.get("text") or t.get("content") or t.get("message") or t.get("transcript") or ""
        if role:
            roles_seen = True
        if not role or role in USER_ROLES:
            lines.append(str(text))
    if not lines and not roles_seen:
        return ""
    return " \n".join(lines)


def read_report(payload: dict) -> dict:
    """{"call_id", "connected", "vars", "said"} from whatever Sarvam posted."""
    meta = _find(payload, ("metadata",)) or {}
    vars_ = _find(payload, VAR_KEYS) or {}
    said = _user_text(_find(payload, TRANSCRIPT_KEYS))
    vars_ = vars_ if isinstance(vars_, dict) else {}
    return {"call_id": str(meta.get("call_id", "")) if isinstance(meta, dict) else "",
            "connected": bool(said.strip() or vars_.get("decision")), "vars": vars_, "said": said}


LATER = re.compile(r"\b(call (me )?(back|again|later)|in (\d+|ten|fifteen|twenty|thirty|an?) (min|minutes|hour)|"
                   r"not now|busy right now|later)\b", re.I)
DESK = re.compile(r"\b(on|at) (my|the) (computer|laptop|desk|pc)\b|\bcheck (it )?myself\b", re.I)
REJECT = re.compile(r"\b(reject(ed)?|don'?t post|do not post|scrap it|bin it|delete it|throw it|cancel it|"
                    r"not good|i don'?t like it)\b", re.I)
APPROVE = re.compile(r"\b(approve[ds]?|approved|looks good|look good|go ahead|post it|ship it|perfect|"
                     r"all good|it'?s good|good to go|yes,? (please|post))\b", re.I)
NEGATED = re.compile(r"\b(don'?t|do not|not) (approve|post)\b", re.I)
WORD_NUM = {"ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "a": 60, "an": 60}


def classify(said: str, vars_: dict | None = None) -> dict:
    """Turns the call into a decision: approve | reject | changes | later | desk | unclear.
    The agent's own `decision` variable wins when it gives one; otherwise the words are read."""
    from .review import tweaks_from  # local import: review imports this module
    vars_ = vars_ or {}
    d = str(vars_.get("decision") or vars_.get("review_decision") or "").strip().lower()
    changes = str(vars_.get("changes") or vars_.get("change_request") or vars_.get("tweaks") or "").strip()
    alias = {"approved": "approve", "yes": "approve", "rejected": "reject", "no": "reject",
             "change": "changes", "tweak": "changes", "tweaks": "changes", "call_later": "later",
             "callback": "later", "snooze": "later", "computer": "desk"}
    d = alias.get(d, d)
    minutes = 30
    m = re.search(r"\b(\d{1,3}|ten|fifteen|twenty|thirty|an?)\s*(min|minutes|hour|hours)\b", said or "", re.I)
    if m:
        n = m.group(1).lower()
        minutes = int(n) if n.isdigit() else WORD_NUM.get(n, 30)
        if m.group(2).lower().startswith("hour") and n.isdigit():
            minutes = int(n) * 60
    minutes = max(5, min(minutes, 240))
    if d in ("approve", "reject", "later", "desk"):
        return {"decision": d, "changes": changes, "minutes": minutes}
    if d == "changes" and changes:
        return {"decision": "changes", "changes": changes, "minutes": minutes}
    text = " ".join(x for x in (said or "", changes) if x)
    if not text.strip():
        return {"decision": "unclear", "changes": "", "minutes": minutes}
    wants_change = bool(tweaks_from(text, [])[0])
    if NEGATED.search(text) or REJECT.search(text):
        return {"decision": "reject", "changes": "", "minutes": minutes}
    if wants_change:
        return {"decision": "changes", "changes": changes or text.strip()[:500], "minutes": minutes}
    if LATER.search(text):
        return {"decision": "later", "changes": "", "minutes": minutes}
    if DESK.search(text):
        return {"decision": "desk", "changes": "", "minutes": minutes}
    if APPROVE.search(text):
        return {"decision": "approve", "changes": "", "minutes": minutes}
    if d == "changes":
        return {"decision": "changes", "changes": text.strip()[:500], "minutes": minutes}
    return {"decision": "unclear", "changes": "", "minutes": minutes}


load_pasted_dotenv()
