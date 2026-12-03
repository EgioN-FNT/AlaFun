"""Админские команды для наград и ролей."""
from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

from config import (
    COLOR_ROLE_BOTTOM_ID, COLOR_ROLE_TOP_ID, COUNTS_FILE, DATA_LOCK,
    HISTORY_SCAN_DEFAULT, HISTORY_SCAN_MAX, REWARDS_FILE,
)
from utils import (
    find_rewards_for_channel, handle_app_command_error, load_counts,
    load_rewards, save_json_file,
)

log = logging.getLogger(__name__)

class ColorRoleCleanupView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Очистить", style=discord.ButtonStyle.primary,
        custom_id="cleanup_color_roles_btn", emoji="🧹",
    )
    async def cleanup_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not isinstance(interaction.user, discord.Member):
            return
        guild = interaction.guild
        if guild is None:
            return

        top_role = guild.get_role(COLOR_ROLE_TOP_ID)
        bottom_role = guild.get_role(COLOR_ROLE_BOTTOM_ID)
        if not top_role or not bottom_role:
            await interaction.response.send_message("Ошибка: роли-маркеры не найдены на сервере.", ephemeral=True)
            return

        roles_to_remove = [
            r for r in interaction.user.roles
            if bottom_role.position < r.position < top_role.position
        ]
        if not roles_to_remove:
            await interaction.response.send_message("У вас нет цветовых ролей для удаления.", ephemeral=True)
            return

        confirm_view = discord.ui.View(timeout=60)

        async def confirm_callback(ci: discord.Interaction):
            await ci.response.defer(ephemeral=True)
            for i in range(0, len(roles_to_remove), 10):
                chunk = roles_to_remove[i:i + 10]
                try:
                    await interaction.user.remove_roles(*chunk)
                    await asyncio.sleep(1.0)
                except discord.HTTPException as exc:
                    log.warning("Failed to remove some roles: %s", exc)
                    await ci.followup.send("Произошла ошибка при удалении некоторых ролей.", ephemeral=True)
                    return
            log.info(
                "[ROLES] Пользователь очистил цветовые роли: guild=%s user=%s removed=%s",
                guild.id, interaction.user.id, len(roles_to_remove),
            )
            await ci.followup.send(f"Успешно удалено {len(roles_to_remove)} цветовых ролей!", ephemeral=True)

        async def cancel_callback(ci: discord.Interaction):
            await ci.response.send_message("Удаление ролей отменено.", ephemeral=True)

        confirm_button = discord.ui.Button(label="Да, удалить", style=discord.ButtonStyle.danger, emoji="🗑️")
        confirm_button.callback = confirm_callback
        cancel_button = discord.ui.Button(label="Отмена", style=discord.ButtonStyle.secondary)
        cancel_button.callback = cancel_callback
        confirm_view.add_item(confirm_button)
        confirm_view.add_item(cancel_button)

        await interaction.response.send_message(
            f"Вы уверены, что хотите удалить **{len(roles_to_remove)}** цветовых ролей? Это действие нельзя отменить.",
            view=confirm_view, ephemeral=True,
        )

