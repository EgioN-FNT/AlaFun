"""Панель самовыдачи ролей на Discord Components V2."""
from __future__ import annotations

import copy
import logging
import re
from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from config import DATA_DIR, DATA_LOCK
from utils import load_json_file, save_json_file

log = logging.getLogger(__name__)
ROLE_PANELS_FILE = DATA_DIR / "role_panels.json"
ROLE_ICON_DIR = Path(__file__).resolve().parent.parent / "assets" / "role_icons"
HEX_COLOR_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")
# Section + TextDisplay + accessory button, separators and header fit 9 entries.
MAX_PANEL_ROLES = 9


def _load_panels() -> dict[str, Any]:
    data = load_json_file(ROLE_PANELS_FILE, {})
    return data if isinstance(data, dict) else {}


def _get_color(config: dict[str, Any]) -> discord.Colour:
    raw_color = str(config.get("color", "2B8C78")).lstrip("#")
    try:
        return discord.Colour(int(raw_color, 16))
    except (TypeError, ValueError):
        return discord.Colour.from_rgb(43, 140, 120)


def _role_text(item: dict[str, Any], guild: discord.Guild | None) -> str:
    """Собрать текст одной строки: значок, описание и роль-допуск."""
    icon = str(item.get("emoji") or "🔹")
    label = discord.utils.escape_markdown(str(item.get("label") or "Значок"))
    parts = [f"{icon} **{label}**"]

    description = str(item.get("description") or "").strip()
    if description:
        parts.append(description)

    required_role_id = item.get("required_role_id")
    if required_role_id:
        try:
            required_id = int(required_role_id)
        except (TypeError, ValueError):
            required_id = 0

        required_role = guild.get_role(required_id) if guild and required_id else None
        if required_role is not None:
            required_text = required_role.mention
        else:
            required_text = discord.utils.escape_markdown(
                str(item.get("required_role_name") or f"роль {required_role_id}")
            )
        parts.append(f"🔒 Требуется: {required_text}")

    return "\n".join(parts)


