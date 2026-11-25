"""Plain text ⇄ the small HTML subset Rally rich-text fields use. Escapes everything first."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

_BULLET = re.compile(r"^\s*[-*]\s+(.*)$")
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_URL = re.compile(r"https?://[^\s<>\"]+")
_TRAILING = re.compile(r"(?:&gt;|&lt;|&quot;|&#x27;|[.,;:!?)\]])+$")


def _inline(escaped: str) -> str:
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", escaped)

    def link(m: re.Match) -> str:
        url = m.group(0)
        tail = _TRAILING.search(url)
        rest = ""
        if tail:
            url, rest = url[: tail.start()], url[tail.start():]
        return f'<a href="{url}">{url}</a>{rest}'

    return _URL.sub(link, escaped)


def to_html(text: str) -> str:
    blocks = re.split(r"\n\s*\n", text.strip().replace("\r\n", "\n"))
    out = []
    for block in blocks:
        lines = [ln for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        if all(_BULLET.match(ln) for ln in lines):
            items = "".join(f"<li>{_inline(html.escape(_BULLET.match(ln).group(1)))}</li>" for ln in lines)
            out.append(f"<ul>{items}</ul>")
        elif all(_NUMBERED.match(ln) for ln in lines):
            items = "".join(f"<li>{_inline(html.escape(_NUMBERED.match(ln).group(1)))}</li>" for ln in lines)
            out.append(f"<ol>{items}</ol>")
        else:
            out.append("<p>" + "<br>".join(_inline(html.escape(ln.strip())) for ln in lines) + "</p>")
    return "".join(out)


def html_list(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{_inline(html.escape(i))}</li>" for i in items) + "</ul>"


class _TextExtractor(HTMLParser):
    BLOCK = {"p", "ul", "ol", "table", "h1", "h2", "h3", "h4", "pre", "blockquote"}
    LINE = {"div", "tr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.BLOCK:
            self.parts.append("\n\n")
        elif tag in self.LINE:
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "br":
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in self.BLOCK:
            self.parts.append("\n\n")
        elif tag in self.LINE:
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def to_text(markup: str) -> str:
    if not markup:
        return ""
    parser = _TextExtractor()
    parser.feed(markup)
    parser.close()
    text = "".join(parser.parts).replace("\xa0", " ")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
