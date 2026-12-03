"""One-time, owner-only command for a polite/funny AlaFun departure."""
from __future__ import annotations

import logging
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from config import EMPEROR_GIF_PATH

log = logging.getLogger(__name__)


class GuildDeparture(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _is_application_owner(self, user_id: int) -> bool:
        """Only the Discord application's owner may run this command."""
        try:
            app_info = await self.bot.application_info()
        except discord.HTTPException:
            log.exception("Could not retrieve Discord application info")
            return False

        owner = getattr(app_info, "owner", None)
        if getattr(owner, "id", None) == user_id:
            return True

        # Team-owned applications: permit the team owner, not every team member.
        team = getattr(app_info, "team", None)
        return getattr(team, "owner_id", None) == user_id

    @staticmethod
    def _find_announcement_channel(guild: discord.Guild, bot_member: discord.Member | None) -> tuple[discord.TextChannel | None, bool]:
        """Return a sendable text channel and whether it permits file uploads."""
        if bot_member is None:
            return None, False

        candidates: list[discord.TextChannel] = []
        if isinstance(guild.system_channel, discord.TextChannel):
            candidates.append(guild.system_channel)
        candidates.extend(
            channel for channel in sorted(guild.text_channels, key=lambda item: item.position)
            if channel not in candidates
        )

        text_only_fallback: discord.TextChannel | None = None
        for channel in candidates:
            permissions = channel.permissions_for(bot_member)
            if not (permissions.view_channel and permissions.send_messages):
                continue
            if permissions.attach_files:
                return channel, True
            if text_only_fallback is None:
                text_only_fallback = channel

        return text_only_fallback, False

    @app_commands.command(
        name="guild_leave",
        description="Отправить прощальное сообщение и вывести AlaFun с сервера",
    )
    @app_commands.describe(guild_id="ID сервера, с которого нужно вывести AlaFun")
    async def guild_leave(self, interaction: discord.Interaction, guild_id: str) -> None:
        if not await self._is_application_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ Эта команда доступна только владельцу Discord-приложения AlaFun.",
                ephemeral=True,
            )
            return

        try:
            target_guild_id = int(guild_id.strip())
        except (AttributeError, TypeError, ValueError):
            await interaction.response.send_message(
                "❌ Укажи корректный числовой Guild ID.", ephemeral=True
            )
            return

        guild = self.bot.get_guild(target_guild_id)
        if guild is None:
            await interaction.response.send_message(
                "❌ AlaFun не найден на сервере с таким ID.", ephemeral=True
            )
            return

        if interaction.guild_id == guild.id:
            location_note = " Команду лучше вызывать с другого сервера, чтобы не потерять контекст подтверждения."
        else:
            location_note = ""

        view = discord.ui.View(timeout=60)
        confirm_button = discord.ui.Button(
            label="Отправить сообщение и выйти",
            style=discord.ButtonStyle.danger,
            emoji="🚪",
        )
        cancel_button = discord.ui.Button(
            label="Отмена",
            style=discord.ButtonStyle.secondary,
        )

        async def confirm_callback(button_interaction: discord.Interaction) -> None:
            if button_interaction.user.id != interaction.user.id:
                await button_interaction.response.send_message(
                    "Это подтверждение принадлежит другому пользователю.", ephemeral=True
                )
                return
            if not await self._is_application_owner(button_interaction.user.id):
                await button_interaction.response.send_message(
                    "⛔ Только владелец приложения может подтвердить выход.", ephemeral=True
                )
                return

            await button_interaction.response.defer(ephemeral=True, thinking=True)
            await self._send_message_and_leave(button_interaction, guild)
            view.stop()

        async def cancel_callback(button_interaction: discord.Interaction) -> None:
            if button_interaction.user.id != interaction.user.id:
                await button_interaction.response.send_message(
                    "Это подтверждение принадлежит другому пользователю.", ephemeral=True
                )
                return
            await button_interaction.response.edit_message(
                content="Отменено. AlaFun остаётся на сервере.", embed=None, view=None
            )
            view.stop()

        confirm_button.callback = confirm_callback
        cancel_button.callback = cancel_callback
        view.add_item(confirm_button)
        view.add_item(cancel_button)

        embed = discord.Embed(
            title="🚪 Выход AlaFun с сервера",
            description=(
                f"Сервер: **{discord.utils.escape_markdown(guild.name)}**\n"
                f"Guild ID: `{guild.id}`\n\n"
                "После подтверждения бот отправит одно сообщение владельцу сервера "
                "с прикреплённой `vapseto.gif`, а затем покинет сервер."
                f"{location_note}"
            ),
            color=discord.Color.dark_red(),
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    async def _send_message_and_leave(
        self, interaction: discord.Interaction, guild: discord.Guild
    ) -> None:
        bot_member = guild.me
        if bot_member is None and self.bot.user is not None:
            bot_member = guild.get_member(self.bot.user.id)

        channel, can_attach = self._find_announcement_channel(guild, bot_member)
        announcement_sent = False
        gif_sent = False

        if channel is not None:
            # Mention exactly the target guild owner. Everyone/roles are never allowed.
            owner_mention = f"<@{guild.owner_id}>"
            message_text = (
                "Бот запривачен Алатеей, нельзя, "
                f"{owner_mention}, воровать ботов."
            )
            allowed_mentions = discord.AllowedMentions(
                users=[discord.Object(id=guild.owner_id)],
                roles=False,
                everyone=False,
                replied_user=False,
            )

            gif_path = Path(EMPEROR_GIF_PATH)
            if can_attach and gif_path.is_file():
                try:
                    await channel.send(
                        content=message_text,
                        file=discord.File(gif_path, filename="vapseto.gif"),
                        allowed_mentions=allowed_mentions,
                    )
                    announcement_sent = True
                    gif_sent = True
                except (discord.Forbidden, discord.HTTPException, OSError):
                    log.exception(
                        "Failed to send departure GIF to guild %s (%s)", guild.id, guild.name
                    )

            if not announcement_sent:
                try:
                    await channel.send(
                        content=message_text,
                        allowed_mentions=allowed_mentions,
                    )
                    announcement_sent = True
                except (discord.Forbidden, discord.HTTPException):
                    log.exception(
                        "Failed to send departure message to guild %s (%s)", guild.id, guild.name
                    )
        else:
            log.warning(
                "No sendable text channel found for departure from guild %s (%s)",
                guild.id,
                guild.name,
            )

        try:
            await guild.leave()
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Failed to leave guild %s (%s)", guild.id, guild.name)
            await interaction.followup.send(
                f"❌ Не удалось покинуть **{guild.name}**. Проверь соединение и состояние бота.",
                ephemeral=True,
            )
            return

        log.warning(
            "Owner-triggered departure completed: guild=%s (%s), message_sent=%s, gif_sent=%s",
            guild.id,
            guild.name,
            announcement_sent,
            gif_sent,
        )

        if announcement_sent:
            details = "Прощальное сообщение отправлено владельцу сервера."
            if gif_sent:
                details += " GIF прикреплена."
            else:
                details += " GIF отправить не удалось или не было права прикреплять файлы."
        else:
            details = "Не удалось отправить сообщение: нет доступного канала или разрешений."

        await interaction.followup.send(
            f"✅ AlaFun покинул сервер **{guild.name}**. {details}",
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(GuildDeparture(bot))
