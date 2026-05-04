import json
import logging
import re

import httpx
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
    before_sleep_log,
)

from core import AssistantTurn, ConsultationRequest, Settings
from core.schemas import DialogueMessage
from services.assistant.company_knowledge import (
    capability_answer_stub,
    render_company_context_for_llm,
)
from services.assistant.prompts import ASSISTANT_RESPONSE_SCHEMA, CONSULTATION_ASSISTANT_PROMPT

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = {408, 409, 429, 500, 502, 503, 504}


class ConsultationAssistant:
    """Ассистент с устойчивым контекстом и защитой от потери данных."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(
            base_url=settings.openai_base_url,
            timeout=httpx.Timeout(45.0, connect=12.0),
            headers={
                "Authorization": f"Bearer {settings.openai_api_key}",
                "Content-Type": "application/json",
            },
        )

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=(
            retry_if_exception_type(httpx.RequestError)
            | retry_if_exception_type(httpx.HTTPStatusError)
        ),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    async def _post_to_openai(self, payload: dict) -> httpx.Response:
        response = await self._client.post("/chat/completions", json=payload)
        if response.status_code in RETRYABLE_STATUS_CODES:
            response.raise_for_status()
        response.raise_for_status()
        return response

    async def generate_turn(
        self,
        current_request: ConsultationRequest,
        user_message: str,
        is_new_session: bool,
        conversation_history: list[DialogueMessage],
        last_assistant_message: str | None,
        telegram_first_name: str | None,
    ) -> AssistantTurn:

        request_status = json.dumps(
            current_request.model_dump(exclude_none=True),
            ensure_ascii=False,
            indent=2,
        )

        company_facts = render_company_context_for_llm()
        full_system_prompt = (
            f"{CONSULTATION_ASSISTANT_PROMPT}\n\n"
            f"<company_facts>\n{company_facts}\n</company_facts>\n\n"
            f"<current_request_state>\n{request_status}\n</current_request_state>"
        )

        messages = [{"role": "system", "content": full_system_prompt}]

        # -------- HISTORY SAFE PARSE --------
        for msg in conversation_history:
            role = self._normalize_role(getattr(msg, "role", "user"))
            content = self._extract_content(msg)

            if content:
                messages.append({
                    "role": role,
                    "content": content
                })

        # -------- avoid duplicate last user msg --------
        last_history_content = (
            self._extract_content(conversation_history[-1])
            if conversation_history else None
        )

        if last_history_content != user_message:
            messages.append({"role": "user", "content": user_message})

        payload = {
            "model": self._settings.openai_model,
            "temperature": 0.38,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": ASSISTANT_RESPONSE_SCHEMA,
            },
        }

        try:
            response = await self._post_to_openai(payload)
            data = response.json()
            content = data["choices"][0]["message"]["content"]

            logger.warning(f"AI RAW RESPONSE: {content}")

            raw_data = self._safe_parse_json(content)

            if "extracted_request" not in raw_data:
                raw_data["extracted_request"] = {}

            turn = AssistantTurn.model_validate(raw_data)

            merged_request = current_request.model_copy(deep=True)
            merged_request = self._merge_requests(
                merged_request,
                turn.extracted_request,
            )

            turn.extracted_request = merged_request

            if not (turn.reply or "").strip():
                turn = turn.model_copy(update={"reply": "Принято, продолжим."})

            return turn

        except Exception as exc:
            logger.error(f"OpenAI API failed: {exc}. Using fallback.")
            return self._build_fallback_turn(
                current_request=current_request,
                user_message=user_message,
                is_new_session=is_new_session,
                conversation_history=conversation_history,
                last_assistant_message=last_assistant_message,
                telegram_first_name=telegram_first_name,
            )

    # ---------------- CORE ---------------- #

    @staticmethod
    def _merge_requests(
        base: ConsultationRequest,
        patch: ConsultationRequest,
    ) -> ConsultationRequest:
        patch_data = patch.model_dump(exclude_unset=True)

        for field, value in patch_data.items():
            if value is not None and value != "":
                setattr(base, field, value)

        return base

    @staticmethod
    def _safe_parse_json(content: str) -> dict:
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", content, re.DOTALL)
            if match:
                try:
                    return json.loads(match.group(0))
                except Exception:
                    pass

        raise ValueError(f"Invalid JSON from model: {content}")

    @staticmethod
    def _extract_content(msg: DialogueMessage) -> str:
        return (
            getattr(msg, "content", None)
            or getattr(msg, "text", None)
            or getattr(msg, "message", None)
            or ""
        )

    @staticmethod
    def _normalize_role(role: str) -> str:
        # защита от нестандартных ролей
        if role not in {"user", "assistant", "system"}:
            return "user"
        return role

    async def close(self) -> None:
        await self._client.aclose()

    # ---------------- FALLBACK ---------------- #

    def _build_fallback_turn(
        self,
        current_request: ConsultationRequest,
        user_message: str,
        is_new_session: bool,
        conversation_history: list[DialogueMessage],
        last_assistant_message: str | None,
        telegram_first_name: str | None,
    ) -> AssistantTurn:

        message = self._normalize_text(user_message)
        extracted = ConsultationRequest()

        stub = capability_answer_stub(user_message)
        if stub:
            merged = current_request.model_copy(deep=True)
            return AssistantTurn(
                reply=stub,
                extracted_request=merged,
                ready_to_submit=merged.is_complete(),
            )

        if not current_request.name and self._looks_like_name(message):
            extracted.name = message

        contact = self._extract_contact(message)
        if contact and not current_request.contact:
            extracted.contact = contact

        merged = current_request.model_copy(deep=True)
        merged = self._merge_requests(merged, extracted)

        greet = (telegram_first_name or "").strip()
        if not merged.name:
            reply = (
                f"{greet}, как к вам удобнее обращаться? Имя или коротко, как в подписи."
                if greet
                else "Как к вам можно обращаться?"
            )
        elif not merged.contact:
            reply = "Оставьте, пожалуйста, телефон или @username — так мы сможем быстро связаться."
        elif not merged.business_task:
            reply = (
                f"{merged.name}, в паре предложений: какой процесс хотите разгрузить в первую очередь?"
                if merged.name
                else "Коротко опишите, какой процесс или отдел хотите автоматизировать в первую очередь?"
            )
        elif not merged.current_tools:
            reply = "Чем пользуетесь сейчас: CRM, таблицы, почта, Telegram — что ближе к вашей реальности?"
        elif not merged.budget_range:
            reply = (
                "По бюджету можно ориентиром: например «до 150 тыс.», «150–400 тыс.» или «пока сложно сказать» — "
                "как вам ближе?"
            )
        elif not merged.urgency:
            reply = "По срокам: что ближе — неделя, месяц или «после согласования концепции»?"
        else:
            reply = "Спасибо, зафиксировал. Если хотите что-то уточнить — напишите, я рядом."

        return AssistantTurn(
            reply=reply,
            extracted_request=merged,
            ready_to_submit=merged.is_complete(),
        )

    # ---------------- UTILS ---------------- #

    @staticmethod
    def _normalize_text(value: str) -> str:
        return " ".join(value.split()).strip()

    @staticmethod
    def _looks_like_name(message: str) -> bool:
        if any(char.isdigit() for char in message):
            return False
        words = message.split()
        return 1 <= len(words) <= 3

    @staticmethod
    def _extract_contact(message: str) -> str | None:
        if message.startswith("@"):
            return message
        digits = re.sub(r"\D", "", message)
        return message if len(digits) >= 10 else None