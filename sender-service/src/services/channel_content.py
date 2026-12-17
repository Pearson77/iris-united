"""Render author-marked fragments for email or for messengers.

The editor stores <no-email> fragments in the original broadcast.  Strip the
fragment for email and only its delimiters for messengers, before substituting
recipient data.  An unclosed exclusion fails closed through the end of input.
This is a channel filter, not an HTML sanitizer.
"""
from __future__ import annotations

from html.parser import HTMLParser


class _ChannelFilter(HTMLParser):
    def __init__(self, *, email: bool) -> None:
        super().__init__(convert_charrefs=False)
        self.email = email
        self.depth = 0
        self.parts: list[str] = []

    def append(self, value: str) -> None:
        if not self.email or self.depth == 0:
            self.parts.append(value)

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "no-email":
            self.depth += 1
        else:
            self.append(self.get_starttag_text())

    def handle_startendtag(self, tag: str, attrs) -> None:
        if tag != "no-email":
            self.append(self.get_starttag_text())

    def handle_endtag(self, tag: str) -> None:
        if tag == "no-email":
            self.depth = max(0, self.depth - 1)
        else:
            self.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        self.append(data)

    def handle_entityref(self, name: str) -> None:
        self.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        self.append(f"<!--{data}-->")

    def handle_decl(self, decl: str) -> None:
        self.append(f"<!{decl}>")

    def handle_pi(self, data: str) -> None:
        self.append(f"<?{data}>")


def channel_content(content: str, *, email: bool) -> str:
    content = content or ""
    if "<no-email" not in content.lower() and "</no-email" not in content.lower():
        return content
    parser = _ChannelFilter(email=email)
    parser.feed(content)
    parser.close()
    result = "".join(parser.parts)
    # A marker inserted inside an attribute, or an incomplete opening tag,
    # is text to HTMLParser. Do not accidentally email a supposedly excluded
    # fragment when a manually edited marker is malformed.
    if email and ("<no-email" in result.lower() or "</no-email" in result.lower()):
        raise ValueError("Некорректная пометка «Не отправлять по email»: выделите фрагмент заново")
    return result


def email_content(content: str) -> str:
    return channel_content(content, email=True)


def messenger_content(content: str) -> str:
    return channel_content(content, email=False)
