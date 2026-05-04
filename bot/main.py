import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties

from bot.handlers import router
from middlewares.throttling import ThrottlingMiddleware 
from core import get_settings, setup_logging
from services import ConsultationWorkflowService
from services.assistant import ConsultationAssistant
from services.storage.postgres_repository import PostgresSessionRepository
from services.telegram import OperatorNotifier

logger = logging.getLogger(__name__)


async def run_bot() -> None:
    # Инициализация настроек и логирования
    settings = get_settings()
    setup_logging(settings.log_level)

    # Инициализация бота
    bot = Bot(token=settings.telegram_bot_token, default=DefaultBotProperties())
    
    # Настройка постоянного хранилища
    # Используем URL из настроек, который проброшен через Docker Compose
    session_repository = PostgresSessionRepository(settings.database_url)
    await session_repository.create_tables() # Автоматическое создание таблиц при старте
    
    # Инициализация сервисов
    assistant = ConsultationAssistant(settings)
    notifier = OperatorNotifier(bot, settings)
    workflow = ConsultationWorkflowService(
        assistant=assistant,
        notifier=notifier,
        session_repository=session_repository,
    )

    # Настройка диспетчера
    dp = Dispatcher()
    
    # Регистрация лимитов
    dp.message.middleware(ThrottlingMiddleware(time_limit=2))
    
    # Регистрация роутеров и передача зависимостей в context
    dp.include_router(router)
    dp["session_repository"] = session_repository
    dp["workflow"] = workflow

    logger.info("Starting consultation intake bot (Automation Specialist Assistant)")
    
    try:
        # Запуск бесконечного цикла опроса (polling)
        await dp.start_polling(bot)
    except Exception as e:
        logger.error(f"Critical error during bot polling: {e}")
    finally:
        # Безопасное закрытие всех ресурсов
        logger.info("Shutting down bot and closing connections...")
        await workflow.close()
        # Закрываем сессии базы данных
        await session_repository.close()
        # Закрываем сессию Telegram API
        await bot.session.close()

if __name__ == "__main__":
    import asyncio
    try:
        asyncio.run(run_bot())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped manually")