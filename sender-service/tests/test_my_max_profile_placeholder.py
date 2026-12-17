"""`{my_max_profile}` — ссылка на MAX-профиль АВТОРА рассылки.

Работает по тем же правилам, что `{max_profile_link}` (профиль получателя):
ссылка только в MAX и только при наличии и идентификатора, и подписи профиля.
Отличие одно — чей профиль: получатель видит, к кому идти с вопросом по
сообщению, и это всегда автор, а не он сам.
"""

from src.services.template_engine import TemplateEngine


class TestMyMaxProfilePlaceholder:
    def test_renders_author_anchor_in_max(self):
        result = TemplateEngine.render(
            "Вопросы: {my_max_profile}",
            enable_max_profile_link=True,
            author_max_user_id=987,
            author_max_display_name="Мария Веселова",
        )
        assert result == 'Вопросы: <a href="max://user/987">Мария Веселова</a>'

    def test_author_and_recipient_links_are_independent(self):
        values = TemplateEngine.variables(
            max_user_id=123,
            max_display_name="Иван Иванов",
            enable_max_profile_link=True,
            author_max_user_id=987,
            author_max_display_name="Мария Веселова",
        )
        assert values["max_profile_link"] == '<a href="max://user/123">Иван Иванов</a>'
        assert values["my_max_profile"] == '<a href="max://user/987">Мария Веселова</a>'

    def test_disabled_outside_max(self):
        """В Telegram ссылки `max://` нет смысла — плейсхолдер пустеет, как и соседний."""
        values = TemplateEngine.variables(
            enable_max_profile_link=False,
            author_max_user_id=987,
            author_max_display_name="Мария Веселова",
        )
        assert values["my_max_profile"] == ""

    def test_empty_without_author_identity(self):
        """Автор без привязки к MAX (или со скрытым профилем) — пустая строка."""
        assert (
            TemplateEngine.variables(enable_max_profile_link=True)["my_max_profile"]
            == ""
        )
        assert (
            TemplateEngine.variables(
                enable_max_profile_link=True, author_max_user_id=987
            )["my_max_profile"]
            == ""
        )

    def test_author_display_name_is_escaped(self):
        """Подпись профиля приходит из мессенджера: в HTML она экранируется."""
        values = TemplateEngine.variables(
            enable_max_profile_link=True,
            author_max_user_id=987,
            author_max_display_name='Мария "А" & Co',
        )
        assert values["my_max_profile"] == (
            '<a href="max://user/987">Мария &quot;А&quot; &amp; Co</a>'
        )

    def test_anchor_survives_html_rendering(self):
        """Готовый `<a>` не должен экранироваться повторно при выводе в HTML."""
        variables = TemplateEngine.variables(
            enable_max_profile_link=True,
            author_max_user_id=987,
            author_max_display_name="Мария Веселова",
        )
        assert TemplateEngine.apply_html("{my_max_profile}", variables) == (
            '<a href="max://user/987">Мария Веселова</a>'
        )
