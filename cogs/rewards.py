"""Логика наград и просмотр статистики."""
from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from config import COUNTS_FILE, DATA_LOCK
from utils import (
    find_rewards_for_channel, handle_app_command_error, load_counts,
    load_rewards, save_json_file,
)

log = logging.getLogger(__name__)

class Rewards(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_app_command_error(self, interaction, error):
        await handle_app_command_error(interaction, error)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        async with DATA_LOCK:
            rewards = load_rewards()
            channel_rewards = find_rewards_for_channel(rewards, message.channel.id)
            if not channel_rewards:
                return

            counts = load_counts()
            user_key = str(message.author.id)
            new_count = counts.get(user_key, 0) + 1
            counts[user_key] = new_count
            if not save_json_file(COUNTS_FILE, counts):
                log.error(
                    "[REWARDS] Не удалось сохранить счётчик сообщений: guild=%s user=%s",
                    message.guild.id, message.author.id,
                )

        for reward in channel_rewards:
            if new_count != reward["required_messages"]:
                continue
            role = message.guild.get_role(reward["role_id"])
            if role is None:
                log.warning("Reward role %s not found in guild %s", reward["role_id"], message.guild.id)
                continue
            if not isinstance(message.author, discord.Member):
                continue
            if role in message.author.roles:
                continue
            try:
                await message.author.add_roles(role, reason=f"Награда за {new_count} сообщений")
                log.info(
                    "[REWARDS] Роль выдана: guild=%s user=%s role=%s message_count=%s",
                    message.guild.id, message.author.id, role.id, new_count,
                )
            except discord.Forbidden as exc:
                log.warning("Нет прав выдать роль %s: %s", role.id, exc)
            except discord.HTTPException as exc:
                log.warning("Не удалось выдать роль %s: %s", role.id, exc)

    @app_commands.command(name="count_stats", description="Статистика сообщений в отслеживаемых каналах")
    @app_commands.describe(user="Участник (если не указан — сумма по всем)")
    @app_commands.default_permissions(administrator=True)
    async def count_stats(self, interaction: discord.Interaction, user: discord.Member | None = None) -> None:
        async with DATA_LOCK:
            counts = load_counts()
        if user is None:
            total = sum(counts.values())
            await interaction.response.send_message(
                f"Всего сообщений в отслеживаемых каналах: **{total}**.", ephemeral=True)
            return
        total = counts.get(str(user.id), 0)
        await interaction.response.send_message(
            f"У {user.mention} **{total}** сообщений в отслеживаемых каналах.", ephemeral=True)

async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Rewards(bot))