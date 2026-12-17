from src.channels.telegram.html_sanitizer import sanitize, to_plain_text


def test_keeps_the_tags_telegram_understands():
    assert sanitize("<b>жирный</b> и <i>курсив</i>") == "<b>жирный</b> и <i>курсив</i>"
    assert (
        sanitize('<a href="https://x.ru">ссылка</a>')
        == '<a href="https://x.ru">ссылка</a>'
    )


def test_drops_unsupported_tags_but_keeps_their_text():
    assert sanitize("<h1>Заголовок</h1>") == "Заголовок"
    assert sanitize("<font color='red'>текст</font>") == "текст"
    assert sanitize("<ul><li>раз</li><li>два</li></ul>") == "раз\nдва"


def test_drops_script_and_style_contents_entirely():
    assert sanitize("до<script>alert(1)</script>после") == "допосле"
    assert sanitize("<style>.a{color:red}</style>текст") == "текст"


def test_escapes_bare_markup_characters():
    assert sanitize("5 < 7 & 8 > 6") == "5 &lt; 7 &amp; 8 &gt; 6"


def test_strips_attributes_telegram_rejects():
    assert sanitize('<b class="x" onclick="y()">текст</b>') == "<b>текст</b>"
    assert (
        sanitize('<a href="https://x.ru" target="_blank">т</a>')
        == '<a href="https://x.ru">т</a>'
    )


def test_span_kept_only_for_spoilers():
    assert (
        sanitize('<span class="tg-spoiler">секрет</span>')
        == '<span class="tg-spoiler">секрет</span>'
    )
    assert sanitize('<span class="other">обычный</span>') == "обычный"


def test_block_tags_become_newlines():
    assert sanitize("<p>первый</p><p>второй</p>") == "первый\nвторой"
    assert sanitize("строка<br>ещё") == "строка\nещё"


def test_unbalanced_tags_are_closed():
    assert sanitize("<b>не закрыт") == "<b>не закрыт</b>"
    assert sanitize("текст</b>") == "текст"


def test_collapses_runs_of_blank_lines():
    assert sanitize("<div>а</div><div></div><div></div><div>б</div>") == "а\n\nб"


def test_empty_input():
    assert sanitize("") == ""
    assert to_plain_text("") == ""


def test_to_plain_text_removes_everything():
    assert to_plain_text("<b>жирный</b> и <i>курсив</i>") == "жирный и курсив"
    assert to_plain_text("<p>первый</p><p>второй</p>") == "первый\nвторой"
    assert to_plain_text("5 &lt; 7") == "5 < 7"
