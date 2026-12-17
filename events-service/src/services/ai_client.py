"""Клиент нейросети TimeWeb AI.

`https://api.timeweb.ai/v1` отвечает по OpenAI-совместимому
`POST /chat/completions`: `messages` с частями `text` и `image_url`, токен —
Bearer, модель — в поле `model` (`dashscope/qwen3.8-flash`). Агент TimeWeb
Cloud принимает тот же запрос и модель берёт из своих настроек.

Здесь только транспорт и разбор ответа. Что спрашивать и как понимать
ответ — дело `document_recognition`: клиент не знает, что такое распоряжение.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from typing import Any

import httpx

from src.config import Settings

logger = logging.getLogger(__name__)


class AiRecognitionError(RuntimeError):
    """Нейросеть не ответила или ответила не тем.

    Не авария: документ при этом всё равно сохраняется, а человек вводит
    реквизиты руками.
    """


_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def extract_json(text: str) -> Any:
    """Достаёт JSON из ответа модели.

    Модели охотно оборачивают ответ в ```json и дописывают пояснения до или
    после, даже когда их просят этого не делать. Поэтому сначала пробуем
    ответ целиком, потом — от первой открывающей скобки до последней
    закрывающей.
    """
    cleaned = _FENCE_RE.sub("", (text or "").strip()).strip()
    if not cleaned:
        raise AiRecognitionError("Нейросеть вернула пустой ответ")
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start = cleaned.find(opener)
        end = cleaned.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise AiRecognitionError("Ответ нейросети не похож на JSON")


def image_part(png: bytes, media_type: str = "image/png") -> dict[str, Any]:
    encoded = base64.b64encode(png).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{encoded}"}}


class AiClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        client: httpx.AsyncClient | None = None,
        timeout: float = 90.0,
        model: str = "dashscope/qwen3.8-flash",
        max_output_tokens: int = 16000,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.model = model
        self.max_output_tokens = max_output_tokens
        self.client = client or httpx.AsyncClient(timeout=timeout)
        self._owns_client = client is None

    @classmethod
    def from_settings(
        cls, settings: Settings, client: httpx.AsyncClient | None = None
    ) -> "AiClient | None":
        """None, если распознавание выключено или не настроено.

        Без токена сервис работает как раньше, только окно реквизитов
        открывается пустым — это лучше, чем падать на каждой загрузке.
        """
        if not settings.ai_enabled:
            return None
        if not settings.ai_token.strip() or not settings.ai_base_url.strip():
            logger.warning(
                "EVENTS_AI_ENABLED is on, but TIMEWEB_AI_TOKEN or EVENTS_AI_BASE_URL "
                "is empty -- document recognition is off"
            )
            return None
        return cls(
            settings.ai_base_url,
            settings.ai_token,
            client=client,
            timeout=settings.ai_timeout_seconds,
            model=settings.ai_model,
            max_output_tokens=settings.ai_max_output_tokens,
        )

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    async def ask_json(
        self, *, system: str, text: str, images: list[dict[str, Any]] | None = None,
        enable_thinking: bool | None = None,
    ) -> Any:
        """Один вопрос — один ответ JSON. Историю агент не держит, и не нужно."""
        content: list[dict[str, Any]] = [{"type": "text", "text": text}]
        content.extend(images or [])
        body = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": self.max_output_tokens,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
        }
        if enable_thinking is not None:
            if type(enable_thinking) is not bool:
                raise ValueError('enable_thinking must be a boolean or None')
            body['enable_thinking'] = enable_thinking
        try:
            response = await self.client.post(
                f"{self.base_url}/chat/completions",
                json=body,
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Content-Type": "application/json",
                },
            )
        except httpx.TimeoutException as exc:
            # У таймаутов httpx пустой текст: без этой ветки человек увидел бы
            # «Нейросеть не ответила: » и не понял бы, что случилось.
            raise AiRecognitionError(
                "Нейросеть не успела ответить — попробуйте распознать ещё раз"
            ) from exc
        except httpx.HTTPError as exc:
            detail = str(exc) or type(exc).__name__
            raise AiRecognitionError(f"Нейросеть не ответила: {detail}") from exc
        if response.status_code >= 300:
            # Тело ответа в лог, а не человеку: там бывают подробности
            # тарифа и внутренние идентификаторы агента.
            logger.warning(
                "timeweb ai returned %s: %s", response.status_code, response.text[:500]
            )
            raise AiRecognitionError(
                f"Нейросеть вернула ошибку {response.status_code}"
            )
        try:
            payload = response.json()
            message = payload["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise AiRecognitionError("Непонятный ответ нейросети") from exc
        if isinstance(message, list):
            # Часть провайдеров отдаёт content списком частей.
            message = "".join(
                str(part.get("text", "")) for part in message if isinstance(part, dict)
            )
        return extract_json(str(message or ""))
