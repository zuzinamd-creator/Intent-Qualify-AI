import re
from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator

Urgency = Literal["вчера", "в течение недели", "в течение месяца", "просто прицениваюсь"]
MessageRole = Literal["user", "assistant"]

VALID_URGENCY_VALUES: frozenset[str] = frozenset(
    {"вчера", "в течение недели", "в течение месяца", "просто прицениваюсь"}
)


def coerce_urgency_value(value: Any) -> str | None:
    """
    Приводит свободный текст / ответ LLM к одному из литералов Urgency.
    Неизвестные значения → None (валидация не падает, поле можно спросить снова).
    """
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    text = " ".join(value.split()).strip()
    if not text:
        return None
    # Единый дефис (часто в сообщениях — длинное тире вместо минуса)
    text = re.sub(r"[\u2010-\u2015\u2212\uFE58\uFE63\uFF0D]", "-", text)
    low = text.lower()
    for canonical in ("вчера", "в течение недели", "в течение месяца", "просто прицениваюсь"):
        if low == canonical.lower():
            return canonical

    if len(low) <= 64 and re.search(
        r"(?:^|\s)(?:срок|deadline)\s*[-:]?\s*(?:месяц|месяца|month)(?:\s|$)",
        low,
    ):
        return "в течение месяца"
    if len(low) <= 64 and re.search(
        r"(?:^|\s)(?:срок|deadline)\s*[-:]?\s*(?:недел|week)(?:\s|$)",
        low,
    ):
        return "в течение недели"

    if len(low) <= 72 and any(
        k in low
        for k in ("прицен", "присматри", "просто смотр", "не срочно", "без срочности", "изучаю рын", "пока дума")
    ):
        return "просто прицениваюсь"

    if len(low) <= 80 and any(
        k in low
        for k in (
            "как можно быст",
            "поскорее",
            "поскорей",
            "максимально быст",
            "в приоритете",
            "срочн",
            "urgent",
            "asap",
            "быстрее вс",
            "в первую очередь",
            "как можно скор",
        )
    ):
        return "вчера"

    if low in ("месяц", "месяца", "месяцем", "month", "месячок"):
        return "в течение месяца"
    if len(low) <= 56 and ("месяц" in low or "month" in low):
        if not low.startswith("не "):
            return "в течение месяца"

    if low in ("неделя", "неделю", "недели", "week", "7 дней", "две недели", "две недельки", "пара недель"):
        return "в течение недели"
    if len(low) <= 56 and "недел" in low:
        return "в течение недели"
    if len(low) <= 40 and re.search(r"\b[234]\s*недел", low):
        return "в течение недели"

    if low in ("вчера", "срочно", "asap"):
        return "вчера"
    if len(low) <= 40 and "вчера" in low:
        return "вчера"

    return None


class ConsultationRequest(BaseModel):
    """Модель данных для заявки на консультацию по автоматизации."""
    name: str | None = None
    contact: str | None = None
    business_task: str | None = None
    current_tools: str | None = None
    budget_range: str | None = None
    urgency: Urgency | None = None

    @field_validator("name", "contact", "business_task", "current_tools", "budget_range")
    @classmethod
    def clean_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split()).strip()
        return cleaned or None

    @field_validator("urgency", mode="before")
    @classmethod
    def coerce_urgency(cls, value: Any) -> str | None:
        return coerce_urgency_value(value)

    def merge(self, other: "ConsultationRequest") -> None:
        """
        Сливает новые извлеченные данные с текущей заявкой.
        Игнорирует null и пустые строки, чтобы не затирать уже имеющуюся информацию.
        """
        # exclude_unset=True — берем только то, что ИИ прислал в текущем ответе
        # exclude_none=True — дополнительный фильтр, чтобы null-поля не попадали в цикл
        new_data = other.model_dump(exclude_unset=True, exclude_none=True)
        
        for field_name, value in new_data.items():
            # Проверяем, что значение не просто пустая строка после очистки
            if value and str(value).strip():
                # Устанавливаем новое значение поверх старого
                setattr(self, field_name, value)

    def is_complete(self) -> bool:
        """Проверяет, все ли поля заполнены для передачи специалисту."""
        return all([
            self.name, self.contact, self.business_task,
            self.current_tools, self.budget_range, self.urgency
        ])


