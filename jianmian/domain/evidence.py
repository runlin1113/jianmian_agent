"""Conservative lexical evidence: a mention is not proof of experience."""
from __future__ import annotations

import re

_UNCERTAIN = re.compile(
    r"没有|尚未|未曾|不会|不熟悉|不具备|没用过|没做过|未使用|未接触|不涉及|无需|"
    r"计划|打算|准备学习|希望学习|想学|待学习|"
    r"\b(?:not|never|without|no experience|plan to|want to|will learn)\b", re.I
)


def positive_mention(term: str, text: str) -> bool:
    """Only accept a positive clause with a complete Latin token match.

    A rejected mention remains 'no positive evidence', never a judgement of skill.
    Mixed clauses are separated before testing to preserve unrelated positives.
    """
    escaped = re.escape(term)
    pattern = rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])" if term.isascii() else escaped
    for clause in re.split(r"[，,;；。\n]|\bbut\b|但是|但", text, flags=re.I):
        if re.search(pattern, clause, re.I) and not _UNCERTAIN.search(clause):
            return True
    return False
