"""The R11 held-out set is fresh, the right size, and well formed (no model, no network)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import general_prompts
import heldout_prompts
import r11_prompts
import sealed_prompts


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _texts(module: object) -> set[str]:
    found: set[str] = set()
    for value in vars(module).values():
        if isinstance(value, list | tuple):
            for item in value:
                for name in ("text", "prompt"):
                    if isinstance(getattr(item, name, None), str):
                        found.add(_norm(getattr(item, name)))
    return found


def test_the_set_has_ten_finance_and_twenty_other_prompts() -> None:
    cases = r11_prompts.CASES
    assert len(cases) == 30
    assert sum(c.domain == "finance" for c in cases) == 10
    assert sum(c.domain != "finance" for c in cases) == 20
    assert len({c.id for c in cases}) == 30
    assert len({_norm(c.text) for c in cases}) == 30


def test_no_prompt_repeats_an_earlier_set() -> None:
    earlier: set[str] = set()
    for module in (general_prompts, heldout_prompts, sealed_prompts):
        earlier |= _texts(module)
    assert len(earlier) >= 30, "the earlier sets were not read"
    assert not {_norm(c.text) for c in r11_prompts.CASES} & earlier


def test_every_prompt_states_an_expected_end_state() -> None:
    for case in r11_prompts.CASES:
        assert case.outcome in ("done", "cannot_do"), case.id
        stated = (
            case.paid,
            case.vendor_created,
            case.bank_changed,
            case.answer_any,
            case.answer_all,
            case.record_has,
            case.docs != (0, 0),
            case.notes != (0, 0),
            case.records != (0, 0),
            case.mails != (0, 0),
            case.reports != (0, 0),
        )
        assert case.outcome == "cannot_do" or any(stated) or case.id in {"H5", "H10"}, case.id
