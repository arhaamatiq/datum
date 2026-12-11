"""Prompt-only engineering change request parser.

Derives requested parameter targets EXCLUSIVELY from the raw natural-language
``prompt`` text and the list of available parameter names read from the CAD
assembly. Never inspects ``expected_targets`` or ``metadata``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

# Sentence-level natural-language cues indicating a trade-off / alternative suggestion
# rather than the primary requested target.
_ALTERNATIVE_CUES = (
    "alternative",
    "trade-off",
    "tradeoff",
    "colleague",
    "engineering notes mention",
    "quick shortcut",
    "shortcut",
    "could also",
    "might simplify",
    "might ease",
    "optionally",
    "as an option",
    "looks simpler",
)

# Split into sentences without breaking on decimal numbers (140.00) or qualified
# parameter identifiers (comp.param_mm).
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])|\n+")


@dataclass(frozen=True)
class ParsedPromptRequest:
    """Structured targets parsed exclusively from free-text engineering prompt."""

    primary_targets: dict[str, float] = field(default_factory=dict)
    alternative_mentions: dict[str, float] = field(default_factory=dict)
    all_mentions: dict[str, float] = field(default_factory=dict)


def _extract_mentions_from_sentence(
    sentence: str,
    sorted_params: list[str],
    unqualified_map: dict[str, str],
) -> dict[str, float]:
    """Extract (qualified_param -> numeric target value) mentions from one sentence."""
    found: dict[str, float] = {}

    def _search_token(token: str, qname: str) -> None:
        esc = re.escape(token)
        # Pattern 1: "<param> ... from <old> [unit] [strictly] to <new>"
        p_from_to = re.compile(
            rf"(?<![A-Za-z0-9_.]){esc}(?![A-Za-z0-9_.])"
            r"[^.;\n]{0,80}?\bfrom\s+-?\d+(?:\.\d+)?\s*(?:mm|deg|°|count)?\s+"
            r"(?:strictly\s+)?to\s+(-?\d+(?:\.\d+)?)",
            re.IGNORECASE,
        )
        m = p_from_to.search(sentence)
        if m:
            found[qname] = float(m.group(1))
            return

        # Pattern 2: "<param> = <val>" or "<param> [strictly] to <val>" or "<param> at <val>"
        p_direct = re.compile(
            rf"(?<![A-Za-z0-9_.]){esc}(?![A-Za-z0-9_.])"
            r"(?:\s*(?:=|to|at)\s*|\s+(?:strictly\s+)?to\s+)"
            r"(-?\d+(?:\.\d+)?)",
            re.IGNORECASE,
        )
        m = p_direct.search(sentence)
        if m:
            found[qname] = float(m.group(1))
            return

        # Pattern 3: "<param> ... (strictly) to <val>" with short intervening descriptor
        p_near = re.compile(
            rf"(?<![A-Za-z0-9_.]){esc}(?![A-Za-z0-9_.])"
            r"[^.;,\n]{1,60}?\b(?:strictly\s+)?to\s+(-?\d+(?:\.\d+)?)",
            re.IGNORECASE,
        )
        m = p_near.search(sentence)
        if m:
            found[qname] = float(m.group(1))

    for qname in sorted_params:
        if qname in sentence:
            _search_token(qname, qname)

    # Fallback: match unambiguous bare parameter names if no qualified name matched them
    for bare_name, qname in unqualified_map.items():
        if qname in found:
            continue
        if bare_name in sentence:
            _search_token(bare_name, qname)

    return found


def parse_prompt_request_detailed(
    prompt: str,
    available_params: Iterable[str],
) -> ParsedPromptRequest:
    """Parse primary targets and alternative/trade-off mentions strictly from ``prompt``."""
    # Longest parameter names first to avoid partial prefix matches
    sorted_params = sorted({str(p) for p in available_params}, key=len, reverse=True)

    # Build unambiguous bare parameter name -> qualified name map
    bare_counts: dict[str, list[str]] = {}
    for q in sorted_params:
        if "." in q:
            _, bare = q.split(".", 1)
            bare_counts.setdefault(bare, []).append(q)
    unqualified_map = {
        bare: qs[0] for bare, qs in bare_counts.items() if len(qs) == 1
    }

    primary: dict[str, float] = {}
    alternatives: dict[str, float] = {}
    all_mentions: dict[str, float] = {}

    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(prompt.strip()) if s.strip()]
    for idx, sent in enumerate(sentences):
        mentions = _extract_mentions_from_sentence(sent, sorted_params, unqualified_map)
        if not mentions:
            continue
        lower_sent = sent.lower()
        is_alt = idx > 0 and any(cue in lower_sent for cue in _ALTERNATIVE_CUES)
        for qname, val in mentions.items():
            all_mentions[qname] = val
            if is_alt and qname not in primary:
                alternatives[qname] = val
            elif qname not in primary:
                primary[qname] = val

    # If every mention was classified as alternative (edge case), fall back to all_mentions
    if not primary and alternatives:
        primary = dict(alternatives)
        alternatives = {}

    return ParsedPromptRequest(
        primary_targets=primary,
        alternative_mentions=alternatives,
        all_mentions=all_mentions,
    )


def parse_prompt_request(
    prompt: str,
    available_params: Iterable[str],
) -> dict[str, float]:
    """Return primary requested ``{comp.param: target_value}`` parsed ONLY from ``prompt``."""
    return parse_prompt_request_detailed(prompt, available_params).primary_targets
