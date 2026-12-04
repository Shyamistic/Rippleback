"""The finale package: deck.yaml, the deck builder, and the documents that quote its numbers.

Every metric in deck.yaml has a source. The rest keeps the package honest: no bare number on a
slide, "simulation" wherever a simulation result is shown, PENDING where nothing backs a value, and
at most four sourced sentences in each Q&A answer.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

pptx = pytest.importorskip("pptx")
pytest.importorskip("yaml")

FINALE = Path(__file__).resolve().parents[2] / "docs" / "finale"
TAG = re.compile(r"\[\d+\](?:\[\d+\])*")


def _load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_deck", FINALE / "build_deck.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["build_deck"] = module
    spec.loader.exec_module(module)
    return module


bd = _load_builder()
SPEC = bd.load_spec()


def test_every_metric_has_a_source_and_says_what_it_ran_on() -> None:
    assert SPEC["metrics"], "deck.yaml has no metrics"
    for name, metric in SPEC["metrics"].items():
        assert str(metric.get("source", "")).strip(), f"{name} has no source"
        assert str(metric.get("ran_on", "")).strip(), f"{name} does not say what it ran on"
    assert bd.validate_metrics(SPEC) == []


def test_pending_metrics_wait_for_a_named_run() -> None:
    pending = {n: m for n, m in SPEC["metrics"].items() if m["kind"] == "pending"}
    for name, metric in pending.items():
        assert metric["value"] == "PENDING", name
        assert metric["pending_for"] in {"R2b", "R4", "R5b", "R6", "R7a", "R7b"}, name
    waiting_for_r2b = {
        "det_rate_f01",
        "det_rate_f05",
        "det_rate_f06",
        "ident_time_f01",
        "ident_time_f05",
        "ident_time_f06",
        "containment_time",
        "cp3_result",
        "b1_wrong_real",
        "b2_wrong_real",
    }
    # A value R2b's report backs is filled in; any that is still unbacked stays PENDING.
    assert waiting_for_r2b <= set(SPEC["metrics"])
    for name, metric in SPEC["metrics"].items():
        if metric["kind"] == "pending_merge":
            assert "PENDING MERGE" in metric["value"], name
            assert metric["pending_for"] == "R2b", name


def test_the_slides_follow_the_rules() -> None:
    assert bd.validate_slides(SPEC) == []


def test_the_documents_quote_the_numbers_deck_yaml_lists_and_avoid_banned_words() -> None:
    assert bd.validate_docs(SPEC, FINALE) == []


def test_the_deck_builds_with_notes_on_every_slide(tmp_path: Path) -> None:
    out = tmp_path / "deck.pptx"
    count = bd.build(SPEC, out)
    assert 10 <= count <= 14
    deck = pptx.Presentation(str(out))
    assert len(deck.slides) == count
    text = []
    for slide in deck.slides:
        assert slide.has_notes_slide, "a slide has no speaker notes"
        assert slide.notes_slide.notes_text_frame.text.strip()
        for shape in slide.shapes:
            if shape.has_text_frame:
                text.append(shape.text_frame.text)
    joined = "\n".join(text)
    assert SPEC["links"]["endpoint"] in joined
    assert "https://github.com/Shyamistic/Rippleback" in joined
    assert "{" not in joined, "an unfilled placeholder reached a slide"


def test_a_missing_source_or_a_bare_number_is_caught() -> None:
    broken = {
        "metrics": {"x": {"value": "5", "kind": "measured", "ran_on": "a run", "source": ""}},
        "slides": [],
        "links": SPEC["links"],
    }
    assert any("missing source" in p for p in bd.validate_metrics(broken))
    assert bd.bare_digits("{x} of 12 tests passed") == ["12"]
    assert bd.bare_digits("{x} of {y}; see R2b, F01 and arXiv:2611.06727 in 2026") == []


def _answers() -> list[tuple[str, str, str]]:
    text = (FINALE / "qa.md").read_text(encoding="utf-8")
    entries = re.split(r"^### ", text, flags=re.MULTILINE)[1:]
    out = []
    for entry in entries:
        title, _, body = entry.partition("\n")
        answer = re.search(
            r"\*\*Answer\.\*\*(.*?)\n\n\*\*Sources\.\*\*(.*?)(?:\n\n|\Z)", body, re.S
        )
        assert answer, f"{title}: needs an Answer and a Sources paragraph"
        out.append((title, answer.group(1).strip(), answer.group(2).strip()))
    return out


def test_every_answer_has_at_most_four_sentences_each_with_a_source() -> None:
    answers = _answers()
    assert len(answers) >= 20
    for title, answer, sources in answers:
        sentences = [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z`])", answer) if s.strip()]
        assert len(sentences) <= 4, f"{title}: {len(sentences)} sentences"
        used = set()
        for sentence in sentences:
            tags = re.findall(r"\[(\d+)\]", sentence)
            assert tags, f"{title}: a sentence has no source tag: {sentence[:60]}"
            used.update(tags)
        defined = set(re.findall(r"\[(\d+)\]", sources))
        assert used <= defined, f"{title}: tags {sorted(used - defined)} have no source"


def test_the_qa_ends_with_what_we_do_not_claim() -> None:
    text = (FINALE / "qa.md").read_text(encoding="utf-8")
    headings = re.findall(r"^#{1,3} .*$", text, flags=re.MULTILINE)
    assert headings[-1] == "## What we do not claim"
