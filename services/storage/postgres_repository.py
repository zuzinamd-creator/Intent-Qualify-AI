import logging
from typing import Any, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy import select
from core import SupportSession
from .models import UserSessionModel, Base

logger = logging.getLogger(__name__)

class PostgresSessionRepository:
    """
    Репозиторий для управления сессиями пользователей в PostgreSQL.
    Реализует задачи:
    1. Постоянное хранение (Persistence)
    2. Аудит диалогов (Logging & Tracking)
    """

    def __init__(self, database_url: str):
        # Используем pool_pre_ping для автоматического переподключения, если Docker перезапустил базу
        self.engine = create_async_engine(
            database_url, 
            pool_pre_ping=True,
            echo=False
        )
        self.session_factory = async_sessionmaker(
            self.engine, 
            expire_on_commit=False, # Критично: позволяет использовать объект после сохранения
            class_=AsyncSession
        )

    async def create_tables(self) -> None:
        """Создает таблицы в базе данных при запуске приложения."""
        try:
            async with self.engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            logger.info("Database tables created/verified successfully.")
        except Exception as e:
            logger.error(f"Failed to create database tables: {e}")
            raise

    async def get_or_create(
        self, 
        user_id: int, 
        telegram_username: Optional[str] = None, 
        telegram_first_name: Optional[str] = None
    ) -> UserSessionModel:
        """
        Получает существующую сессию или создает новую.
        Обеспечивает непрерывность диалога (Пункт 1).
        """
        async with self.session_factory() as session:
            async with session.begin():
                res = await session.execute(
                    select(UserSessionModel).where(UserSessionModel.user_id == user_id)
                )
                db_session = res.scalar_one_or_none()
                
                if not db_session:
                    db_session = UserSessionModel(
                        user_id=user_id,
                        telegram_username=telegram_username,
                        telegram_first_name=telegram_first_name,
                        data=SupportSession.default_storage_data(),
                        history=[],
                        last_assistant_message=None,
                    )
                    session.add(db_session)
                    await session.flush() # Получаем ID без закрытия транзакции
                    logger.info(f"Created new session for user {user_id} (@{telegram_username})")
                
                return db_session

    async def update_session(
        self,
        user_id: int,
        data: dict[str, Any],
        history: List[Any],
        last_msg: Optional[str] = None,
    ) -> None:
        """
        Обновляет данные сессии и сохраняет историю для аудита (Пункт 3).
        Поле data — канонический JSON: {started, submitted, request: {...}}.
        """
        async with self.session_factory() as session:
            async with session.begin():
                db_session = await session.get(UserSessionModel, user_id)
                if db_session:
                    db_session.data = dict(data)
                    
                    # Сохраняем историю сообщений (преобразуем объекты сообщений в словари)
                    db_session.history = [
                        m.model_dump() if hasattr(m, "model_dump") else m 
                        for m in history
                    ]
                    
                    db_session.last_assistant_message = last_msg
                    logger.debug(f"Session updated for user {user_id}")
                else:
                    logger.warning(f"Attempted to update non-existent session for user {user_id}")

    async def clear_session(self, user_id: int) -> None:
        """
        Удаляет данные сессии после успешной отправки заявки,
        но можно оставить историю для последующего анализа.
        """
        async with self.session_factory() as session:
            async with session.begin():
                db_session = await session.get(UserSessionModel, user_id)
                if db_session:
                    db_session.data = SupportSession.default_storage_data()
                    db_session.last_assistant_message = None
                    logger.info(f"Session data cleared for user {user_id}")

    async def close(self) -> None:
        """Закрывает соединение с базой данных."""
        await self.engine.dispose()