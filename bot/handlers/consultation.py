import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from core import ConsultationRequest, SupportSession
from services import ConsultationWorkflowService
from services.storage import PostgresSessionRepository

logger = logging.getLogger(__name__)
router = Router()

START_MESSAGE = "Здравствуйте! Я помогу вам подготовиться к консультации по автоматизации процессов. Как вас зовут?"
RESET_MESSAGE = "Диалог сброшен. Начнем заново. Как вас зовут?"
GENERIC_ERROR_MESSAGE = "Сейчас не удалось обработать запрос. Попробуйте еще раз через пару минут."
UNSUPPORTED_MESSAGE = "Пожалуйста, опишите вашу задачу текстом, и я помогу оформить заявку на консультацию."


def _bootstrap_session_data(telegram_username: str | None) -> dict:
    """Канонический JSON для колонки data после /start и /reset."""
    contact = f"@{telegram_username}" if telegram_username else None
    return SupportSession.default_storage_data(
        started=True,
        submitted=False,
        request=ConsultationRequest(contact=contact),
    )


@router.message(Command("start"))
async def handle_start(
    message: Message,
    session_repository: PostgresSessionRepository,
) -> None:
    user = message.from_user
    if user is None:
        await message.answer("Не удалось определить пользователя. Попробуйте еще раз.")
        return

    await session_repository.get_or_create(
        user_id=user.id,
        telegram_username=user.username,
        telegram_first_name=user.first_name,
    )

    data = _bootstrap_session_data(user.username)

    await session_repository.update_session(
        user_id=user.id,
        data=data,
        history=[],
        last_msg=START_MESSAGE,
    )

    await message.answer(START_MESSAGE)


@router.message(Command("reset"))
async def handle_reset(
    message: Message,
    session_repository: PostgresSessionRepository,
) -> None:
    user = message.from_user
    if user is None:
        await message.answer("Не удалось сбросить диалог. Попробуйте еще раз.")
        return

    await session_repository.get_or_create(
        user_id=user.id,
        telegram_username=user.username,
        telegram_first_name=user.first_name,
    )

    data = _bootstrap_session_data(user.username)

    await session_repository.update_session(
        user_id=user.id,
        data=data,
        history=[],
        last_msg=RESET_MESSAGE,
    )

    await message.answer(RESET_MESSAGE)


@router.message(F.text)
async def handle_text_message(
    message: Message,
    session_repository: PostgresSessionRepository,
    workflow: ConsultationWorkflowService,
) -> None:
    user = message.from_user
    if user is None or not message.text:
        await message.answer("Не удалось обработать сообщение. Попробуйте еще раз.")
        return

    logger.warning(f"USER MESSAGE: {message.text}")

    session = await session_repository.get_or_create(
        user_id=user.id,
        telegram_username=user.username,
        telegram_first_name=user.first_name,
    )

    try:
        reply = await workflow.process_message(session, message.text)
        await message.answer(reply)

    except Exception:
        logger.exception("Failed to process incoming consultation request")
        await message.answer(GENERIC_ERROR_MESSAGE)


@router.message()
async def handle_unsupported_message(message: Message) -> None:
    await message.answer(UNSUPPORTED_MESSAGE)
