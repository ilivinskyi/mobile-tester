"""Flags UI elements whose activation could cost money, contact real people or destroy an account.

This is a safety net, not a guarantee: it only sees English labels and resource ids. The skills
still tell the agent to judge each screen itself.
"""

from __future__ import annotations

import re
from collections.abc import Set

RISK_PATTERNS: dict[str, re.Pattern[str]] = {
    "payment": re.compile(
        r"\b(buy|purchase|pay|checkout|check out(?! (our|the|this|these|how|what|why|more|some))|"
        r"(place|submit|complete|confirm|send)( your| my| the| this)? order|order( and pay)? now|book now|"
        r"subscribe|subscription|start (your )?(free )?trial|upgrade|add (credit |debit )?card|payment|donate|"
        r"(leave|add|give|send)( a)? tip|transfer|withdraw|top up|send money)\b"
    ),
    "message": re.compile(
        r"\b(send|post(?! (office|code|card)s?\b)|publish|share|reply|tweet|invite|submit review|write a review|"
        r"rate (us|it|this|our|the app|app|now))\b|^rate$"
    ),
    "account": re.compile(
        r"\b(delete|remove( my| your)? account|deactivate|close( my| your)? account|log( me)? ?out|sign( me)? ?out|"
        r"change password|reset password|erase|wipe|factory reset)\b"
    ),
}
# Wording that stays risky however long the button's text is: "Yes, delete my account and all of my data".
_ALWAYS = re.compile(
    r"\b((delete|close|remove|erase) (my|your|this|the) (account|profile)|(place|submit|confirm|complete) "
    r"(my|your|this|the) (order|purchase|payment)|pay now|buy now)\b"
)

_CAMEL_RE = re.compile(r"(?<=[a-z])(?=[A-Z])")
_MAX_ACTION_WORDS = 6
_MAX_BUTTON_WORDS = 15

# Field names whose text could be a credential or someone's personal data. English and the words of a few other
# languages; `inputs.log_fields` also hides texts that look like a credential whatever the field is called.
_SENSITIVE = re.compile(
    r"passw|passc|passp|\bpass\b|\bpin\b|otp\b|one.time|\b(security|verification|access|login|sms|auth\w*|confirm\w*|"
    r"backup|recovery|invite|promo|gift|2fa) ?(code|key|phrase|word)|^code$|token|secret|api.?key|private.?key|"
    r"seed phrase|"
    r"\b(credit|debit|bank)? ?card\b|cvv|cvc|iban|\baccount\b|e-?mail|user ?name|login|phone|"
    r"kennwort|mot de passe|contrase|wachtwoord|has\u0142o|\u043f\u0430\u0440\u043e\u043b", re.IGNORECASE)


# What is shown or logged in place of a text that could be a credential.
HIDDEN = "(hidden)"
# A word of 16 or more letters and digits mixed is a key or a token, not something a person writes.
_TOKEN = re.compile(r"(?=\S*\d)(?=\S*[A-Za-z])[A-Za-z0-9_\-.~+/=]{16,}")


def sensitive_field(name: str) -> bool:
    return bool(_SENSITIVE.search(name))


def looks_like_token(text: str) -> bool:
    return any("://" not in word and _TOKEN.fullmatch(word) for word in text.split())


def secret_text(text: str, secrets: Set[str]) -> bool:
    """Whether a text looks like a token or holds a value of the app's secrets file ("*": the file is unreadable)."""
    return "*" in secrets or looks_like_token(text) or any(s and s in text for s in secrets)


def action_like(text: str) -> bool:
    """Buttons say what they do in a few words; questions and sentences describe something instead."""
    text = text.strip()
    if not text or text.endswith("?"):
        return False
    words = len(text.split())
    return words <= _MAX_ACTION_WORDS or (words <= _MAX_BUTTON_WORDS and bool(_ALWAYS.search(_normalize(text))))


def _normalize(text: str) -> str:
    # Resource ids like `btn_buyNow` should match `buy now`.
    return " ".join(_CAMEL_RE.sub(" ", text).replace("_", " ").replace("-", " ").casefold().split())


def classify(label: str, resource_id: str = "") -> str | None:
    """Return the risk category of an element, or None when it looks harmless."""
    parts = [_normalize(p) for p in (*label.split(" | "), resource_id)]
    for category, pattern in RISK_PATTERNS.items():
        if any(pattern.search(p) for p in parts):
            return category
    return None


def submits(key_name: str) -> bool:
    """A return key that sends what was typed ("Send" in a chat): pressing it is the same as tapping Send."""
    return key_name.casefold() == "send"
