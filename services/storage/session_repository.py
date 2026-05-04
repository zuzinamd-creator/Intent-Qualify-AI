from core import ConsultationRequest


class InMemorySessionRepository:
    """Репозиторий для хранения сессий консультаций в оперативной памяти."""

    def __init__(self) -> None:
        self._sessions: dict[int, ConsultationRequest] = {}

    def get_or_create(
        self,
        user_id: int,
        chat_id: int,
        telegram_username: str | None,
        telegram_first_name: str | None,
    ) -> ConsultationRequest:
        """Получает существующую сессию пользователя или создает новую."""
        session = self._sessions.get(user_id)
        
        if session is None:
            session = ConsultationRequest(
                user_id=user_id,
                chat_id=chat_id,
                telegram_username=telegram_username,
                telegram_first_name=telegram_first_name,
            )
            self._sessions[user_id] = session
            return session

        # Обновляем метаданные пользователя, если они изменились
        session.chat_id = chat_id
        session.telegram_username = telegram_username
        session.telegram_first_name = telegram_first_name
        return session

    def reset(self, user_id: int) -> None:
        """Сбрасывает данные консультации для конкретного пользователя."""
        if user_id in self._sessions:
            self._sessions[user_id].reset()