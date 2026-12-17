from __future__ import annotations

from html.parser import HTMLParser


def _normalize_header(value: str) -> str:
    text = value.strip().lower()
    mapping = {
        "приоритет": "priority",
        "согласие": "accepted",
        "подлинник": "original",
        "снилс": "snils",
        "номер": "id",
        "id": "id",
        "фио": "title",
        "имя": "title",
        "ihp": "iHP",
        "iho": "iHO",
        "ihpo": "iHPO",
        "pc": "pc",
        "ioi": "ioi",
        "целевое": "pc",
        "needdormitory": "needDormitory",
        "apporiginalcount": "appOriginalCount",
    }
    return mapping.get(text, text.replace(" ", "_"))


class _TableParser(HTMLParser):
    """Извлекает строки первой HTML-таблицы."""

    def __init__(self) -> None:
        """Инициализирует состояние парсера."""
        super().__init__()
        self._in_tr = False
        self._in_cell = False
        self._cell_buffer: list[str] = []
        self._current_row: list[str] = []
        self.rows: list[list[str]] = []

    def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
        """Начинает строку или ячейку таблицы."""
        if tag == "tr":
            self._in_tr = True
            self._current_row = []
        elif tag in {"td", "th"} and self._in_tr:
            self._in_cell = True
            self._cell_buffer = []

    def handle_endtag(self, tag: str) -> None:
        """Завершает строку или ячейку таблицы."""
        if tag in {"td", "th"} and self._in_cell:
            self._in_cell = False
            self._current_row.append("".join(self._cell_buffer).strip())
        elif tag == "tr" and self._in_tr:
            self._in_tr = False
            if self._current_row:
                self.rows.append(self._current_row)

    def handle_data(self, data: str) -> None:
        """Добавляет текст текущей ячейки."""
        if self._in_cell:
            self._cell_buffer.append(data)


def parse_html_entrants(raw_text: str) -> list[dict[str, object]]:
    """Преобразует резервную HTML-таблицу в список абитуриентов."""
    parser = _TableParser()
    parser.feed(raw_text)
    rows = [row for row in parser.rows if len(row) >= 2]
    if not rows:
        return []
    headers = [_normalize_header(cell) for cell in rows[0]]
    result: list[dict[str, object]] = []
    for row in rows[1:]:
        item = {
            headers[index]: value
            for index, value in enumerate(row)
            if index < len(headers)
        }
        result.append(item)
    return result
