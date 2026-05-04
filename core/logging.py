import logging
from logging.config import dictConfig


def setup_logging(level: str = "INFO") -> None:
    """
    Настройка логирования проекта.
    Обеспечивает чистый вывод в консоль и ограничивает шум от сторонних библиотек.
    """
    dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {
                "standard": {
                    "format": "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
                }
            },
            "handlers": {
                "console": {
                    "class": "logging.StreamHandler",
                    "formatter": "standard",
                    "level": level.upper(),
                }
            },
            "root": {
                "handlers": ["console"],
                "level": level.upper(),
            },
        }
    )
    # Подавление слишком подробных логов от библиотек
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("aiogram").setLevel(logging.INFO)
    logging.getLogger("openai").setLevel(logging.WARNING)