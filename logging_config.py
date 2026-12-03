"""Единая настройка логирования AlaFun: консоль + ротируемый файл."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from rich.console import Console
from rich.logging import RichHandler


DEFAULT_LOG_DIR = Path(__file__).resolve().parent / "logs"
LOG_FILE_NAME = "alafun.log"


def configure_logging(log_dir: Path | str = DEFAULT_LOG_DIR) -> Console:
    """Настроить понятный консольный вывод и архив логов без Gateway-спама.

    Обычные INFO-сообщения discord.py скрыты, но WARNING/ERROR библиотеки
    остаются видимыми. Реальные восстановления Gateway отдельно агрегируются
    обработчиком on_resumed в main.py.
    """
    target_dir = Path(log_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    console = Console(stderr=True)
    console_handler = RichHandler(
        console=console,
        show_time=True,
        show_level=True,
        show_path=False,
        rich_tracebacks=True,
        tracebacks_show_locals=False,
        markup=False,
    )
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(logging.Formatter("%(name)s | %(message)s"))

    file_handler = RotatingFileHandler(
        target_dir / LOG_FILE_NAME,
        maxBytes=3 * 1024 * 1024,
        backupCount=4,
        encoding="utf-8",
        delay=True,
    )
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for old_handler in root.handlers[:]:
        root.removeHandler(old_handler)
        try:
            old_handler.close()
        except Exception:
            pass
    root.addHandler(console_handler)
    root.addHandler(file_handler)

    # discord.gateway пишет INFO при каждом успешном RESUMED. Это техническая
    # телеметрия библиотеки, а не событие приложения. Ошибки и предупреждения
    # остаются видимыми благодаря уровню WARNING.
    logging.getLogger("discord").setLevel(logging.WARNING)
    for logger_name in (
        "discord.gateway",
        "discord.client",
        "discord.http",
        "discord.state",
        "discord.ext.commands",
        "discord.app_commands",
        "asyncio",
        "PIL",
    ):
        logging.getLogger(logger_name).setLevel(logging.WARNING)

    logging.captureWarnings(True)
    return console
