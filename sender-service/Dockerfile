FROM python:3.12.10 AS builder

WORKDIR /app

ENV VIRTUAL_ENV=/opt/venv
ENV PATH="$VIRTUAL_ENV/bin:$PATH"

RUN python -m venv $VIRTUAL_ENV \
    && pip install --upgrade pip

COPY requirements.txt .

RUN pip install --no-cache-dir --prefer-binary -r requirements.txt

FROM python:3.12.10-slim

WORKDIR /app

ENV VIRTUAL_ENV=/opt/venv
ENV PATH="$VIRTUAL_ENV/bin:$PATH"
ENV PYTHONPATH=/app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

COPY --from=builder /opt/venv /opt/venv
COPY src ./src
COPY alembic.ini ./alembic.ini
COPY alembic ./alembic

# Ревизия, из которой собран образ. Последним слоем -- чтобы не сбрасывать кеш
# COPY выше, и чтобы деплой мог убедиться, что работает свежесобранный контейнер,
# а не переживший выкат прежний.
ARG APP_REVISION=dev
ENV APP_REVISION=${APP_REVISION}

EXPOSE 8007

HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8007/health', timeout=2)"

CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8007"]

