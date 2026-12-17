"""Опрос поступивших: каталог вопросов, который бот задаёт после регистрации.

Источник — книга `iris-platform/data/вопросы_студентам_2026.xlsx`. Вопросы живут
константой, а не читаются из файла в рантайме: их задаёт бот в мессенджере, а
показывает карточка студента, и обе стороны должны видеть один и тот же текст даже
после того, как книгу поправят.

Идентификаторы (`q1`, `o1`) короткие и неизменные: они уезжают в payload кнопки, а у
Telegram на `callback_data` всего 64 байта. Менять их нельзя — по ним в
`profile_survey_answers` лежат уже собранные ответы. Подписи вариантов приведены к
одной заглавной букве: в книге регистр вперемешку, а в столбце кнопок это заметно.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SurveyOption:
    id: str
    text: str


@dataclass(frozen=True)
class SurveyQuestion:
    id: str
    order: int
    text: str
    # Вопрос без вариантов — свободный текст: человек отвечает сообщением.
    options: tuple[SurveyOption, ...] = ()
    # Можно отметить несколько вариантов (в книге — «чекбоксы»).
    multiple: bool = False

    @property
    def is_choice(self) -> bool:
        return bool(self.options)


SURVEY_QUESTIONS: tuple[SurveyQuestion, ...] = (
    SurveyQuestion(
        id="q1",
        order=1,
        text="Ваши интересы и хобби",
        options=(
            SurveyOption(id="o1", text="Преподавание / репетиторство"),
            SurveyOption(id="o2", text="Наука и техника"),
            SurveyOption(id="o3", text="Программирование"),
            SurveyOption(id="o4", text="Иностранные языки"),
            SurveyOption(id="o5", text="Спорт"),
            SurveyOption(id="o6", text="Киберспорт"),
            SurveyOption(id="o7", text="Волонтерство"),
            SurveyOption(id="o8", text="Общественная жизнь"),
            SurveyOption(id="o9", text="Медиа / монтаж"),
            SurveyOption(id="o10", text="Отряд спасателей"),
        ),
        multiple=True,
    ),
    SurveyQuestion(
        id="q2",
        order=2,
        text="Опишите подробнее Ваши интересы и хобби",
    ),
    SurveyQuestion(
        id="q3",
        order=3,
        text="Почему Вы выбрали РТУ МИРЭА?",
    ),
    SurveyQuestion(
        id="q4",
        order=4,
        text="Что было самым важным при выборе РТУ МИРЭА?",
        options=(
            SurveyOption(id="o1", text="Удобный сайт"),
            SurveyOption(id="o2", text="Прошел(а) на бюджет по баллам"),
            SurveyOption(id="o3", text="Близко к дому"),
            SurveyOption(id="o4", text="Участвовал(а) в мероприятиях"),
            SurveyOption(id="o5", text="За компанию с друзьями"),
        ),
        multiple=True,
    ),
    SurveyQuestion(
        id="q5",
        order=5,
        text="Почему Вы выбрали данное направление?",
    ),
    SurveyQuestion(
        id="q6",
        order=6,
        text="Где Вы впервые узнали о направлении?",
        options=(
            SurveyOption(id="o1", text="Сайт университета"),
            SurveyOption(
                id="o2", text="День открытых дверей / экскурсии в университете"
            ),
            SurveyOption(id="o3", text="Соцсети VK/Telegram/другое"),
            SurveyOption(
                id="o4", text="Школьные мероприятия / встречи с преподавателями"
            ),
            SurveyOption(id="o5", text="Олимпиады / конкурсы"),
            SurveyOption(id="o6", text="От друзей/родителей/выпускников"),
            SurveyOption(id="o7", text="Другое"),
        ),
        multiple=True,
    ),
    SurveyQuestion(
        id="q7",
        order=7,
        text="В каких профориентационных активностях университета Вы участвовали, когда были школьником/школьницей?",
        options=(
            SurveyOption(id="o1", text="Не участвовал(а)"),
            SurveyOption(id="o2", text="День открытых дверей"),
            SurveyOption(id="o3", text="Мастер-классы / лекции"),
            SurveyOption(id="o4", text="Онлайн-мероприятия / вебинары"),
            SurveyOption(id="o5", text="Экскурсии в лаборатории"),
            SurveyOption(id="o6", text="Конкурсы / олимпиады"),
            SurveyOption(id="o7", text="Обучался(лась) в технопарке / «Альтаир»"),
            SurveyOption(id="o8", text="Инженерный класс на каникулах"),
            SurveyOption(id="o9", text="Субботние школы"),
            SurveyOption(id="o10", text="Представители университета приезжали в школу"),
            SurveyOption(id="o11", text="Другое"),
        ),
        multiple=True,
    ),
    SurveyQuestion(
        id="q8",
        order=8,
        text="Что повлияло на выбор направления / специальности сильнее всего?",
        options=(
            SurveyOption(
                id="o1", text="Содержание и глубина программы / соответствие интересам"
            ),
            SurveyOption(id="o2", text="Репутация направления / университета"),
            SurveyOption(id="o3", text="Проходные баллы / результаты ЕГЭ"),
            SurveyOption(id="o4", text="Перспективы стажировок и трудоустройства"),
            SurveyOption(
                id="o5", text="Лаборатории, оборудование, проекты с индустрией"
            ),
            SurveyOption(id="o6", text="Стоимость обучения"),
            SurveyOption(id="o7", text="Расположение кампуса"),
            SurveyOption(id="o8", text="Рекомендации родителей / друзей"),
            SurveyOption(id="o9", text="Научно-исследовательская деятельность"),
            SurveyOption(id="o10", text="Приборостроение / разработка"),
            SurveyOption(id="o11", text="Технологии / изготовление датчиков"),
            SurveyOption(id="o12", text="Работа руками / ремонт"),
            SurveyOption(id="o13", text="ИТ / программирование устройств"),
            SurveyOption(id="o14", text="Эксперименты / создание наноматериалов"),
            SurveyOption(id="o15", text="Другое"),
        ),
        multiple=True,
    ),
    SurveyQuestion(
        id="q9",
        order=9,
        text="Что стало решающим фактором?",
    ),
    SurveyQuestion(
        id="q10",
        order=10,
        text="С какими сложностями Вы столкнулись при выборе направления? Какой информации не хватало о программе?",
    ),
)


QUESTION_BY_ID: dict[str, SurveyQuestion] = {q.id: q for q in SURVEY_QUESTIONS}

TOTAL_QUESTIONS = len(SURVEY_QUESTIONS)


def question(question_id: str) -> SurveyQuestion | None:
    return QUESTION_BY_ID.get(question_id)


def option_texts(question_id: str, option_ids: list[str]) -> list[str]:
    """Переводит сохранённые коды вариантов в подписи, сохраняя порядок каталога."""
    found = QUESTION_BY_ID.get(question_id)
    if found is None:
        return []
    chosen = set(option_ids)
    return [option.text for option in found.options if option.id in chosen]


def next_question(answered_ids: set[str]) -> SurveyQuestion | None:
    """Первый вопрос, на который человек ещё не ответил и который не пропустил."""
    for item in SURVEY_QUESTIONS:
        if item.id not in answered_ids:
            return item
    return None


def as_dict(item: SurveyQuestion) -> dict:
    return {
        "id": item.id,
        "order": item.order,
        "text": item.text,
        "multiple": item.multiple,
        "options": [{"id": o.id, "text": o.text} for o in item.options],
    }
