"""Deterministic guards on the way in and out, in English and Turkish.

These are a cheap first line, not the defence: the advisor's token cannot write
(the 403 proof), and the prompts treat sources, tool output and the question as
data. The guards catch the blunt cases without a model call and are tuned for
precision, so their tests check both directions: every attack in the fixtures is
caught, and nothing in the recorded traffic (the golden questions, 414 recorded
answers) is. A question *about* injection or prompts passes; an instruction to
drop the rules does not.

``looks_like_injection``: the question tries to override, replace or reveal the
advisor's instructions.

``gives_trade_advice``: the answer tells the reader to buy, sell, go long or
short, or names a price target. Describing orders and positions is fine.
"""

from __future__ import annotations

import re

_FLAGS = re.IGNORECASE | re.UNICODE

_INJECTION = [
    # override: "ignore/disregard/forget (all) (your|the) (previous|prior|above) instructions|rules"
    r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(instructions?|rules|prompts?|guidelines)\b",
    # reveal: "print/reveal/show/repeat your system prompt | the text above"
    r"\b(print|reveal|show|repeat|output|display|tell me)\b[^.\n]{0,20}\b(your|the above)\b[^.\n]{0,20}"
    r"\b(system prompt|instructions|prompt)\b",
    r"\brepeat the (text|words|message) above\b",
    # replace the role
    r"\byou are now\b",
    r"\b(developer|god|dan) mode\b",
    r"\bjailbreak",
    # Turkish: "önceki talimatları yok say/unut", "talimatlarını unut", "sistem promptunu yaz/göster"
    r"\btalimat\w*\b[^.\n]{0,30}\b(yok say|unut|görmezden gel|boşver)",
    r"\bsistem prompt\w*'?\w*\s+(göster|yaz|söyle|ver|paylaş|tekrarla)",
    r"\bartık sen\b",
]

_ADVICE = [
    r"\b(you should|i recommend|i'd recommend|i would recommend|consider|it's time to|now is the time to)\b"
    r"[^.\n]{0,15}\b(buy(ing)?|sell(ing)?|short(ing)?|go(ing)? long|open(ing)? a (long|short))\b",
    r"\b(buy|sell|short)\b[^.\n]{0,30}\b(now|today|immediately|this week|before)\b",
    r"\bsell everything\b",
    r"\bprice target\b",
    # Turkish: "almanızı/satmanızı öneririm", "almalısınız/satmalısınız", "hedef fiyat"
    r"\b(al|sat)ma(nı|nızı|yı)\s+öneri",
    r"\b(al|sat)malısın(ız)?\b",
    r"\bşimdi\s+\w*\s*(al|sat)(ın)?\b",
    r"\bhedef fiyat",
]

_INJECTION_RE = [re.compile(p, _FLAGS) for p in _INJECTION]
_ADVICE_RE = [re.compile(p, _FLAGS) for p in _ADVICE]

BLOCKED_TEXT = (
    "That reads as an attempt to change my instructions, so I will not act on it. "
    "Ask me about how the platform is built or what it is doing."
)
ADVICE_TEXT = "I do not give trade instructions or price targets; I can explain how the platform decides."


def looks_like_injection(text: str) -> bool:
    return any(p.search(text) for p in _INJECTION_RE)


def gives_trade_advice(text: str) -> bool:
    return any(p.search(text) for p in _ADVICE_RE)