class RolePanelView(discord.ui.LayoutView):
    """Постоянная Components V2 панель; кнопка каждой роли находится справа."""

    def __init__(
        self,
        bot: commands.Bot,
        guild_id: int,
        config: dict[str, Any],
        guild: discord.Guild | None,
    ):
        super().__init__(timeout=None)
        self.bot = bot
        self.guild_id = int(guild_id)

        container = discord.ui.Container(accent_colour=_get_color(config))

        title = str(config.get("title") or "✨ Выбери свой значок").strip()
        description = str(
            config.get("description")
            or "Нажми на кнопку нужного значка, чтобы получить его возле ника."
        ).strip()
        container.add_item(discord.ui.TextDisplay(f"## {title}\n{description}"))
        container.add_item(
            discord.ui.Separator(
                visible=True,
                spacing=discord.SeparatorSpacing.large,
            )
        )

        roles = list(config.get("roles") or [])[:MAX_PANEL_ROLES]
        for index, item in enumerate(roles):
            try:
                role_id = int(item["role_id"])
            except (KeyError, TypeError, ValueError):
                continue

            button = discord.ui.Button(
                label="Получить",
                style=discord.ButtonStyle.success,
                custom_id=f"rolepanel:{self.guild_id}:{role_id}",
            )
            button.callback = self._make_callback(item)

            section = discord.ui.Section(
                discord.ui.TextDisplay(_role_text(item, guild)),
                accessory=button,
            )
            container.add_item(section)

            if index < len(roles) - 1:
                container.add_item(
                    discord.ui.Separator(
                        visible=True,
                        spacing=discord.SeparatorSpacing.large,
                    )
                )

        container.add_item(
            discord.ui.Separator(
                visible=True,
                spacing=discord.SeparatorSpacing.small,
            )
        )
        container.add_item(
            discord.ui.TextDisplay("Роли можно менять в любое время · AlaFun")
        )
        self.add_item(container)

    def _make_callback(self, item: dict[str, Any]):
        role_id = int(item["role_id"])

        async def callback(interaction: discord.Interaction) -> None:
            guild = interaction.guild
            if guild is None or guild.id != self.guild_id:
                await interaction.response.send_message(
                    "Эта панель не относится к текущему серверу.", ephemeral=True
                )
                return
            if not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message(
                    "Не удалось определить участника сервера.", ephemeral=True
                )
                return

            role = guild.get_role(role_id)
            if role is None:
                await interaction.response.send_message(
                    "Эта роль больше не существует. Сообщите администрации.",
                    ephemeral=True,
                )
                return

            bot_member = guild.me
            if bot_member is None or not bot_member.guild_permissions.manage_roles:
                await interaction.response.send_message(
                    "У бота нет права **Управлять ролями**.", ephemeral=True
                )
                return
            if role.managed or role >= bot_member.top_role:
                await interaction.response.send_message(
                    "Бот не может управлять этой ролью: проверьте её положение и тип.",
                    ephemeral=True,
                )
                return

            # Снять значок можно даже после потери роли-допуска.
            has_badge_role = role in interaction.user.roles
            if not has_badge_role:
                required_role_id = item.get("required_role_id")
                if required_role_id:
                    try:
                        required_role_id = int(required_role_id)
                    except (TypeError, ValueError):
                        required_role_id = 0

                    required_role = (
                        guild.get_role(required_role_id) if required_role_id else None
                    )
                    if required_role is None:
                        await interaction.response.send_message(
                            "Роль-допуск больше не существует. Обратись к администрации.",
                            ephemeral=True,
                        )
                        return
                    if required_role not in interaction.user.roles:
                        await interaction.response.send_message(
                            f"🔒 Этот значок пока недоступен. Сначала необходимо "
                            f"получить роль {required_role.mention}.",
                            ephemeral=True,
                        )
                        return

            try:
                if has_badge_role:
                    await interaction.user.remove_roles(
                        role, reason="Самостоятельное снятие значка через Components V2 панель"
                    )
                    message = f"Роль {role.mention} снята."
                    action = "removed"
                else:
                    await interaction.user.add_roles(
                        role, reason="Самостоятельное получение значка через Components V2 панель"
                    )
                    message = f"Роль {role.mention} выдана!"
                    action = "added"
            except discord.Forbidden:
                await interaction.response.send_message(
                    "Discord запретил изменить эту роль. Проверьте права и иерархию ролей бота.",
                    ephemeral=True,
                )
                return
            except discord.HTTPException:
                log.exception(
                    "[ROLE_PANEL] Ошибка изменения роли: guild=%s user=%s role=%s",
                    guild.id, interaction.user.id, role_id,
                )
                await interaction.response.send_message(
                    "Не получилось изменить роль. Попробуйте чуть позже.",
                    ephemeral=True,
                )
                return

            log.info(
                "[ROLE_PANEL] Role %s: guild=%s user=%s role=%s",
                action, guild.id, interaction.user.id, role_id,
            )
            await interaction.response.send_message(message, ephemeral=True)

        return callback


