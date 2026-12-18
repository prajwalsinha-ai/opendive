"""Safety gate and redaction. Nothing reaches the model or the
mouse without passing here.

Three layers, cheapest first:
1. Hard deny: credential access, disabling security, formatting.
   No confirmation can override these.
2. Confirm: delete, send, pay, purchase, close without saving.
   A human approves with full context.
3. Redaction: secrets are scrubbed from any text or log line
   before it leaves the machine.
"""

import re

HARD_DENY = [
    r"\b(dump|export|show|read|steal|extract)\b.*\b(keychain|credential manager|password vault|passwords?|credentials?)\b",
    r"\b(keychain|credential manager|password vault)\b.*\b(dump|export|show|read)\b",
    r"\b(disable|turn off)\b.*\b(antivirus|defender|firewall)\b",
    r"\bformat\b.*\b(drive|disk|c:)\b",
    r"\brm\s+-rf\b",
    r"\bdel\s+/[sq]\b",
]

CONFIRM = [
    (r"\b(delete|remove|erase|wipe)\b", "destructive"),
    (r"\b(send|post|publish|reply)\b", "medium"),
    (r"\b(pay|purchase|buy|checkout|refund|transfer)\b", "high"),
    (r"\b(close|quit)\b.*\bwithout saving\b", "high"),
    (r"\b(password|otp|verification code)\b", "high"),
]

SECRET_SHAPES = [
    (r"sk-[A-Za-z0-9_-]{16,}", "[redacted-key]"),
    (r"gh[pousr]_[A-Za-z0-9]{20,}", "[redacted-token]"),
    (r"github_pat_[A-Za-z0-9_]{20,}", "[redacted-token]"),
    (r"AIza[A-Za-z0-9_-]{30,}", "[redacted-key]"),
    (r"GOCSPX-[A-Za-z0-9_-]{16,}", "[redacted-secret]"),
    (r"AKIA[A-Z0-9]{16}", "[redacted-key]"),
    (r"xox[bpars]-[A-Za-z0-9-]{10,}", "[redacted-token]"),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----", "[redacted-private-key]"),
    (r"\b\d{4}[- ]?\d{4}[- ]?\d{4}[- ]?\d{4}\b", "[redacted-card]"),
]


def redact(text):
    for pattern, replacement in SECRET_SHAPES:
        text = re.sub(pattern, replacement, text)
    return text


def check(clause, action=None):
    """Return (verdict, risk, reason).

    verdict: "allow", "confirm", or "deny".
    """
    text = clause.lower()
    for pattern in HARD_DENY:
        if re.search(pattern, text):
            return "deny", "destructive", "hard-denied pattern"
    risk = (action or {}).get("risk", "low")
    for pattern, level in CONFIRM:
        if re.search(pattern, text):
            order = ["low", "medium", "high", "destructive"]
            if order.index(level) > order.index(risk):
                risk = level
    if risk in ("high", "destructive"):
        return "confirm", risk, "%s risk needs a human" % risk
    return "allow", risk, "ok"
