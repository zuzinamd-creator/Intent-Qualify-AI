from typing import Any, Optional

from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import BigInteger, Text

class Base(DeclarativeBase):
    """Базовый класс для всех моделей базы данных."""
    pass

class UserSessionModel(Base):
    """
    Модель для хранения сессий пользователей и аудита диалогов.
    
    Реализует:
    1. Persistence (Пункт 1) — сохранение состояния диалога между перезагрузками.
    2. Logging & Tracking (Пункт 3) — сохранение полной истории сообщений.
    """
    __tablename__ = "user_sessions"

    # Уникальный ID пользователя в Telegram
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    
    # Юзернейм пользователя
    telegram_username: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    
    # Имя пользователя из профиля Telegram
    telegram_first_name: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # ------------------------------------------

    # Здесь храним текущее состояние ConsultationRequest в виде JSON
    # Используем JSONB для эффективного хранения и возможности поиска по полям в Postgres
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default='{}')
    
    # Здесь храним всю историю сообщений для аудита
    # Позволяет анализировать, на каком этапе пользователи прекращают общение
    history: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default='[]')
    
    # Последнее сообщение ассистента для восстановления контекста при перезагрузке
    last_assistant_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:
        return (
            f"<UserSessionModel(user_id={self.user_id}, "
            f"username={self.telegram_username}, "
            f"ready_to_submit={self.data.get('ready_to_submit', False)})>"
        )