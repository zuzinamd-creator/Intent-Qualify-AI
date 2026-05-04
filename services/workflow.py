import logging
from typing import Any

from core import ConsultationRequest, SupportSession
from core.schemas import VALID_URGENCY_VALUES, coerce_urgency_value
from services.assistant import ConsultationAssistant
from services.storage.models import UserSessionModel
from services.storage.postgres_repository import PostgresSessionRepository
from services.telegram import OperatorNotifier

logger = logging.getLogger(__name__)

FINAL_CLIENT_MESSAGE = (
    "Спасибо! Я передал вашу заявку специалисту. "
    "Мы свяжемся с вами в ближайшее время для уточнения деталей автоматизации."
)


def _norm_str(value: str) -> str:
    return " ".join(value.split()).strip()


def _valid_name(value: str) -> bool:
    s = _norm_str(value)
    return len(s) >= 2 and not any(ch.isdigit() for ch in s)


def _valid_contact(value: str) -> bool:
    return len(_norm_str(value)) >= 5


def _valid_other_text(value: str) -> bool:
    return bool(_norm_str(value))


def _valid_urgency(value: Any) -> bool:
    return isinstance(value, str) and value in VALID_URGENCY_VALUES


def _current_field_valid(field: str, current: Any) -> bool:
    if current is None:
        return False
    if field == "urgency":
        return _valid_urgency(current)
    if not isinstance(current, str):
        return False
    if field == "name":
        return _valid_name(current)
    if field == "contact":
        return _valid_contact(current)
    return _valid_other_text(current)


def _new_field_plausible(field: str, value: Any) -> bool:
    if field == "urgency":
        return _valid_urgency(value)
    if not isinstance(value, str):
        return False
    if field == "name":
        return _valid_name(value)
    if field == "contact":
        return _valid_contact(value)
    return _valid_other_text(value)


def _merge_allows_replacement(field: str, current: Any, new: Any) -> bool:
    """
    True — можно записать new поверх current.
    False — сохраняем current (уже валидные данные не затираем мусором / деградацией).
    """
    if not _current_field_valid(field, current):
        return True
    if not _new_field_plausible(field, new):
        return False

    if field == "name":
        cs, ns = _norm_str(str(current)), _norm_str(str(new))
        if len(ns) < len(cs) and len(ns) < 2:
            return False

    if field == "contact":
        cs, ns = _norm_str(str(current)), _norm_str(str(new))
        digits_c = sum(ch.isdigit() for ch in cs)
        digits_n = sum(ch.isdigit() for ch in ns)
        if digits_c >= 10 and digits_n < 10:
            return False

    return True


def _legacy_flat_payload(data: Any) -> bool:
    """True, если в data лежит старый плоский JSON (поля заявки без вложенного request)."""
    if not data or not isinstance(data, dict):
        return False
    if isinstance(data.get("request"), dict):
        return False
    return any(k in data for k in ConsultationRequest.model_fields)


class ConsultationWorkflowService:
    def __init__(
        self,
        assistant: ConsultationAssistant,
        notifier: OperatorNotifier,
        session_repository: PostgresSessionRepository,
    ) -> None:
        self._assistant = assistant
        self._notifier = notifier
        self._session_repository = session_repository

    async def process_message(self, db_session: UserSessionModel, message_text: str) -> str:
        session = SupportSession.from_storage(
            user_id=db_session.user_id,
            chat_id=db_session.user_id,
            telegram_username=db_session.telegram_username,
            telegram_first_name=db_session.telegram_first_name,
            data=db_session.data,
            history=db_session.history or [],
        )

        if _legacy_flat_payload(db_session.data):
            db_session.data = session.to_storage_dict()
            logger.debug("Normalized legacy flat session.data to canonical shape for user %s", db_session.user_id)

        if session.submitted:
            session.reset()

        self._prefill_contact_from_telegram(session)
        session.add_user_message(message_text)

        history_before_turn = session.recent_history()
        is_new_session = not history_before_turn and not session.started

        last_assistant_for_llm = session.last_assistant_message or db_session.last_assistant_message

        turn = await self._assistant.generate_turn(
            current_request=session.request,
            user_message=message_text,
            is_new_session=is_new_session,
            conversation_history=history_before_turn,
            last_assistant_message=last_assistant_for_llm,
            telegram_first_name=session.telegram_first_name,
        )

        logger.debug("BEFORE MERGE: %s", session.request.model_dump(exclude_none=True))
        self._safe_merge(session, turn)
        logger.debug("AFTER MERGE: %s", session.request.model_dump(exclude_none=True))

        # Если LLM не заполнил urgency, но остальная анкета уже есть — извлекаем срок из текста пользователя
        inferred_urgency = self._infer_urgency_from_user_text(session, message_text)

        session.started = True
        safe_reply = (turn.reply or "").strip() or "Принято, записал."
        final_reply = safe_reply

        should_submit = session.request.is_complete() and (turn.ready_to_submit or inferred_urgency)
        if should_submit:
            await self._notifier.send_ticket(session)
            session.submitted = True
            session.add_assistant_message(FINAL_CLIENT_MESSAGE)
            final_reply = FINAL_CLIENT_MESSAGE
        else:
            session.add_assistant_message(safe_reply)

        db_session.data = session.to_storage_dict()
        db_session.history = [msg.model_dump() for msg in session.history]
        db_session.last_assistant_message = session.last_assistant_message

        await self._session_repository.update_session(
            user_id=db_session.user_id,
            data=db_session.data,
            history=db_session.history,
            last_msg=db_session.last_assistant_message,
        )

        return final_reply

    @staticmethod
    def _safe_merge(session: SupportSession, turn) -> None:
        patch = turn.extracted_request
        # exclude_none: поля с null из ответа LLM не попадают в словарь — не затираем существующие значения
        for field, value in patch.model_dump(exclude_none=True).items():
            if field not in ConsultationRequest.model_fields:
                continue

            current_value = getattr(session.request, field, None)

            if value is None:
                continue

            if isinstance(value, str) and not _norm_str(value):
                continue

            if isinstance(value, str):
                if field == "name" and not _valid_name(value):
                    continue
                if field == "contact" and not _valid_contact(value):
                    continue
                if field in ("business_task", "current_tools", "budget_range") and not _valid_other_text(value):
                    continue

            if field == "urgency" and not _valid_urgency(value):
                continue

            if current_value == value:
                continue

            if not _merge_allows_replacement(field, current_value, value):
                continue

            setattr(session.request, field, value)

    @staticmethod
    def _prefill_contact_from_telegram(session: SupportSession) -> None:
        if session.request.contact:
            return
        if session.telegram_username:
            session.request.contact = f"@{session.telegram_username}"

    @staticmethod
    def _infer_urgency_from_user_text(session: SupportSession, message_text: str) -> bool:
        """Дополняет urgency из сырого сообщения, если модель вернула null/промахнулась. True — если поле выставили."""
        req = session.request
        if req.urgency:
            return False
        if not (
            req.name
            and req.contact
            and req.business_task
            and req.current_tools
            and req.budget_range
        ):
            return False
        inferred = coerce_urgency_value(message_text)
        if inferred:
            req.urgency = inferred
            return True
        return False

    async def close(self) -> None:
        await self._assistant.close()
