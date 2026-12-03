"""Пасхалки и скрытые реакции."""
from __future__ import annotations

import asyncio
import logging

import discord
from discord.ext import commands

from config import EMPEROR_CHANNEL_ID, EMPEROR_GIF_PATH, FNT_GIF_PATH

log = logging.getLogger(__name__)

class EasterEggs(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def send_gif(self, message: discord.Message, filepath: str, reply_text: str | None = None) -> None:
        """Вспомогательная функция для отправки гифок с обработкой ошибок."""
        try:
            await message.channel.send(file=discord.File(filepath))
            log.info(
                "[EASTER] Пасхалка отправлена: guild=%s channel=%s user=%s asset=%s",
                message.guild.id if message.guild else None,
                message.channel.id,
                message.author.id,
                filepath,
            )
            if reply_text:
                await asyncio.sleep(0.5)
                await message.channel.send(reply_text)
        except FileNotFoundError:
            log.error("Файл %s не найден в папке с ботом!", filepath)
        except discord.HTTPException as exc:
            log.warning("Не удалось отправить пасхалку (%s): %s", filepath, exc)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        content_lower = message.content.lower()

        # Пасхалка 1: Слава Императору (только в определенном канале)
        if message.channel.id == EMPEROR_CHANNEL_ID and "слава императору" in content_lower:
            await self.send_gif(message, EMPEROR_GIF_PATH, "Правильнее будет Императорам")
            return

        # Пасхалка 2: Во имя FNT (работает везде)
        if "во имя fnt" in content_lower:
            await self.send_gif(message, FNT_GIF_PATH)
            return

async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(EasterEggs(bot))