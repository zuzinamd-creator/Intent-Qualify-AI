import logging
from html import escape

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from core import Settings, SupportSession

logger = logging.getLogger(__name__)


class OperatorNotifier:
    """Сервис для уведомления оператора (админа) о новых заполненных заявках."""

    def __init__(self, bot: Bot, settings: Settings) -> None:
        self._bot = bot
        self._settings = settings

    async def send_ticket(self, session: SupportSession) -> None:
        """Формирует и отправляет сообщение с деталями заявки на консультацию."""
        req = session.request

        lines = [
            "🚀 <b>НОВАЯ ЗАЯВКА НА АВТОМАТИЗАЦИЮ</b>",
            "",
            f"👤 <b>Имя</b>: {escape(req.name or 'Не указано')}",
            f"📞 <b>Контакт</b>: {escape(req.contact or 'Не указано')}",
            "",
            "<b>Задача</b>:",
            escape(req.business_task or "Описание отсутствует"),
            "",
            f"🛠 <b>Инструменты</b>: {escape(req.current_tools or 'Не указаны')}",
            f"💰 <b>Бюджет</b>: {escape(req.budget_range or 'Не определен')}",
            f"⏳ <b>Срочность</b>: {escape(req.urgency or 'Не указана')}",
            "",
            "---",
            f"🆔 <b>User ID</b>: <code>{session.user_id}</code>",
            (
                f"🔗 <b>Username</b>: @{escape(session.telegram_username)}"
                if session.telegram_username
                else "🔗 <b>Username</b>: отсутствует"
            ),
        ]

        try:
            await self._bot.send_message(
                self._settings.operator_chat_id,
                "\n".join(lines),
                parse_mode="HTML",
            )
        except TelegramForbiddenError as exc:
            logger.error(
                "Не удалось отправить заявку оператору (chat_id=%s): бот не может писать "
                "этому получателю — укажите в OPERATOR_CHAT_ID числовой id человека или канала, "
                "а не id другого бота. Ошибка Telegram: %s",
                self._settings.operator_chat_id,
                exc,
            )
        except TelegramBadRequest as exc:
            logger.error(
                "Telegram отклонил сообщение оператору (chat_id=%s): %s",
                self._settings.operator_chat_id,
                exc,
            )
