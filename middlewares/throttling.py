from typing import Any, Awaitable, Callable, Dict
from aiogram import BaseMiddleware
from aiogram.types import Message
from cachetools import TTLCache

class ThrottlingMiddleware(BaseMiddleware):
    def __init__(self, time_limit: int = 2):
        """
        :param time_limit: Минимальное время между сообщениями в секундах.
        """
        # Создаем кэш на 10 000 пользователей, где записи удаляются через time_limit секунд
        self.limit = TTLCache(maxsize=10_000, ttl=time_limit)
        super().__init__()

    async def __call__(
        self,
        handler: Callable[[Message, Dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: Dict[str, Any],
    ) -> Any:
        user_id = event.from_user.id

        # Если ID пользователя в кэше — значит он прислал сообщение слишком быстро
        if user_id in self.limit:
            # Бот просто игнорирует сообщение. Можно добавить ответ, но в спам-фильтрах лучше молчать.
            return 

        # Если пользователя нет в кэше — запоминаем его и пропускаем сообщение дальше
        self.limit[user_id] = None
        return await handler(event, data)