class RewardsAdmin(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self) -> None:
        self.bot.add_view(ColorRoleCleanupView())

    async def cog_app_command_error(self, interaction, error):
        await handle_app_command_error(interaction, error)

    @app_commands.command(name="setup_cleanup", description="Отправить сообщение с кнопкой очистки ролей")
    @app_commands.default_permissions(administrator=True)
    async def setup_cleanup(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="Очистка цветовых ролей",
            description="Нажмите на кнопку ниже, чтобы удалить все цветовые роли.",
            color=discord.Color.blue(),
        )
        await interaction.response.send_message(embed=embed, view=ColorRoleCleanupView())

    @app_commands.command(name="reward_add", description="Добавить или обновить награду за сообщения")
    @app_commands.describe(
        channel="Канал, в котором считаются сообщения",
        role="Роль, которая выдаётся за достижение порога",
        messages="Сколько сообщений нужно набрать",
    )
    @app_commands.default_permissions(administrator=True)
    async def reward_add(self, interaction: discord.Interaction, channel: discord.TextChannel, role: discord.Role, messages: int) -> None:
        if messages < 1:
            await interaction.response.send_message("Число сообщений должно быть не меньше 1.", ephemeral=True)
            return

        async with DATA_LOCK:
            rewards = load_rewards()
            overwritten = False
            for item in rewards:
                if item["channel_id"] == channel.id and item["role_id"] == role.id:
                    item["required_messages"] = messages
                    overwritten = True
                    break
            if not overwritten:
                rewards.append({
                    "channel_id": channel.id,
                    "role_id": role.id,
                    "required_messages": messages,
                })
            saved = save_json_file(REWARDS_FILE, rewards)

        if not saved:
            await interaction.response.send_message("Не удалось сохранить rewards.json.", ephemeral=True)
            return

        action = "обновлена" if overwritten else "добавлена"
        log.info(
            "[REWARDS] Настройка награды %s: guild=%s admin=%s channel=%s role=%s threshold=%s",
            action, interaction.guild.id, interaction.user.id, channel.id, role.id, messages,
        )
        await interaction.response.send_message(
            f"Награда {action}: канал {channel.mention}, роль {role.mention}, сообщений: **{messages}**.", ephemeral=True)

    @app_commands.command(name="reward_list", description="Показать все награды за сообщения")
    @app_commands.default_permissions(administrator=True)
    async def reward_list(self, interaction: discord.Interaction) -> None:
        async with DATA_LOCK:
            rewards = load_rewards()
        if not rewards:
            await interaction.response.send_message("Награды ещё не настроены.", ephemeral=True)
            return

        guild = interaction.guild
        lines: list[str] = []
        for item in rewards:
            channel = guild.get_channel(item["channel_id"]) if guild else None
            role = guild.get_role(item["role_id"]) if guild else None
            ch = f"#{channel.name}" if channel else f"#{item['channel_id']}"
            rl = f"@{role.name}" if role else f"@{item['role_id']}"
            lines.append(f"Канал: {ch}, Роль: {rl}, Сообщений: {item['required_messages']}")
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    @app_commands.command(name="reward_remove", description="Удалить награду за сообщения в канале")
    @app_commands.describe(
        channel="Канал, настройку которого нужно удалить",
        role="Роль (если не указана — удалятся ВСЕ награды этого канала)",
    )
    @app_commands.default_permissions(administrator=True)
    async def reward_remove(self, interaction: discord.Interaction, channel: discord.TextChannel, role: discord.Role | None = None) -> None:
        async with DATA_LOCK:
            rewards = load_rewards()
            if role is None:
                remaining = [r for r in rewards if r["channel_id"] != channel.id]
            else:
                remaining = [r for r in rewards if not (r["channel_id"] == channel.id and r["role_id"] == role.id)]
            if len(remaining) == len(rewards):
                await interaction.response.send_message("Награда не найдена.", ephemeral=True)
                return
            saved = save_json_file(REWARDS_FILE, remaining)

        if not saved:
            await interaction.response.send_message("Не удалось сохранить rewards.json.", ephemeral=True)
            return

        log.info(
            "[REWARDS] Настройка награды удалена: guild=%s admin=%s channel=%s role=%s",
            interaction.guild.id, interaction.user.id, channel.id, role.id if role else "ALL",
        )
        if role is None:
            await interaction.response.send_message(f"Все награды канала {channel.mention} удалены.", ephemeral=True)
        else:
            await interaction.response.send_message(f"Награда для канала {channel.mention} и роли {role.mention} удалена.", ephemeral=True)

    @app_commands.command(name="count_history", description="Просканировать историю канала в статистику")
    @app_commands.describe(
        channel="Канал, историю которого нужно просканировать",
        limit="Сколько сообщений просмотреть (по умолчанию 1000, максимум 5000)",
    )
    @app_commands.default_permissions(administrator=True)
    async def count_history(self, interaction: discord.Interaction, channel: discord.TextChannel, limit: int = HISTORY_SCAN_DEFAULT) -> None:
        scan_limit = min(max(limit, 1), HISTORY_SCAN_MAX)

        async with DATA_LOCK:
            rewards = load_rewards()
        if not find_rewards_for_channel(rewards, channel.id):
            await interaction.response.send_message(f"Канал {channel.mention} не в списке отслеживания.", ephemeral=True)
            return

        log.info(
            "[REWARDS] Начато сканирование истории: guild=%s admin=%s channel=%s limit=%s",
            interaction.guild.id, interaction.user.id, channel.id, scan_limit,
        )
        await interaction.response.send_message("Начинаю сканирование истории... Это может занять некоторое время.", ephemeral=True)

        new_counts: dict[str, int] = {}
        try:
            async for msg in channel.history(limit=scan_limit):
                if msg.author.bot:
                    continue
                k = str(msg.author.id)
                new_counts[k] = new_counts.get(k, 0) + 1
        except discord.Forbidden:
            log.warning(
                "[REWARDS] Нет прав на чтение истории: guild=%s admin=%s channel=%s",
                interaction.guild.id, interaction.user.id, channel.id,
            )
            await interaction.followup.send(f"Нет прав на чтение истории в {channel.mention}.", ephemeral=True)
            return
        except discord.HTTPException as exc:
            log.warning("History scan failed in #%s: %s", channel.id, exc)
            await interaction.followup.send("Не удалось просканировать историю канала.", ephemeral=True)
            return

        async with DATA_LOCK:
            counts = load_counts()
            for k, extra in new_counts.items():
                counts[k] = counts.get(k, 0) + extra
            saved = save_json_file(COUNTS_FILE, counts)

        if not saved:
            await interaction.followup.send("Не удалось сохранить counts.json.", ephemeral=True)
            return

        log.info(
            "[REWARDS] Сканирование истории завершено: guild=%s admin=%s channel=%s scanned_limit=%s active_users=%s",
            interaction.guild.id, interaction.user.id, channel.id, scan_limit, len(new_counts),
        )
        await interaction.followup.send(
            f"Сканирование завершено! Обработано {scan_limit} сообщений. Статистика обновлена.", ephemeral=True)

async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(RewardsAdmin(bot))