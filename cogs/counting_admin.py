"""Админские команды для считалочки."""
from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from config import COUNTING_FILE, DATA_LOCK
from cogs.counting_settings import INITIAL_MISTAKES, MAX_MISTAKES
from utils import handle_app_command_error, load_counting, save_json_file

log = logging.getLogger(__name__)


class CountingAdmin(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_app_command_error(self, interaction, error):
        await handle_app_command_error(interaction, error)

    @app_commands.command(name="counting_setup", description="Настроить канал для считалочки")
    @app_commands.describe(channel="Канал, в котором будет идти игра")
    @app_commands.default_permissions(administrator=True)
    async def counting_setup(self, interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        async with DATA_LOCK:
            all_counting = load_counting()
            all_counting[str(interaction.guild.id)] = {
                "channel_id": channel.id,
                "current_count": 1,
                "last_user_id": None,
                "high_score": 0,
                "users": {},
                "last_break": None,
                "on_record_streak": False,
                "mistakes_remaining": INITIAL_MISTAKES,
                "mistakes_max": MAX_MISTAKES,
                "miracle_used": False,
            }
            saved = save_json_file(COUNTING_FILE, all_counting)

        if not saved:
            await interaction.response.send_message(
                "❌ Не удалось сохранить настройки считалочки.", ephemeral=True
            )
            return

        log.info(
            "[COUNTING] Канал считалочки настроен: guild=%s channel=%s admin=%s",
            interaction.guild.id, channel.id, interaction.user.id,
        )
        await interaction.response.send_message(
            f"✅ Считалочка настроена на канал {channel.mention}!\n"
            "Начинайте с числа **1**. Нельзя писать дважды подряд.\n"
            f"🛡️ Общая милость: **{INITIAL_MISTAKES}/{MAX_MISTAKES}**.",
            ephemeral=True,
        )

    @app_commands.command(name="counting_reset", description="Сбросить текущий счёт в считалочке")
    @app_commands.default_permissions(administrator=True)
    async def counting_reset(self, interaction: discord.Interaction) -> None:
        async with DATA_LOCK:
            all_counting = load_counting()
            counting = all_counting.get(str(interaction.guild.id))
            if not counting:
                await interaction.response.send_message(
                    "❌ Считалочка не настроена на этом сервере.", ephemeral=True
                )
                return
            counting["current_count"] = 1
            counting["last_user_id"] = None
            counting["last_break"] = None
            counting["on_record_streak"] = False
            counting["mistakes_remaining"] = INITIAL_MISTAKES
            counting["mistakes_max"] = MAX_MISTAKES
            counting["miracle_used"] = False
            counting.pop("refund_retry_number", None)
            saved = save_json_file(COUNTING_FILE, all_counting)

        if not saved:
            await interaction.response.send_message(
                "❌ Не удалось сохранить сброс считалочки.", ephemeral=True
            )
            return

        log.info(
            "[COUNTING] Администратор сбросил счёт: guild=%s admin=%s",
            interaction.guild.id, interaction.user.id,
        )
        await interaction.response.send_message(
            "🔄 Счёт сброшен. Следующее число — **1**.\n"
            f"🛡️ Милость восстановлена: **{INITIAL_MISTAKES}/{MAX_MISTAKES}**.",
            ephemeral=True,
        )

    @app_commands.command(name="counting_give_refund", description="Выдать рефанды пользователю (Админ)")
    @app_commands.describe(
        user="Участник, которому нужно выдать рефанды",
        amount="Количество рефандов (по умолчанию 1)",
    )
    @app_commands.default_permissions(administrator=True)
    async def counting_give_refund(self, interaction: discord.Interaction, user: discord.Member, amount: int = 1) -> None:
        if amount < 1:
            await interaction.response.send_message(
                "Количество рефандов должно быть не меньше 1.", ephemeral=True
            )
            return

        async with DATA_LOCK:
            all_counting = load_counting()
            counting = all_counting.get(str(interaction.guild.id))
            if not counting:
                await interaction.response.send_message(
                    "❌ Считалочка не настроена на этом сервере.", ephemeral=True
                )
                return

            user_key = str(user.id)
            counting.setdefault("users", {})
            counting["users"].setdefault(user_key, {"messages": 0, "refunds": 0})
            counting["users"][user_key]["refunds"] += amount
            saved = save_json_file(COUNTING_FILE, all_counting)

        if not saved:
            await interaction.response.send_message(
                "❌ Не удалось сохранить рефанды.", ephemeral=True
            )
            return

        log.info(
            "[COUNTING] Администратор выдал рефанды: guild=%s admin=%s target=%s amount=%s",
            interaction.guild.id, interaction.user.id, user.id, amount,
        )
        await interaction.response.send_message(
            f"✅ {user.mention} успешно выдано **{amount}** рефанд(ов) счёта!",
            ephemeral=True,
        )

    @app_commands.command(name="counting_remove", description="Удалить канал из отслеживания и стереть статистику")
    @app_commands.default_permissions(administrator=True)
    async def counting_remove(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message("⏳ Удаляю данные считалочки...", ephemeral=True)
        async with DATA_LOCK:
            all_counting = load_counting()
            guild_key = str(interaction.guild.id)
            removed = guild_key in all_counting
            if removed:
                del all_counting[guild_key]
                saved = save_json_file(COUNTING_FILE, all_counting)
            else:
                saved = True

        if not saved:
            await interaction.edit_original_response(
                content="❌ Не удалось сохранить удаление считалочки."
            )
        elif removed:
            log.info(
                "[COUNTING] Считалочка удалена: guild=%s admin=%s",
                interaction.guild.id, interaction.user.id,
            )
            await interaction.edit_original_response(
                content="✅ Считалочка на этом сервере удалена, а статистика стёрта."
            )
        else:
            await interaction.edit_original_response(
                content="❌ На этом сервере считалочка и так не была настроена."
            )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(CountingAdmin(bot))
