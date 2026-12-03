from __future__ import annotations

import logging
import sys
import time

import discord
from discord.ext import commands
from dotenv import load_dotenv
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from logging_config import configure_logging

load_dotenv()
console = configure_logging()
log = logging.getLogger("alafun")

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN") or os.getenv("DISCORD_BOT_TOKEN")


COGS_TO_LOAD = (
    "cogs.fun",
    "cogs.rewards",
    "cogs.counting",
    "cogs.easter_eggs",
    "cogs.nominations",
    "cogs.nominations_admin",
    "cogs.rewards_admin",
    "cogs.role_panels",
    "cogs.counting_admin",
    "cogs.guild_audit",
    "cogs.guild_departure",
)


class AlaFunBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self._ready_banner_shown = False
        self._resume_count = 0
        self._resume_window_started = time.monotonic()

    async def setup_hook(self) -> None:
        started = time.perf_counter()
        log.info("[STARTUP] Начинаю загрузку расширений: %s", len(COGS_TO_LOAD))

        for extension in COGS_TO_LOAD:
            extension_started = time.perf_counter()
            try:
                await self.load_extension(extension)
            except Exception:
                log.exception("[STARTUP] Не удалось загрузить расширение %s", extension)
                raise
            elapsed = time.perf_counter() - extension_started
            log.info("[COG] Загружен %-28s %.2f с", extension, elapsed)

        sync_started = time.perf_counter()
        try:
            synced = await self.tree.sync()
        except Exception:
            log.exception("[STARTUP] Не удалось синхронизировать slash-команды")
            raise

        log.info(
            "[STARTUP] Slash-команды синхронизированы: %s за %.2f с",
            len(synced),
            time.perf_counter() - sync_started,
        )
        log.info(
            "[STARTUP] Расширения загружены за %.2f с",
            time.perf_counter() - started,
        )


bot = AlaFunBot()


@bot.event
async def on_ready() -> None:
    user = bot.user
    latency_ms = round(bot.latency * 1000, 1) if bot.latency is not None else -1
    if not bot._ready_banner_shown:
        console.print(
            Panel.fit(
                f"[bold green]Успешный вход![/bold green]\n"
                f"Аккаунт: [cyan]{user}[/cyan] (ID: {user.id if user else '?'})\n"
                f"Серверов: [white]{len(bot.guilds)}[/white] · Gateway: [white]{latency_ms} мс[/white]",
                title="[bold green]✅ AlaFun онлайн[/bold green]",
                border_style="green",
            )
        )
        log.info(
            "[SYSTEM] Бот готов: user_id=%s guilds=%s latency_ms=%s",
            user.id if user else None,
            len(bot.guilds),
            latency_ms,
        )

        # Полный список серверов выводим один раз при первом успешном запуске.
        # При обычном reconnect список не дублируется.
        guilds = sorted(bot.guilds, key=lambda guild: (guild.name.casefold(), guild.id))
        table = Table(
            title=f"СЕРВЕРЫ ALAfun · {len(guilds)}",
            header_style="bold bright_cyan",
            border_style="bright_black",
            show_lines=False,
        )
        table.add_column("№", justify="right", style="dim", no_wrap=True)
        table.add_column("Название", min_width=16)
        table.add_column("Guild ID", style="cyan", no_wrap=True)
        table.add_column("Участников", justify="right", no_wrap=True)

        if guilds:
            for index, guild in enumerate(guilds, start=1):
                member_count = (
                    str(guild.member_count)
                    if guild.member_count is not None
                    else "неизвестно"
                )
                table.add_row(
                    str(index),
                    Text(guild.name),
                    str(guild.id),
                    member_count,
                )
                log.info(
                    "[GUILD] Сервер бота: name=%r id=%s members=%s",
                    guild.name,
                    guild.id,
                    member_count,
                )
        else:
            table.add_row("—", "Бот пока не состоит ни в одном сервере", "—", "—")

        console.print(table)
        bot._ready_banner_shown = True
    else:
        # on_ready может вызываться повторно после полного переподключения.
        log.info(
            "[CONNECTION] Discord снова готов: guilds=%s latency_ms=%s",
            len(bot.guilds),
            latency_ms,
        )


@bot.event
async def on_resumed() -> None:
    """Не спамить каждым RESUMED: показывать первое и сводку раз в 5 минут."""
    bot._resume_count += 1
    now = time.monotonic()
    elapsed = now - bot._resume_window_started

    if elapsed >= 300:
        level = logging.WARNING if bot._resume_count >= 3 else logging.INFO
        log.log(
            level,
            "[CONNECTION] Сводка за %.1f мин.: восстановлений Gateway — %s.",
            elapsed / 60,
            bot._resume_count,
        )
        bot._resume_count = 0
        bot._resume_window_started = now
    elif bot._resume_count == 1:
        log.info("[CONNECTION] Сессия Discord Gateway восстановлена.")


@bot.event
async def on_guild_join(guild: discord.Guild) -> None:
    """Зафиксировать, когда бота добавили на новый сервер."""
    log.info(
        "[GUILD] Бота добавили на сервер: name=%r id=%s members=%s",
        guild.name,
        guild.id,
        guild.member_count if guild.member_count is not None else "неизвестно",
    )


@bot.event
async def on_guild_remove(guild: discord.Guild) -> None:
    """Зафиксировать удаление бота с сервера."""
    log.warning(
        "[GUILD] Бот удалён с сервера: name=%r id=%s",
        guild.name,
        guild.id,
    )


def main() -> None:
    if not DISCORD_TOKEN:
        log.critical("[STARTUP] DISCORD_TOKEN не задан. Проверьте .env.")
        sys.exit(1)

    console.print(
        Panel.fit(
            "[bold green]AlaFun запускается...[/bold green]\n"
            "[dim]Императоры наблюдают за вами[/dim]\n"
            "[dim]Логи: logs/alafun.log[/dim]",
            title="[bold yellow]⚙️ Инициализация[/bold yellow]",
            border_style="blue",
        )
    )
    log.info("[SYSTEM] Запуск процесса AlaFun")
    bot.run(DISCORD_TOKEN, log_handler=None)


if __name__ == "__main__":
    main()