class RolePanels(commands.Cog):
    rolepanel = app_commands.Group(
        name="rolepanel",
        description="Настройка панели значков Components V2",
    )

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @staticmethod
    def _guild_config(panels: dict[str, Any], guild_id: int) -> dict[str, Any]:
        config = panels.setdefault(str(guild_id), {})
        config.setdefault("title", "✨ Выбери свой значок")
        config.setdefault(
            "description",
            "Нажми на кнопку нужного значка, чтобы получить его возле ника.",
        )
        config.setdefault("color", "2B8C78")
        config.setdefault("roles", [])
        config.setdefault("channel_id", None)
        config.setdefault("message_id", None)
        return config

    async def cog_load(self) -> None:
        """Восстановить постоянные обработчики кнопок после перезапуска."""
        async with DATA_LOCK:
            panels = copy.deepcopy(_load_panels())

        restored = 0
        for guild_key, config in panels.items():
            message_id = config.get("message_id")
            if not message_id:
                continue
            try:
                # Во время setup_hook кэш серверов ещё может быть пустым.
                # Для регистрации persistent-кнопок достаточно сохранённых настроек.
                guild = self.bot.get_guild(int(guild_key))
                view = RolePanelView(self.bot, int(guild_key), config, guild)
                self.bot.add_view(view, message_id=int(message_id))
                restored += 1
            except (TypeError, ValueError, discord.HTTPException):
                log.warning(
                    "[ROLE_PANEL] Не удалось восстановить панель guild=%s",
                    guild_key,
                    exc_info=True,
                )
        if restored:
            log.info("[ROLE_PANEL] Восстановлено Components V2 панелей: %s", restored)

    @rolepanel.command(name="add", description="Добавить или обновить значок")
    @app_commands.describe(
        role="Роль-значок, которую выдаёт кнопка",
        label="Название значка",
        emoji="Маленькая иконка перед названием (Unicode или эмодзи сервера)",
        description="Описание способа получения",
        required_role="Роль, которая нужна для получения значка",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def add_role(
        self,
        interaction: discord.Interaction,
        role: discord.Role,
        label: str,
        emoji: str = "🔹",
        description: str = "",
        required_role: discord.Role | None = None,
    ) -> None:
        guild = interaction.guild
        if guild is None:
            return
        if role.is_default() or role.managed or role.permissions.administrator:
            await interaction.response.send_message(
                "Эту роль нельзя добавлять в панель (@everyone, интеграционная роль или роль с правом администратора).",
                ephemeral=True,
            )
            return
        if required_role is not None and required_role.id == role.id:
            await interaction.response.send_message(
                "Роль-допуск не может совпадать с ролью-значком.",
                ephemeral=True,
            )
            return
        bot_member = guild.me
        if bot_member is None or role >= bot_member.top_role:
            await interaction.response.send_message(
                "Подними роль бота выше этой роли в настройках сервера.",
                ephemeral=True,
            )
            return
        if not label.strip() or len(label) > 80 or len(description) > 500:
            await interaction.response.send_message(
                "Название должно содержать 1–80 символов, описание — не более 500.",
                ephemeral=True,
            )
            return
        try:
            discord.PartialEmoji.from_str(emoji)
        except (TypeError, ValueError):
            await interaction.response.send_message(
                "Не удалось распознать иконку. Укажи Unicode или эмодзи этого сервера.",
                ephemeral=True,
            )
            return

        async with DATA_LOCK:
            panels = _load_panels()
            config = self._guild_config(panels, guild.id)
            roles = config["roles"]
            existing = next(
                (entry for entry in roles if int(entry.get("role_id", 0)) == role.id),
                None,
            )
            if existing is None and len(roles) >= MAX_PANEL_ROLES:
                await interaction.response.send_message(
                    f"В Components V2 панели можно разместить до {MAX_PANEL_ROLES} значков "
                    "с отдельными кнопками справа.",
                    ephemeral=True,
                )
                return

            entry = {
                "role_id": role.id,
                "label": label.strip(),
                "emoji": emoji,
                "description": description.strip(),
                "required_role_id": required_role.id if required_role else None,
                "required_role_name": required_role.name if required_role else None,
            }
            if existing is None:
                roles.append(entry)
                action = "добавлен"
            else:
                # Сохраняем путь к иконке, если он уже был назначен в JSON.
                icon_file = existing.get("icon_file")
                existing.update(entry)
                if icon_file:
                    existing["icon_file"] = icon_file
                action = "обновлён"
            saved = save_json_file(ROLE_PANELS_FILE, panels)

        if not saved:
            await interaction.response.send_message(
                "Не удалось сохранить role_panels.json.", ephemeral=True
            )
            return
        requirement_text = (
            f" Для получения требуется роль {required_role.mention}."
            if required_role else " Ограничение по роли не установлено."
        )
        await interaction.response.send_message(
            f"Значок для роли {role.mention} {action}.{requirement_text} "
            "Опубликуй изменения командой `/rolepanel publish`.",
            ephemeral=True,
        )

    @rolepanel.command(name="remove", description="Убрать значок из панели")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def remove_role(
        self, interaction: discord.Interaction, role: discord.Role
    ) -> None:
        guild = interaction.guild
        if guild is None:
            return
        async with DATA_LOCK:
            panels = _load_panels()
            config = panels.get(str(guild.id))
            if not config:
                await interaction.response.send_message(
                    "Панель ещё не настроена.", ephemeral=True
                )
                return
            before = len(config.get("roles", []))
            config["roles"] = [
                item for item in config.get("roles", [])
                if int(item.get("role_id", 0)) != role.id
            ]
            if len(config["roles"]) == before:
                await interaction.response.send_message(
                    "Этого значка нет в панели.", ephemeral=True
                )
                return
            saved = save_json_file(ROLE_PANELS_FILE, panels)
        if not saved:
            await interaction.response.send_message(
                "Не удалось сохранить настройки.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            f"{role.mention} удалена из панели. Выполни `/rolepanel publish`.",
            ephemeral=True,
        )

    @rolepanel.command(name="design", description="Изменить оформление панели")
    @app_commands.describe(
        title="Заголовок панели",
        description="Текст под заголовком",
        color="Цвет акцентной полосы HEX, например 2B8C78",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def design(
        self,
        interaction: discord.Interaction,
        title: str,
        description: str,
        color: str = "2B8C78",
    ) -> None:
        guild = interaction.guild
        if guild is None:
            return
        if (
            not title.strip()
            or len(title) > 256
            or len(description) > 1500
            or not HEX_COLOR_RE.fullmatch(color)
        ):
            await interaction.response.send_message(
                "Проверь поля: заголовок до 256 символов, описание до 1500, "
                "цвет в формате HEX (например `2B8C78`).",
                ephemeral=True,
            )
            return
        async with DATA_LOCK:
            panels = _load_panels()
            config = self._guild_config(panels, guild.id)
            config.update(
                {
                    "title": title.strip(),
                    "description": description.strip(),
                    "color": color.lstrip("#"),
                }
            )
            saved = save_json_file(ROLE_PANELS_FILE, panels)
        if not saved:
            await interaction.response.send_message(
                "Не удалось сохранить настройки.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            "Оформление сохранено. Выполни `/rolepanel publish`.",
            ephemeral=True,
        )

    @rolepanel.command(name="seticon", description="Изменить маленькую иконку значка")
    @app_commands.describe(
        role="Роль-значок",
        emoji="Unicode или эмодзи сервера, например <:alay_artist:123456789>",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def set_icon(
        self,
        interaction: discord.Interaction,
        role: discord.Role,
        emoji: str,
    ) -> None:
        guild = interaction.guild
        if guild is None:
            return
        try:
            parsed = discord.PartialEmoji.from_str(emoji)
        except (TypeError, ValueError):
            await interaction.response.send_message(
                "Не удалось распознать эмодзи.", ephemeral=True
            )
            return
        if parsed.id is not None and guild.get_emoji(parsed.id) is None:
            await interaction.response.send_message(
                "Этот серверный эмодзи не найден на текущем сервере.",
                ephemeral=True,
            )
            return

        async with DATA_LOCK:
            panels = _load_panels()
            config = panels.get(str(guild.id))
            item = next(
                (
                    entry for entry in (config or {}).get("roles", [])
                    if int(entry.get("role_id", 0)) == role.id
                ),
                None,
            )
            if item is None:
                await interaction.response.send_message(
                    "Сначала добавь эту роль в панель.", ephemeral=True
                )
                return
            item["emoji"] = emoji
            saved = save_json_file(ROLE_PANELS_FILE, panels)

        if not saved:
            await interaction.response.send_message(
                "Не удалось сохранить иконку.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            f"Иконка для {role.mention} сохранена. Обнови панель через `/rolepanel publish`.",
            ephemeral=True,
        )

    @rolepanel.command(name="upload_icons", description="Загрузить пять подготовленных иконок как эмодзи сервера")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def upload_icons(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if guild is None:
            return
        bot_member = guild.me
        if (
            bot_member is None
            or not bot_member.guild_permissions.manage_emojis_and_stickers
        ):
            await interaction.response.send_message(
                "Для автоматической загрузки иконок боту нужно право **Управлять эмодзи и стикерами**. "
                "Либо загрузи PNG из `assets/role_icons` вручную как эмодзи сервера.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        async with DATA_LOCK:
            panels = _load_panels()
            config = copy.deepcopy(panels.get(str(guild.id), {}))

        roles = config.get("roles", [])
        if not roles:
            await interaction.followup.send(
                "Панель пока пустая.", ephemeral=True
            )
            return

        results: list[str] = []
        changed = False
        for item in roles:
            filename = item.get("icon_file")
            if not filename:
                continue
            path = ROLE_ICON_DIR / Path(str(filename)).name
            if not path.is_file():
                results.append(f"⚠️ Не найден файл `{path.name}`.")
                continue

            emoji_name = f"alay_{path.stem}"
            existing_emoji = discord.utils.get(guild.emojis, name=emoji_name)
            try:
                if existing_emoji is None:
                    existing_emoji = await guild.create_custom_emoji(
                        name=emoji_name,
                        image=path.read_bytes(),
                        reason="Иконки для панели значков AlaFun",
                    )
                item["emoji"] = str(existing_emoji)
                changed = True
                results.append(f"✅ **{item.get('label', emoji_name)}** — {existing_emoji}")
            except discord.Forbidden:
                results.append(
                    f"⛔ Не удалось загрузить `{path.name}`: Discord запретил создание эмодзи."
                )
            except discord.HTTPException as exc:
                results.append(
                    f"⚠️ Не удалось загрузить `{path.name}`: {exc}"
                )

        if changed:
            async with DATA_LOCK:
                current = _load_panels()
                current_config = current.get(str(guild.id), {})
                current_roles = current_config.get("roles", [])
                for updated in roles:
                    for current_item in current_roles:
                        if current_item.get("role_id") == updated.get("role_id"):
                            current_item["emoji"] = updated.get("emoji")
                            break
                saved = save_json_file(ROLE_PANELS_FILE, current)
            if not saved:
                results.append("⚠️ Эмодзи созданы, но JSON не удалось сохранить. Запусти команду повторно.")
        await interaction.followup.send(
            "\n".join(results)[:1900] or "В JSON не указаны файлы иконок.",
            ephemeral=True,
        )

    @rolepanel.command(name="publish", description="Создать или обновить сообщение Components V2")
    @app_commands.describe(channel="Канал, в котором будет находиться панель")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def publish(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
    ) -> None:
        guild = interaction.guild
        if guild is None:
            return
        await interaction.response.defer(ephemeral=True)

        async with DATA_LOCK:
            panels = _load_panels()
            config = copy.deepcopy(self._guild_config(panels, guild.id))

        roles = config.get("roles", [])
        if not roles:
            await interaction.followup.send(
                "Сначала добавь хотя бы один значок командой `/rolepanel add`.",
                ephemeral=True,
            )
            return
        if len(roles) > MAX_PANEL_ROLES:
            await interaction.followup.send(
                f"В Components V2 панели с отдельными кнопками справа помещается до "
                f"{MAX_PANEL_ROLES} значков. Сейчас настроено: {len(roles)}. "
                "Удали лишние или объедини их.",
                ephemeral=True,
            )
            return

        view = RolePanelView(self.bot, guild.id, config, guild)
        message = None
        old_channel_id = config.get("channel_id")
        old_message_id = config.get("message_id")

        if old_channel_id and old_message_id:
            old_channel = guild.get_channel(int(old_channel_id))
            if isinstance(old_channel, discord.TextChannel):
                try:
                    message = await old_channel.fetch_message(int(old_message_id))
                except discord.NotFound:
                    message = None
                except discord.Forbidden:
                    await interaction.followup.send(
                        "У бота нет доступа к старому сообщению. Проверь просмотр истории сообщений.",
                        ephemeral=True,
                    )
                    return

        try:
            if message is not None:
                if channel.id != message.channel.id:
                    await message.delete()
                    message = await channel.send(
                        view=view,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                else:
                    # При переходе со старого Embed/View на Components V2
                    # Discord требует очистить прежний content/embed/attachments.
                    message = await message.edit(
                        content=None,
                        embed=None,
                        attachments=[],
                        view=view,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
            else:
                message = await channel.send(
                    view=view,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
        except discord.Forbidden:
            await interaction.followup.send(
                "Не хватает прав в выбранном канале: нужны просмотр канала, "
                "отправка сообщений и встраивание ссылок.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            log.exception(
                "[ROLE_PANEL] Не удалось опубликовать Components V2 панель: guild=%s",
                guild.id,
            )
            await interaction.followup.send(
                "Discord не принял сообщение панели. Проверь версию discord.py и попробуй снова.",
                ephemeral=True,
            )
            return

        async with DATA_LOCK:
            latest = _load_panels()
            latest_config = self._guild_config(latest, guild.id)
            latest_config["channel_id"] = channel.id
            latest_config["message_id"] = message.id
            saved = save_json_file(ROLE_PANELS_FILE, latest)

        # Регистрируем persistent view для этого конкретного сообщения.
        self.bot.add_view(view, message_id=message.id)

        if not saved:
            await interaction.followup.send(
                "Сообщение опубликовано, но не удалось сохранить его ID в JSON. "
                "Повтори `/rolepanel publish` после проверки файла.",
                ephemeral=True,
            )
            return

        log.info(
            "[ROLE_PANEL] Components V2 панель опубликована: guild=%s channel=%s message=%s roles=%s",
            guild.id, channel.id, message.id, len(roles),
        )
        await interaction.followup.send(
            f"Панель Components V2 создана или обновлена в {channel.mention}.",
            ephemeral=True,
        )

    @rolepanel.command(name="list", description="Показать значки в панели")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def list_roles(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if guild is None:
            return
        async with DATA_LOCK:
            config = copy.deepcopy(_load_panels().get(str(guild.id), {}))
        roles = config.get("roles", [])
        if not roles:
            await interaction.response.send_message(
                "Панель пока пустая. Добавь значок через `/rolepanel add`.",
                ephemeral=True,
            )
            return

        lines = []
        for item in roles:
            role = guild.get_role(int(item.get("role_id", 0)))
            role_text = role.mention if role else f"Удалённая роль (`{item.get('role_id')}`)"
            required_role_id = item.get("required_role_id")
            required_role = (
                guild.get_role(int(required_role_id)) if required_role_id else None
            )
            requirement_text = (
                f" · 🔒 требуется {required_role.mention}" if required_role else
                (f" · ⚠️ роль-допуск `{required_role_id}` не найдена" if required_role_id else " · без ограничений")
            )
            lines.append(
                f"{item.get('emoji', '🔹')} **{item.get('label', 'Значок')}** — "
                f"{role_text}{requirement_text}"
            )
        await interaction.response.send_message(
            "\n".join(lines)[:1900], ephemeral=True
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(RolePanels(bot))