class DialogueMessage(BaseModel):
    """Сообщение в истории диалога."""
    role: MessageRole
    text: str = Field(min_length=1)

    @field_validator("text")
    @classmethod
    def clean_text(cls, value: str) -> str:
        cleaned = " ".join(value.split()).strip()
        if not cleaned:
            raise ValueError("Dialogue message cannot be empty")
        return cleaned


class AssistantTurn(BaseModel):
    """Ответ ассистента с извлеченными данными запроса."""
    reply: str = Field(min_length=1)
    extracted_request: ConsultationRequest = Field(default_factory=ConsultationRequest)
    ready_to_submit: bool = False


class SupportSession(BaseModel):
    """Сессия пользователя (название класса сохранено для совместимости с репозиторием)."""
    user_id: int
    chat_id: int
    telegram_username: str | None = None
    telegram_first_name: str | None = None
    started: bool = False
    submitted: bool = False
    request: ConsultationRequest = Field(default_factory=ConsultationRequest)
    history: list[DialogueMessage] = Field(default_factory=list)

    @classmethod
    def from_storage(
        cls,
        *,
        user_id: int,
        chat_id: int,
        telegram_username: str | None = None,
        telegram_first_name: str | None = None,
        data: dict[str, Any] | None,
        history: list[Any],
    ) -> "SupportSession":
        """
        Восстанавливает сессию из JSON в БД и списка истории.
        Поддерживает канонический формат {started, submitted, request: {...}}
        и устаревший плоский словарь полей ConsultationRequest (поля переносятся во вложенный request).
        Следующее сохранение из workflow записывает в БД уже только канонический вид.
        """
        raw = dict(data or {})
        if isinstance(raw.get("request"), dict):
            request = ConsultationRequest.model_validate(raw["request"])
        else:
            keys = set(ConsultationRequest.model_fields)
            flat = {k: raw[k] for k in keys if k in raw}
            request = ConsultationRequest.model_validate(flat)

        messages: list[DialogueMessage] = []
        for item in history or []:
            if isinstance(item, DialogueMessage):
                messages.append(item)
            elif isinstance(item, dict):
                messages.append(DialogueMessage.model_validate(item))
            elif hasattr(item, "model_dump"):
                messages.append(DialogueMessage.model_validate(item.model_dump()))
            else:
                continue

        return cls(
            user_id=user_id,
            chat_id=chat_id,
            telegram_username=telegram_username,
            telegram_first_name=telegram_first_name,
            started=bool(raw.get("started", False)),
            submitted=bool(raw.get("submitted", False)),
            request=request,
            history=messages,
        )

    def to_storage_dict(self) -> dict[str, Any]:
        """Сериализует всё, что должно лежать в user_sessions.data (без history — она в отдельной колонке)."""
        return {
            "started": self.started,
            "submitted": self.submitted,
            "request": self.request.model_dump(),
        }

    @staticmethod
    def default_storage_data(
        *,
        started: bool = False,
        submitted: bool = False,
        request: ConsultationRequest | None = None,
    ) -> dict[str, Any]:
        """Канонический пустой/начальный payload для колонки data (всегда вложенный request)."""
        req = request if request is not None else ConsultationRequest()
        return {
            "started": started,
            "submitted": submitted,
            "request": req.model_dump(),
        }

    def add_user_message(self, text: str) -> None:
        self._append_history("user", text)

    def add_assistant_message(self, text: str) -> None:
        self._append_history("assistant", text)

    def recent_history(self, limit: int = 8) -> list[DialogueMessage]:
        return list(self.history[-limit:])

    @property
    def last_assistant_message(self) -> str | None:
        for message in reversed(self.history):
            if message.role == "assistant":
                return message.text
        return None

    def reset(self) -> None:
        """Полный сброс сессии."""
        self.started = False
        self.submitted = False
        self.request = ConsultationRequest()
        self.history = []

    def _append_history(self, role: MessageRole, text: str) -> None:
        self.history.append(DialogueMessage(role=role, text=text))
        if len(self.history) > 20:
            self.history = self.history[-20:]