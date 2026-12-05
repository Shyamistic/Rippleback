"""Build the two decks in docs/finale from docs/finale/deck.yaml.

    python docs/finale/build_deck.py            # validate, then write both decks
    python docs/finale/build_deck.py --check    # validate only

`slides` is the pitch deck (pitch_deck.pptx, at most 8 slides, the one SEED receives).
`full_slides` is the long deck kept for questions (deck_full.pptx).

deck.yaml is the one place a number lives. Slide text and speaker notes refer to a metric as
{metric_name}; this script fills it in. `validate` is also what tests/finale/test_deck.py runs:
a metric without a source, a bare number on a slide, a slide that shows a simulation result without
saying "simulation", or a document that has lost a value deck.yaml lists for it, are errors.
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path
from typing import Any

import yaml
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.slide import Slide
from pptx.text.text import _Paragraph as Paragraph
from pptx.util import Inches, Pt

HERE = Path(__file__).resolve().parent
SPEC_PATH = HERE / "deck.yaml"
PITCH_PATH = HERE / "pitch_deck.pptx"
FULL_PATH = HERE / "deck_full.pptx"
# key in deck.yaml: (output file, fewest slides, most slides)
DECKS = {
    "slides": (PITCH_PATH, 1, 8),
    "full_slides": (FULL_PATH, 10, 14),
}

PLACEHOLDER = re.compile(r"\{([a-z0-9_]+)\}")
KINDS = {"measured", "fact", "target", "pending", "pending_merge"}
BANNED_WORDS = re.compile(r"\b(first|minimal|guaranteed)\b", re.IGNORECASE)
# Digits that may appear in slide text without being a metric: identifiers such as R2b, F01 and B1,
# arXiv numbers, years, and a few fixed names.
ALLOWED_DIGITS = (
    re.compile(r"\b[A-Za-z]{1,2}\d{1,2}[a-z]?\b"),
    re.compile(r"arXiv:\d{4}\.\d{5}"),
    re.compile(r"\b20\d\d\b"),
    re.compile(r"\bA2A\b"),
    re.compile(r"Nova 2 Lite"),
    re.compile(r"\b(?:section|sections|reference|limit|item) \d+\b"),
    re.compile(r"per 100 clean tasks"),
    re.compile(r"Wilson 95%"),
    re.compile(r"\b\d{1,2} Dec\b"),
    re.compile(r"Theorem \d"),
    re.compile(r"revision \d+(?:\.\d+)?"),
)

NAVY = RGBColor(0x14, 0x2B, 0x4A)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
INK = RGBColor(0x1F, 0x29, 0x37)
GREY = RGBColor(0x6B, 0x72, 0x80)
ORANGE = RGBColor(0xD9, 0x6A, 0x00)
RED = RGBColor(0xB4, 0x23, 0x18)

SLIDE_W, SLIDE_H = 13.333, 7.5
BODY_LEFT, BODY_W = 0.6, 12.1


def load_spec(path: Path = SPEC_PATH) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        spec = yaml.safe_load(handle)
    if not isinstance(spec, dict):
        raise ValueError(f"{path} is not a mapping")
    return spec


def build_context(spec: dict[str, Any]) -> dict[str, str]:
    """Every name a slide may use: metrics, links, refs and meta fields."""
    ctx: dict[str, str] = {}
    for name, metric in spec.get("metrics", {}).items():
        ctx[name] = str(metric["value"])
    for name, value in spec.get("links", {}).items():
        ctx[f"link_{name}"] = str(value)
    for name, value in spec.get("refs", {}).items():
        ctx[f"ref_{name}"] = str(value)
    for name, value in spec.get("meta", {}).items():
        ctx[f"meta_{name}"] = str(value)
    return ctx


def placeholders(text: str) -> list[str]:
    return PLACEHOLDER.findall(text)


def render(text: str, ctx: dict[str, str]) -> str:
    def fill(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in ctx:
            raise KeyError(f"unknown placeholder {{{name}}}")
        return ctx[name]

    return PLACEHOLDER.sub(fill, " ".join(text.split()))


def visible_templates(slide: dict[str, Any]) -> list[str]:
    """The templates of everything shown on a slide, not its notes."""
    out: list[str] = []
    for key in ("title", "subtitle"):
        if slide.get(key):
            out.append(slide[key])
    out.extend(slide.get("bullets", []))
    out.extend(slide.get("flow", []))
    for row in slide.get("table", []):
        out.extend(row)
    return out


def all_templates(slide: dict[str, Any]) -> list[str]:
    return [*visible_templates(slide), slide.get("notes", "")]


def used_metrics(slide: dict[str, Any], spec: dict[str, Any], visible_only: bool) -> set[str]:
    names: set[str] = set()
    templates = visible_templates(slide) if visible_only else all_templates(slide)
    for template in templates:
        names.update(n for n in placeholders(template) if n in spec["metrics"])
    return names


def is_simulation(metric: dict[str, Any]) -> bool:
    return "simulation" in str(metric["ran_on"]).lower()


def bare_digits(template: str) -> list[str]:
    """Digits left in a template once placeholders and the allowed identifiers are removed."""
    text = PLACEHOLDER.sub(" ", template)
    for pattern in ALLOWED_DIGITS:
        text = pattern.sub(" ", text)
    return re.findall(r"\d+", text)


def validate_metrics(spec: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    for name, metric in spec.get("metrics", {}).items():
        for field in ("value", "kind", "ran_on", "source"):
            if not str(metric.get(field, "")).strip():
                problems.append(f"metric {name}: missing {field}")
        kind = metric.get("kind")
        if kind not in KINDS:
            problems.append(f"metric {name}: kind {kind!r} is not one of {sorted(KINDS)}")
        pending = str(metric.get("value")) == "PENDING"
        if (kind == "pending") != pending:
            problems.append(f"metric {name}: kind pending and value PENDING must go together")
        if (kind == "pending_merge") != ("PENDING MERGE" in str(metric.get("value"))):
            problems.append(
                f"metric {name}: kind pending_merge and a PENDING MERGE value go together"
            )
        if kind in ("pending", "pending_merge") and not metric.get("pending_for"):
            problems.append(f"metric {name}: a pending metric names the run it waits for")
        if "PLACEHOLDER" in str(metric.get("value")):
            problems.append(f"metric {name}: value is still a placeholder")
    return problems


def validate_slides(spec: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    for key, (_path, fewest, most) in DECKS.items():
        problems.extend(_validate_deck(spec, key, fewest, most))
    return problems


def _validate_deck(spec: dict[str, Any], key: str, fewest: int, most: int) -> list[str]:
    problems: list[str] = []
    slides = spec.get(key, [])
    if not fewest <= len(slides) <= most:
        problems.append(f"{key}: {len(slides)} slides; the deck has {fewest} to {most}")
    ctx = build_context(spec)
    shown = "\n".join(ctx[k] for k in ("link_endpoint", "link_github") if k in ctx)
    all_text: list[str] = []
    for slide in slides:
        sid = f"{key}/{slide.get('id', '?')}"
        if not str(slide.get("notes", "")).strip():
            problems.append(f"slide {sid}: no speaker notes")
        for template in all_templates(slide):
            for name in placeholders(template):
                if name not in ctx:
                    problems.append(f"slide {sid}: unknown placeholder {{{name}}}")
            leftovers = bare_digits(template)
            if leftovers:
                problems.append(f"slide {sid}: bare number {leftovers[0]} in {template[:50]!r}")
            if BANNED_WORDS.search(template):
                problems.append(f"slide {sid}: banned word in {template[:50]!r}")
        try:
            rendered = [render(t, ctx) for t in visible_templates(slide)]
            notes = render(slide.get("notes", ""), ctx)
        except KeyError:
            continue
        all_text.extend([*rendered, notes])
        sims = [
            n
            for n in used_metrics(slide, spec, visible_only=True)
            if is_simulation(spec["metrics"][n])
        ]
        if sims and "simulation" not in " ".join(rendered).lower():
            problems.append(f"slide {sid}: shows simulation results ({sims[0]}) without the word")
        sims_all = used_metrics(slide, spec, visible_only=False)
        if (
            any(is_simulation(spec["metrics"][n]) for n in sims_all)
            and "simulat" not in (" ".join(rendered) + notes).lower()
        ):
            problems.append(f"slide {sid}: notes use simulation results without saying so")
    joined = "\n".join(all_text) + "\n" + shown
    for url in (spec["links"]["endpoint"], spec["links"]["github"]):
        if url not in joined:
            problems.append(f"{key}: the deck never shows {url}")
    return problems


def validate_docs(spec: dict[str, Any], docs_dir: Path = HERE) -> list[str]:
    problems: list[str] = []
    for name, metric in spec.get("metrics", {}).items():
        for doc in metric.get("in_docs", []):
            path = docs_dir / doc
            if not path.is_file():
                problems.append(f"metric {name}: {doc} does not exist")
            elif str(metric["value"]) not in path.read_text(encoding="utf-8"):
                problems.append(f"metric {name}: {doc} does not contain {metric['value']!r}")
    for doc in sorted(docs_dir.glob("*.md")):
        match = BANNED_WORDS.search(doc.read_text(encoding="utf-8"))
        if match:
            problems.append(f"{doc.name}: banned word {match.group(0)!r}")
    return problems


def validate(spec: dict[str, Any], docs_dir: Path = HERE) -> list[str]:
    return [*validate_metrics(spec), *validate_slides(spec), *validate_docs(spec, docs_dir)]


# ---- Layout --------------------------------------------------------------------------------------


def lines_needed(texts: list[str], width_in: float, size_pt: int) -> float:
    """Rough height in points of a bulleted list: wrapped lines plus the gap after each bullet."""
    chars_per_line = max(1, int(width_in * 72 / (size_pt * 0.52)))
    total = 0.0
    for text in texts:
        total += math.ceil(len(text) / chars_per_line) * size_pt * 1.2 + size_pt * 0.5
    return total


def fit_size(texts: list[str], width_in: float, height_in: float, sizes: tuple[int, ...]) -> int:
    for size in sizes:
        if lines_needed(texts, width_in - 0.4, size) <= height_in * 72:
            return size
    raise ValueError(f"text does not fit in {height_in} in even at {sizes[-1]} pt: {texts[0][:40]}")


def add_runs(
    paragraph: Paragraph, text: str, size: int, color: RGBColor, bold: bool = False
) -> None:
    """Add text; PENDING and PENDING MERGE show bold and red so nobody reads them as results."""
    for part in re.split(r"(PENDING MERGE|PENDING)", text):
        if not part:
            continue
        run = paragraph.add_run()
        run.text = part
        run.font.size = Pt(size)
        run.font.name = "Calibri"
        pending = part in ("PENDING", "PENDING MERGE")
        run.font.bold = bold or pending
        run.font.color.rgb = RED if pending else color


def add_text(
    slide: Slide, box: tuple[float, float, float, float], lines: list[str], size: int
) -> None:
    left, top, width, height = box
    frame = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    text_frame = frame.text_frame
    text_frame.word_wrap = True
    for index, line in enumerate(lines):
        paragraph = text_frame.paragraphs[0] if index == 0 else text_frame.add_paragraph()
        paragraph.space_after = Pt(size * 0.5)
        add_runs(paragraph, "\u2022  " + line, size, INK)


def add_title_bar(slide: Slide, title: str, badge: bool) -> None:
    bar = slide.shapes.add_shape(1, 0, 0, Inches(SLIDE_W), Inches(1.15))
    bar.fill.solid()
    bar.fill.fore_color.rgb = NAVY
    bar.line.fill.background()
    frame = slide.shapes.add_textbox(Inches(BODY_LEFT), Inches(0.2), Inches(10.6), Inches(0.8))
    frame.text_frame.word_wrap = True
    add_runs(frame.text_frame.paragraphs[0], title, 30, WHITE, bold=True)
    if badge:
        tag = slide.shapes.add_textbox(Inches(11.2), Inches(0.35), Inches(1.7), Inches(0.5))
        add_runs(tag.text_frame.paragraphs[0], "SIMULATION", 16, ORANGE, bold=True)


def add_footer(slide: Slide, spec: dict[str, Any], number: int, total: int) -> None:
    links = spec["links"]
    text = f"Rippleback  |  {links['endpoint']}  |  {links['github']}  |  {number}/{total}"
    frame = slide.shapes.add_textbox(Inches(BODY_LEFT), Inches(7.0), Inches(12.1), Inches(0.35))
    add_runs(frame.text_frame.paragraphs[0], text, 10, GREY)


def add_flow(slide: Slide, steps: list[str], top: float) -> float:
    """A row of boxes joined by arrows: each step is 'Label|caption'."""
    count = len(steps)
    gap = 0.28
    width = (BODY_W - gap * (count - 1)) / count
    height = 1.9
    for index, step in enumerate(steps):
        label, _, caption = step.partition("|")
        left = BODY_LEFT + index * (width + gap)
        box = slide.shapes.add_shape(5, Inches(left), Inches(top), Inches(width), Inches(height))
        dark = index in (1, count - 1)
        box.fill.solid()
        box.fill.fore_color.rgb = NAVY if dark else RGBColor(0xE8, 0xEE, 0xF6)
        box.line.color.rgb = NAVY
        frame = box.text_frame
        frame.word_wrap = True
        ink = WHITE if dark else INK
        add_runs(frame.paragraphs[0], label, 15, ink, bold=True)
        add_runs(frame.add_paragraph(), caption, 11, ink)
        if index < count - 1:
            arrow = slide.shapes.add_shape(
                33,
                Inches(left + width + 0.02),
                Inches(top + height / 2 - 0.12),
                Inches(gap - 0.04),
                Inches(0.24),
            )
            arrow.fill.solid()
            arrow.fill.fore_color.rgb = ORANGE
            arrow.line.fill.background()
    return top + height + 0.3


def add_table(slide: Slide, rows: list[list[str]], top: float) -> float:
    height = 0.5 * len(rows)
    shape = slide.shapes.add_table(
        len(rows), len(rows[0]), Inches(BODY_LEFT), Inches(top), Inches(BODY_W), Inches(height)
    )
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            cell = shape.table.cell(r, c)
            frame = cell.text_frame
            frame.paragraphs[0].text = ""
            add_runs(frame.paragraphs[0], text, 18, WHITE if r == 0 else INK, bold=r == 0)
    return top + height + 0.3


def build(spec: dict[str, Any], out: Path = PITCH_PATH, key: str = "slides") -> int:
    """Write one deck (the pitch deck by default) and return the number of slides."""
    ctx = build_context(spec)
    prs = Presentation()
    prs.slide_width = Inches(SLIDE_W)
    prs.slide_height = Inches(SLIDE_H)
    slides = spec[key]
    for number, item in enumerate(slides, start=1):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        badge = any(
            is_simulation(spec["metrics"][n]) for n in used_metrics(item, spec, visible_only=True)
        )
        title = render(item["title"], ctx)
        bullets = [render(b, ctx) for b in item.get("bullets", [])]
        top = 1.5
        if item.get("layout") == "title":
            frame = slide.shapes.add_textbox(
                Inches(BODY_LEFT), Inches(1.2), Inches(12.1), Inches(1.4)
            )
            add_runs(frame.text_frame.paragraphs[0], title, 60, NAVY, bold=True)
            sub = slide.shapes.add_textbox(
                Inches(BODY_LEFT), Inches(2.6), Inches(12.1), Inches(1.0)
            )
            sub.text_frame.word_wrap = True
            add_runs(sub.text_frame.paragraphs[0], render(item["subtitle"], ctx), 28, INK)
            top = 3.9
        else:
            add_title_bar(slide, title, badge)
        if item.get("flow"):
            top = add_flow(slide, [render(step, ctx) for step in item["flow"]], top)
        if item.get("table"):
            rows = [[render(cell, ctx) for cell in row] for row in item["table"]]
            top = add_table(slide, rows, top)
        if bullets:
            height = 6.8 - top
            size = fit_size(bullets, BODY_W, height, (24, 22, 20, 18, 16))
            add_text(slide, (BODY_LEFT, top, BODY_W, height), bullets, size)
        add_footer(slide, spec, number, len(slides))
        slide.notes_slide.notes_text_frame.text = render(item["notes"], ctx)
    prs.save(str(out))
    return len(slides)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="validate only, write nothing")
    parser.add_argument("--spec", type=Path, default=SPEC_PATH)
    parser.add_argument("--outdir", type=Path, default=HERE)
    args = parser.parse_args(argv)
    spec = load_spec(args.spec)
    problems = validate(spec, args.spec.parent)
    if problems:
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        return 1
    if args.check:
        counts = ", ".join(f"{len(spec[key])} in {key}" for key in DECKS)
        print(f"deck.yaml ok: {counts}, {len(spec['metrics'])} metrics")
        return 0
    pending = sorted(
        n for n, m in spec["metrics"].items() if m["kind"] in ("pending", "pending_merge")
    )
    for key, (path, _fewest, _most) in DECKS.items():
        out = args.outdir / path.name
        count = build(spec, out, key)
        print(f"wrote {out} ({count} slides); PENDING metrics: {len(pending)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
