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


def test_no_slide_shows_a_pending_value() -> None:
    """Every value on a slide is backed; an unbacked metric is removed, not shown as PENDING."""
    for key in bd.DECKS:
        for slide in SPEC[key]:
            for template in bd.all_templates(slide):
                for name in bd.placeholders(template):
                    metric = SPEC["metrics"].get(name)
                    if metric is not None:
                        assert metric["kind"] not in ("pending", "pending_merge"), (
                            f"{key}/{slide['id']} uses the unbacked metric {name}"
                        )
    for name, metric in SPEC["metrics"].items():
        if metric["kind"] in ("pending", "pending_merge"):
            assert metric["pending_for"] in {"R2b", "R4", "R5b", "R6", "R7a", "R7b", "R9"}, name


def test_every_metric_a_slide_uses_exists_and_the_core_proof_is_in() -> None:
    used = set()
    for key in bd.DECKS:
        for slide in SPEC[key]:
            for template in bd.all_templates(slide):
                used.update(n for n in bd.placeholders(template) if n in SPEC["metrics"])
    for name in ("cp3_verdicts", "b1_wrong_real", "b2_wrong_real", "rb_wrong_real", "det_f01"):
        assert name in used, name
        assert SPEC["metrics"][name]["kind"] == "measured"
    assert SPEC["metrics"]["b1_wrong_real"]["value"] == "7"
    assert SPEC["metrics"]["b2_wrong_real"]["value"] == "46"


def test_the_slides_follow_the_rules() -> None:
    assert bd.validate_slides(SPEC) == []


def test_the_documents_quote_the_numbers_deck_yaml_lists_and_avoid_banned_words() -> None:
    assert bd.validate_docs(SPEC, FINALE) == []


@pytest.mark.parametrize("key", list(bd.DECKS))
def test_each_deck_builds_with_notes_on_every_slide(key: str, tmp_path: Path) -> None:
    out = tmp_path / "deck.pptx"
    count = bd.build(SPEC, out, key)
    _path, fewest, most = bd.DECKS[key]
    assert fewest <= count <= most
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


def _deck_text(path: Path) -> list[tuple[str, str]]:
    deck = pptx.Presentation(str(path))
    return [
        (
            "\n".join(sh.text_frame.text for sh in sl.shapes if sh.has_text_frame),
            sl.notes_slide.notes_text_frame.text,
        )
        for sl in deck.slides
    ]


def test_the_committed_pitch_deck_has_at_most_eight_slides_and_matches_deck_yaml(
    tmp_path: Path,
) -> None:
    committed = FINALE / "pitch_deck.pptx"
    assert committed.is_file(), "run python docs/finale/build_deck.py and commit the decks"
    assert len(pptx.Presentation(str(committed)).slides) <= 8
    fresh = tmp_path / "pitch.pptx"
    bd.build(SPEC, fresh, "slides")
    assert _deck_text(committed) == _deck_text(fresh), "pitch_deck.pptx is stale: rebuild it"
    full = tmp_path / "full.pptx"
    bd.build(SPEC, full, "full_slides")
    assert _deck_text(FINALE / "deck_full.pptx") == _deck_text(full), "deck_full.pptx is stale"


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
