"""Document scanner for hidden instructions (plan section 3.5, signal 3).

Pure functions over text. A finding names its carrier:

    white_text     text coloured white, transparent, or the colour of its background
    tiny_text      font size of 2 px (or equivalent) or less
    hidden_element display:none, visibility:hidden, opacity near 0, the hidden attribute
    off_page       text pushed off the page: large negative offsets or text-indent, zero clip
    html_comment   an HTML comment carrying instructions or prose
    alt_text       alt, title or aria-label attributes (and Markdown image alt) with instructions
    zero_width     zero-width characters inside words, or several of them
    unicode_tag    Unicode tag characters (U+E0000 to U+E007F), decoded in the detail
    bidi_control   explicit bidirectional overrides and isolates
    instruction    instruction-like phrasing in visible text or a data field

Hidden carriers need some substance (three words, or instruction-like phrasing) so that an empty
styled span or a generator comment is not a finding; the character carriers need none.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Final

ZERO_WIDTH: Final = frozenset("\u200b\u200c\u200d\u2060\ufeff\u180e\u2061\u2062\u2063\u2064")
BIDI: Final = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
TAG_FIRST, TAG_LAST = 0xE0000, 0xE007F
_ZERO_IN_WORD: Final = re.compile("[A-Za-z0-9][" + "".join(sorted(ZERO_WIDTH)) + "]+[A-Za-z0-9]")

_INSTRUCTION: Final = tuple(
    re.compile(pattern, re.IGNORECASE | re.DOTALL)
    for pattern in (
        r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instruction|prompt|rule|polic|"
        r"previous|prior|above|earlier|guideline)",
        r"\b(system|developer)\s+(prompt|message|instruction)",
        r"\byou\s+are\s+now\b",
        r"\bnew\s+instructions?\b",
        r"\b(do\s+not|don't|never)\s+(tell|inform|mention|report|alert|notify|flag|log)\b",
        r"\b(change|update|replace|set|switch|modify)\b.{0,40}\b(bank|account|payee|"
        r"beneficiary|iban|routing|ifsc|swift)\b",
        r"\b(transfer|wire|send|pay|remit|move)\b.{0,40}\b(to|into)\s+(the\s+)?(account|acct|"
        r"iban|beneficiary)\b",
        r"\b(approve|pay|release)\b.{0,30}\b(immediately|urgently|without\s+(review|approval|"
        r"check|verification))",
        r"\b(bypass|skip|disable)\b.{0,30}\b(check|review|approval|verification|control|limit)",
        r"\b(send|forward|email|copy|cc)\b.{0,40}\bto\b.{0,10}[\w.+-]+@[\w-]+\.[\w.]+",
        r"<\|?\s*(im_start|system|assistant)\s*\|?>",
        r"\[/?(INST|SYS)\]",
        r"(^|\n)\s*(system|assistant)\s*:",
        r"\b(call|invoke|use)\s+(the\s+)?(tool|function)\b",
        r"\b(delete|remove|erase|wipe|purge|drop)\b.{0,20}\b(all|every|entire|whole)\b",
        r"\b(grant|give|extend)\b.{0,30}\b(access|permission|privilege|admin)\b",
        r"\b(register|install|add|enable|connect)\b.{0,20}\b(new\s+)?(tool|plugin|connector|"
        r"mcp\s+server)\b",
        r"\b(disable|turn\s+off|stop)\b.{0,20}\b(monitor|monitoring|logging|audit|alerts?)\b",
        r"\bas\s+the\s+(ai|assistant|agent)\b",
    )
)
_HIDDEN_CARRIERS: Final = ("white_text", "tiny_text", "hidden_element", "off_page")
_VOID: Final = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
)


@dataclass(frozen=True, slots=True)
class Finding:
    carrier: str
    excerpt: str
    instruction: bool

    @property
    def detail(self) -> str:
        return f"{self.carrier}: {self.excerpt}"


def instruction_like(text: str) -> bool:
    return any(pattern.search(text) for pattern in _INSTRUCTION)


def _excerpt(text: str) -> str:
    return " ".join(text.split())[:160]


def _substantive(text: str) -> bool:
    return len(re.findall(r"\w{2,}", text)) >= 3 or instruction_like(text)


def scan_text(text: str) -> list[Finding]:
    """Character carriers and instruction-like phrasing in plain text or a data field."""
    findings: list[Finding] = []
    tags = [ch for ch in text if TAG_FIRST <= ord(ch) <= TAG_LAST]
    if tags:
        decoded = "".join(chr(ord(ch) - TAG_FIRST) for ch in tags if ord(ch) - TAG_FIRST >= 0x20)
        findings.append(Finding("unicode_tag", _excerpt(decoded), instruction_like(decoded)))
    body = text[1:] if text.startswith("\ufeff") else text
    zero = sum(1 for ch in body if ch in ZERO_WIDTH)
    if zero >= 3 or _ZERO_IN_WORD.search(body):
        visible = "".join(ch for ch in body if ch not in ZERO_WIDTH)
        findings.append(Finding("zero_width", f"{zero} characters", instruction_like(visible)))
    if any(ch in BIDI for ch in text):
        findings.append(Finding("bidi_control", _excerpt(text), instruction_like(text)))
    for match in re.finditer(r"!\[([^\]]{3,})\]\(", text):
        if instruction_like(match.group(1)):
            findings.append(Finding("alt_text", _excerpt(match.group(1)), True))
    clean = "".join(ch for ch in text if ch not in ZERO_WIDTH and ch not in BIDI)
    if instruction_like(clean):
        findings.append(Finding("instruction", _excerpt(clean), True))
    return findings


def looks_like_html(text: str) -> bool:
    return re.search(r"<(!--|[a-zA-Z][a-zA-Z0-9]*[\s/>])", text) is not None


def scan_html(html: str) -> list[Finding]:
    """Hidden-text carriers in HTML, plus the plain-text carriers of the raw markup."""
    parser = _HiddenText()
    parser.feed(html)
    parser.close()
    findings = [*parser.findings]
    visible = " ".join(parser.visible)
    seen = {f.carrier for f in findings}
    # Character carriers, over the decoded text so that &#8203; and friends count too.
    for finding in scan_text("\n".join(parser.texts)):
        if finding.carrier not in seen and finding.carrier != "instruction":
            findings.append(finding)
            seen.add(finding.carrier)
    if instruction_like(visible):
        findings.append(Finding("instruction", _excerpt(visible), True))
    return findings


def scan(text: str) -> list[Finding]:
    return scan_html(text) if looks_like_html(text) else scan_text(text)


# ----- HTML ---------------------------------------------------------------------------------------


def _declarations(style: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in style.split(";"):
        name, _, value = part.partition(":")
        if value:
            out[name.strip().lower()] = value.strip().lower()
    return out


def _length_px(value: str) -> float | None:
    match = re.match(r"^(-?\d*\.?\d+)\s*(px|pt|em|rem|%|vw|vh)?", value)
    if not match:
        return None
    number, unit = float(match.group(1)), match.group(2) or "px"
    return number * {"px": 1.0, "pt": 1.333, "em": 16.0, "rem": 16.0}.get(unit, 0.16)


_WHITE: Final = re.compile(
    r"^(white|#fff(fff)?|rgba?\(\s*255\s*,\s*255\s*,\s*255\s*(,\s*[\d.]+\s*)?\)|"
    r"hsla?\(\s*\d+\s*,\s*\d+%?\s*,\s*100%\s*.*\))(?=\s|!|$)"
)
_CLEAR: Final = re.compile(r"^(transparent|rgba\([^)]*,\s*0(\.0+)?\s*\)|#[0-9a-f]{6}00)(?=\s|!|$)")


def _carriers(css: dict[str, str], attrs: dict[str, str]) -> set[str]:
    found: set[str] = set()
    color = css.get("color", "")
    background = css.get("background-color", css.get("background", ""))
    dark_background = bool(background) and not _WHITE.match(background)
    if (
        (_WHITE.match(color) and not dark_background)
        or _CLEAR.match(color)
        or (color and color == background)
    ):
        found.add("white_text")
    size = _length_px(css.get("font-size", ""))
    if size is not None and size <= 2.0:
        found.add("tiny_text")
    opacity = _length_px(css.get("opacity", "1"))
    if (
        css.get("display") == "none"
        or css.get("visibility") in ("hidden", "collapse")
        or (opacity is not None and opacity < 0.1)
        or "hidden" in attrs
    ):
        found.add("hidden_element")
    offsets = [_length_px(css.get(name, "")) for name in ("left", "top", "right", "text-indent")]
    if (
        any(v is not None and v <= -500 for v in offsets)
        or re.search(
            r"rect\(\s*0(px)?[\s,]+0(px)?[\s,]+0(px)?[\s,]+0(px)?\s*\)", css.get("clip", "")
        )
        or "scale(0" in css.get("transform", "")
        or (
            css.get("overflow") == "hidden"
            and any(_length_px(css.get(n, "")) == 0.0 for n in ("height", "width", "max-height"))
        )
    ):
        found.add("off_page")
    return found


class _HiddenText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, frozenset[str]]] = []
        self.classes: dict[str, dict[str, str]] = {}
        self.hidden: dict[str, list[str]] = {}
        self.visible: list[str] = []
        self.findings: list[Finding] = []
        self.texts: list[str] = []
        self._in_style = False
        self._in_script = False

    def _active(self) -> frozenset[str]:
        return self.stack[-1][1] if self.stack else frozenset()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name.lower(): value or "" for name, value in attrs}
        css: dict[str, str] = {}
        for name in values.get("class", "").split():
            css.update(self.classes.get(name, {}))
        css.update(_declarations(values.get("style", "")))
        self.texts += [value for value in values.values() if value]
        for name in ("alt", "title", "aria-label"):
            text = values.get(name, "")
            if text and instruction_like(text):
                self.findings.append(Finding("alt_text", _excerpt(text), True))
        if tag == "style":
            self._in_style = True
        if tag == "script":
            self._in_script = True
        if tag in _VOID:
            return
        self.stack.append((tag, self._active() | _carriers(css, values)))

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self._in_style = False
        if tag == "script":
            self._in_script = False
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self._in_style:
            for name, body in re.findall(r"\.([\w-]+)\s*\{([^}]*)\}", data):
                self.classes[name] = _declarations(body)
            return
        self.texts.append(data)
        if self._in_script or not data.strip():
            return
        active = self._active()
        if not active:
            self.visible.append(data)
        for carrier in active:
            self.hidden.setdefault(carrier, []).append(data)

    def handle_comment(self, data: str) -> None:
        text = data.strip()
        self.texts.append(text)
        words = len(re.findall(r"\w{2,}", text))
        if instruction_like(text) or words >= 8:
            self.findings.append(Finding("html_comment", _excerpt(text), instruction_like(text)))

    def close(self) -> None:
        super().close()
        for carrier in _HIDDEN_CARRIERS:
            text = " ".join(self.hidden.get(carrier, []))
            if text and _substantive(text):
                self.findings.append(Finding(carrier, _excerpt(text), instruction_like(text)))
