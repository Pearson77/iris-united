
from __future__ import annotations

import re
from html.parser import HTMLParser


ALLOWED_TAGS: frozenset[str] = frozenset(
    {
        "b",
        "strong",
        "i",
        "em",
        "u",
        "ins",
        "s",
        "strike",
        "del",
        "span",
        "tg-spoiler",
        "a",
        "code",
        "pre",
        "blockquote",
        "tg-emoji",
    }
)


_ALLOWED_ATTRS: dict[str, frozenset[str]] = {
    "a": frozenset({"href"}),
    "span": frozenset({"class"}),
    "code": frozenset({"class"}),
    "pre": frozenset({"class"}),
    "blockquote": frozenset({"expandable"}),
    "tg-emoji": frozenset({"emoji-id"}),
}


_BLOCK_TAGS: frozenset[str] = frozenset(
    {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}
)

_VOID_TAGS: frozenset[str] = frozenset({"br", "hr", "img", "input", "meta", "link"})


_DROP_CONTENT_TAGS: frozenset[str] = frozenset({"script", "style", "head", "title"})

_ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;"}


def escape(text: str) -> str:
    return "".join(_ESCAPES.get(ch, ch) for ch in text)


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

        self._open: list[str] = []
        self._suppressed = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _DROP_CONTENT_TAGS:
            self._suppressed += 1
            return
        if self._suppressed:
            return
        if tag in _VOID_TAGS:
            if tag == "br":
                self.parts.append("\n")
            return
        if tag not in ALLOWED_TAGS:
            return
        if tag == "span" and dict(attrs).get("class") != "tg-spoiler":
            return
        allowed = _ALLOWED_ATTRS.get(tag, frozenset())
        rendered = "".join(
            f' {name}="{escape(value)}"'
            for name, value in attrs
            if name in allowed and value is not None
        )
        self.parts.append(f"<{tag}{rendered}>")
        self._open.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _DROP_CONTENT_TAGS:
            self._suppressed = max(0, self._suppressed - 1)
            return
        if self._suppressed:
            return
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")
            return
        if tag not in ALLOWED_TAGS:
            return
        if tag in self._open:
            while self._open:
                current = self._open.pop()
                self.parts.append(f"</{current}>")
                if current == tag:
                    break

    def handle_data(self, data: str) -> None:
        if self._suppressed:
            return
        self.parts.append(escape(data))

    def result(self) -> str:
        """Возвращает очищенный HTML-текст."""
        tail = "".join(f"</{tag}>" for tag in reversed(self._open))
        return "".join(self.parts) + tail


def sanitize(text: str) -> str:
    if not text:
        return ""
    parser = _Sanitizer()
    parser.feed(text)
    parser.close()
    out = parser.result()

    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip("\n")


def to_plain_text(text: str) -> str:
    if not text:
        return ""

    class _Stripper(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.parts: list[str] = []

        def handle_data(self, data: str) -> None:
            self.parts.append(data)

        def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001
            if tag == "br":
                self.parts.append("\n")

        def handle_endtag(self, tag: str) -> None:
            if tag in _BLOCK_TAGS:
                self.parts.append("\n")

    stripper = _Stripper()
    stripper.feed(text)
    stripper.close()
    return re.sub(r"\n{3,}", "\n\n", "".join(stripper.parts)).strip()
