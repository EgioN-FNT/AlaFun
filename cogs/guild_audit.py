"""Owner-only diagnostic report about every Discord guild the bot belongs to."""
from __future__ import annotations

import io
import json
import logging
from datetime import timezone
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

log = logging.getLogger(__name__)


async def _is_bot_owner(interaction: discord.Interaction) -> bool:
    """Only the configured Discord application owner may inspect all guilds."""
    client = interaction.client
    return isinstance(client, commands.Bot) and await client.is_owner(interaction.user)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if getattr(value, "tzinfo", None) is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


class GuildAudit(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_app_command_error(
        self,
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        if isinstance(error, app_commands.CheckFailure):
            message = "⛔ Эта диагностическая команда доступна только владельцу бота."
        else:
            log.error("[GUILD_AUDIT] Ошибка команды: %s", error, exc_info=(type(error), error, error.__traceback__))
            message = "❌ Не удалось собрать отчёт. Подробности записаны в журнал."

        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            log.exception("[GUILD_AUDIT] Не удалось отправить сообщение об ошибке")

    async def _inspect_guild(self, guild: discord.Guild) -> dict[str, Any]:
        bot_user = self.bot.user
        bot_member = guild.me
        if bot_user is not None:
            bot_member = guild.get_member(bot_user.id) or bot_member

        owner_data: dict[str, Any] = {
            "id": guild.owner_id,
            "username": None,
            "display": None,
        }
        if guild.owner_id:
            try:
                owner = await self.bot.fetch_user(guild.owner_id)
                owner_data.update(
                    username=str(owner),
                    display=getattr(owner, "global_name", None) or owner.name,
                )
            except discord.HTTPException as exc:
                owner_data["lookup_error"] = f"{type(exc).__name__}: {exc}"

        visible_channels: list[dict[str, Any]] = []
        hidden_channels = 0
        for channel in guild.channels:
            if bot_member is not None:
                try:
                    can_view = channel.permissions_for(bot_member).view_channel
                except (AttributeError, TypeError):
                    can_view = False
            else:
                can_view = False

            if can_view:
                visible_channels.append(
                    {
                        "id": channel.id,
                        "name": channel.name,
                        "type": str(channel.type),
                        "category": getattr(getattr(channel, "category", None), "name", None),
                    }
                )
            else:
                hidden_channels += 1

        permission_names = (
            "administrator",
            "manage_guild",
            "manage_channels",
            "manage_roles",
            "view_audit_log",
            "view_channel",
            "send_messages",
            "read_message_history",
            "manage_messages",
            "manage_webhooks",
            "kick_members",
            "ban_members",
        )
        bot_permissions: dict[str, bool] = {}
        if bot_member is not None:
            permissions = bot_member.guild_permissions
            bot_permissions = {name: bool(getattr(permissions, name, False)) for name in permission_names}

        bot_add_audit: list[dict[str, Any]] = []
        audit_log_status = "недоступен: у бота нет View Audit Log"
        if bot_member is not None and bot_member.guild_permissions.view_audit_log:
            audit_log_status = "доступен"
            if bot_user is not None:
                try:
                    async for entry in guild.audit_logs(
                        limit=100,
                        action=discord.AuditLogAction.bot_add,
                    ):
                        target_id = getattr(entry.target, "id", None)
                        if target_id != bot_user.id:
                            continue
                        actor = entry.user
                        bot_add_audit.append(
                            {
                                "added_at": _iso(entry.created_at),
                                "actor_id": getattr(actor, "id", None),
                                "actor": str(actor) if actor else None,
                                "reason": entry.reason,
                            }
                        )
                except discord.Forbidden:
                    audit_log_status = "Discord отказал в доступе к журналу аудита"
                except discord.HTTPException as exc:
                    audit_log_status = f"ошибка Discord API: {type(exc).__name__}"

        return {
            "name": guild.name,
            "id": guild.id,
            "created_at": _iso(guild.created_at),
            "member_count": guild.member_count,
            "owner": owner_data,
            "bot_joined_at": _iso(bot_member.joined_at if bot_member else None),
            "bot_top_role": bot_member.top_role.name if bot_member else None,
            "bot_permissions": bot_permissions,
            "verification_level": str(guild.verification_level),
            "premium_tier": guild.premium_tier,
            "premium_subscription_count": guild.premium_subscription_count,
            "features": list(guild.features),
            "role_count": len(guild.roles),
            "channel_count_visible_to_bot": len(visible_channels),
            "channel_count_not_visible_to_bot": hidden_channels,
            "visible_channels": visible_channels,
            "bot_add_audit_status": audit_log_status,
            "bot_add_audit_entries": bot_add_audit,
        }

    @app_commands.command(
        name="guild_audit",
        description="Приватный отчёт о серверах, на которых находится AlaFun (владелец бота)",
    )
    @app_commands.describe(guild_id="ID конкретного сервера; пустое значение — все серверы")
    @app_commands.check(_is_bot_owner)
    async def guild_audit(
        self,
        interaction: discord.Interaction,
        guild_id: str | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)

        guilds = list(self.bot.guilds)
        if guild_id:
            try:
                requested_id = int(guild_id.strip())
            except ValueError:
                await interaction.followup.send("❌ Guild ID должен быть числом.", ephemeral=True)
                return
            guilds = [guild for guild in guilds if guild.id == requested_id]
            if not guilds:
                await interaction.followup.send(
                    "❌ Сервер с таким ID не найден среди серверов, где состоит бот.",
                    ephemeral=True,
                )
                return

        report: list[dict[str, Any]] = []
        for guild in sorted(guilds, key=lambda item: (item.name.casefold(), item.id)):
            try:
                report.append(await self._inspect_guild(guild))
            except Exception:
                log.exception("[GUILD_AUDIT] Не удалось проверить сервер id=%s", guild.id)
                report.append(
                    {
                        "name": guild.name,
                        "id": guild.id,
                        "inspection_error": "Не удалось собрать полные сведения; см. logs/alafun.log",
                    }
                )

        payload = {
            "bot_user": str(self.bot.user) if self.bot.user else None,
            "bot_user_id": self.bot.user.id if self.bot.user else None,
            "guild_count": len(report),
            "guilds": report,
        }
        json_bytes = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        file = discord.File(io.BytesIO(json_bytes), filename="alafun_guild_audit.json")

        embed = discord.Embed(
            title="🔎 ALAFUN · Аудит серверов",
            description=(
                f"Найдено серверов: **{len(report)}**. Подробный JSON-отчёт приложен.\n"
                "Команда доступна только владельцу бота; сообщения участников не читаются."
            ),
            color=discord.Color.from_rgb(184, 154, 88),
        )

        for item in report[:20]:
            owner = item.get("owner", {})
            owner_label = owner.get("display") or "не удалось определить"
            owner_id = owner.get("id") or "неизвестно"
            added = item.get("bot_joined_at") or "неизвестно"
            created = item.get("created_at") or "неизвестно"
            audit_entries = item.get("bot_add_audit_entries", [])
            adder = "не найден / нет доступа к аудиту"
            if audit_entries:
                first = audit_entries[0]
                adder = f"{first.get('actor')} (ID: {first.get('actor_id')})"
            value = (
                f"**Guild ID:** `{item['id']}`\n"
                f"**Участников:** {item.get('member_count', 'неизвестно')}\n"
                f"**Владелец:** {owner_label} (`{owner_id}`)\n"
                f"**Создан:** {created}\n"
                f"**Бот добавлен:** {added}\n"
                f"**Кто добавил бота:** {adder}\n"
                f"**Каналов видно боту:** {item.get('channel_count_visible_to_bot', 0)}"
            )
            embed.add_field(name=item["name"][:256], value=value[:1024], inline=False)

        if len(report) > 20:
            embed.set_footer(text="В сообщении показаны первые 20 серверов; полный список находится в JSON.")

        log.info("[GUILD_AUDIT] Владелец запросил аудит: guilds=%s", len(report))
        await interaction.followup.send(embed=embed, file=file, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(GuildAudit(bot))
