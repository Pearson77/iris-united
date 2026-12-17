import pytest

from src.services.channel_content import email_content, messenger_content
from src.services.template_engine import TemplateEngine


@pytest.mark.parametrize("content", [
    "Обычный текст\n🙂 &amp; &#169;",
    '<b>Всем</b> <a href="https://example.org/?x=1&amp;y=2">ссылка</a>',
    "2 < 3; &lt;no-email&gt; — буквальный текст",
])
def test_unmarked_content_is_unchanged(content):
    assert email_content(content) == content
    assert messenger_content(content) == content


def test_marked_fragment_removed_only_from_email():
    source = "Начало\n<no-email><b>Только MAX/Telegram 🙂</b> {student_code}</no-email>\nКонец"
    assert email_content(source) == "Начало\n\nКонец"
    assert messenger_content(source) == "Начало\n<b>Только MAX/Telegram 🙂</b> {student_code}\nКонец"


def test_nested_and_multiple_fragments():
    source = "a<no-email>x<no-email>y</no-email>z</no-email>b<no-email>q</no-email>c"
    assert email_content(source) == "abc"
    assert messenger_content(source) == "axyzbqc"


def test_unclosed_fragment_hides_remaining_email_content():
    assert email_content("публично<no-email>скрыто<b>ещё") == "публично"
    assert messenger_content("публично<no-email>скрыто<b>ещё") == "публичноскрыто<b>ещё"


def test_case_attributes_empty_and_unmatched_end():
    source = 'A</no-email><NO-EMAIL data-note="a > b">secret</NO-EMAIL><no-email/>B'
    assert email_content(source) == "AB"
    assert messenger_content(source) == "AsecretB"


def test_literal_encoded_marker_does_not_filter_text():
    source = "<no-email>x</no-email>&lt;no-email&gt;видно&lt;/no-email&gt;"
    assert email_content(source) == "&lt;no-email&gt;видно&lt;/no-email&gt;"


def test_channel_selection_precedes_personal_placeholders():
    source = "Здравствуйте, {first_name}!<no-email> Код {student_code}</no-email>"
    for name, code in [("Анна", "A-1"), ("Иван", "B-2")]:
        values = TemplateEngine.variables(first_name=name, custom_variables={"student_code": code})
        assert TemplateEngine.apply_html(email_content(source), values) == f"Здравствуйте, {name}!"
        assert TemplateEngine.apply_html(source, values) == f"Здравствуйте, {name}! Код {code}"


def test_recipient_values_cannot_introduce_filter_markup():
    values = TemplateEngine.variables(custom_variables={"value": "<no-email>my text</no-email>"})
    assert TemplateEngine.apply_html("{value}", values) == "&lt;no-email&gt;my text&lt;/no-email&gt;"


@pytest.mark.parametrize("source", [
    'публично<no-email attr="unfinished',
    '<a href="<no-email>https://private.example</no-email>">ссылка</a>',
])
def test_malformed_markers_fail_explicitly_instead_of_leaking(source):
    with pytest.raises(ValueError, match="Некорректная пометка"):
        email_content(source)
