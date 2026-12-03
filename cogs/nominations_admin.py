"""Администрирование ALAY: настройка, публикация, результаты и награждение."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from config import (
    ALAY_EVENT_NAME,
    NOMINATION_BG_PATH,
    NOMINATION_DEFAULT_COLOR,
    NOMINATION_MAX_PARTICIPANTS,
    DATA_LOCK,
    VOTES_FILE,
)
from utils import load_votes, save_json_file
from cogs.nominations import NominationView
from nomination_card import build_nomination_candidates_card, build_winner_card

log = logging.getLogger(__name__)

NOMINATION_ID_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
HEX_COLOR_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")
MAX_NOMINATIONS = 25
MAX_CONFIG_BYTES = 1_000_000
ALAY_CRIMSON = 0xA92535
ALAY_GOLD = 0xB89A58
CANDIDATE_CARD_NOMINATIONS = frozenset({"alay_king", "alay_queen", "alay_creator", "alay_active", "alay_staff", "alay_voice", "alay_rookie", "alay_meme"})


def _is_guild_interaction(interaction: discord.Interaction) -> bool:
    return interaction.guild is not None


def _default_guild_state() -> dict[str, Any]:
    return {
        "event_name": ALAY_EVENT_NAME,
        "background": NOMINATION_BG_PATH,
        "channel_id": None,
        "nominations": {},
    }


def _nomination_background_path(guild_data: dict[str, Any], nom_data: dict[str, Any]) -> str:
    """Use a nomination-specific art background when configured."""
    return str(
        nom_data.get("background")
        or guild_data.get("background")
        or NOMINATION_BG_PATH
    )


def _make_nomination_embed(
    event_name: str,
    nom: dict[str, Any],
    position: int | None = None,
    total: int | None = None,
) -> discord.Embed:
    title = str(nom.get("title") or "Номинация")[:256]
    emoji = str(nom.get("emoji") or "🍁")
    prefix = f"{position:02d} / {total:02d} · " if position and total else ""
    color_value = str(nom.get("color") or NOMINATION_DEFAULT_COLOR)
    try:
        color = discord.Color(int(color_value.lstrip("#"), 16))
    except (TypeError, ValueError):
        color = discord.Color(ALAY_CRIMSON)

    embed = discord.Embed(
        title=f"{emoji} {title}"[:256],
        description=str(nom.get("description") or "Выберите участника, достойного этой награды.")[:4096],
        color=color,
    )
    embed.set_author(name=f"🍁 АЛАТЕЯ · {event_name}"[:256])

    status = nom.get("status", "open")
    if status == "closed":
        footer = "🔒 Голосование закрыто · Голоса скрыты от участников"
    else:
        footer = "🗳️ Голосование открыто · Можно изменить свой голос · Результаты скрыты"
    if prefix:
        footer = f"{prefix}{footer}"
    embed.set_footer(text=f"{footer} · ALATHEA")
    return embed


def _validate_setup_data(data: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Проверить JSON до изменения текущего состояния мероприятия."""
    if not isinstance(data, dict):
        return None, "Корневой элемент JSON должен быть объектом."

    nominations_raw = data.get("nominations")
    if not isinstance(nominations_raw, list) or not nominations_raw:
        return None, "Поле `nominations` должно быть непустым массивом."
    if len(nominations_raw) > MAX_NOMINATIONS:
        return None, f"В одном мероприятии допускается не более {MAX_NOMINATIONS} номинаций."

    event_name = data.get("event_name", ALAY_EVENT_NAME)
    if not isinstance(event_name, str) or not event_name.strip() or len(event_name) > 100:
        return None, "`event_name` должен быть непустой строкой до 100 символов."

    background = data.get("background", NOMINATION_BG_PATH)
    if not isinstance(background, str) or not background.strip():
        return None, "`background` должен содержать путь к файлу фона."
    # Не позволяем конфигурации указывать на абсолютные пути и выходить
    # через '..' за пределы проекта.
    normalized_parts = background.replace("\\", "/").split("/")
    if background.startswith(("/", "\\")) or ".." in normalized_parts:
        return None, "`background` должен быть относительным путём внутри проекта."

    normalized: dict[str, Any] = {
        "event_name": event_name.strip(),
        "background": background.strip(),
        "channel_id": None,
        "nominations": {},
    }
    seen_nomination_ids: set[str] = set()

    for index, raw_nom in enumerate(nominations_raw, start=1):
        if not isinstance(raw_nom, dict):
            return None, f"Номинация №{index} должна быть объектом."

        nom_id = raw_nom.get("id")
        if not isinstance(nom_id, str) or not NOMINATION_ID_RE.fullmatch(nom_id):
            return None, (
                f"ID номинации №{index} должен состоять из латинских букв, цифр, "
                "дефиса или подчёркивания (1–32 символа)."
            )
        if nom_id in seen_nomination_ids:
            return None, f"ID `{nom_id}` повторяется в JSON."
        seen_nomination_ids.add(nom_id)

        title = raw_nom.get("title", nom_id)
        description = raw_nom.get("description", "")
        emoji = raw_nom.get("emoji", "🍁")
        color = raw_nom.get("color", f"#{ALAY_CRIMSON:06X}")
        allow_custom = raw_nom.get("allow_custom", True)
        participants_raw = raw_nom.get("participants", [])
        nomination_background = raw_nom.get("background")

        if nomination_background is not None:
            if not isinstance(nomination_background, str) or not nomination_background.strip():
                return None, f"`background` номинации `{nom_id}` должен быть непустым относительным путём."
            nomination_background_parts = nomination_background.replace("\\", "/").split("/")
            if nomination_background.startswith(("/", "\\")) or ".." in nomination_background_parts:
                return None, f"`background` номинации `{nom_id}` должен быть относительным путём внутри проекта."

        if not isinstance(title, str) or not title.strip() or len(title) > 100:
            return None, f"`title` номинации `{nom_id}` должен быть строкой до 100 символов."
        if not isinstance(description, str) or len(description) > 3500:
            return None, f"`description` номинации `{nom_id}` должен быть строкой до 3500 символов."
        if not isinstance(emoji, str) or len(emoji) > 100:
            return None, f"`emoji` номинации `{nom_id}` должен быть строкой до 100 символов."
        if not isinstance(color, str) or not HEX_COLOR_RE.fullmatch(color):
            return None, f"Цвет номинации `{nom_id}` должен быть HEX-цветом, например `#A92535`."
        if not isinstance(allow_custom, bool):
            return None, f"`allow_custom` номинации `{nom_id}` должен быть true или false."
        if not isinstance(participants_raw, list):
            return None, f"`participants` номинации `{nom_id}` должен быть массивом."
        if len(participants_raw) > NOMINATION_MAX_PARTICIPANTS:
            return None, (
                f"В номинации `{nom_id}` больше {NOMINATION_MAX_PARTICIPANTS} "
                "обычных участников. Кастомные варианты в этот лимит не входят."
            )

        participants: list[dict[str, Any]] = []
        seen_user_ids: set[int] = set()
        for participant_index, raw_participant in enumerate(participants_raw, start=1):
            if not isinstance(raw_participant, dict):
                return None, f"Участник №{participant_index} в `{nom_id}` должен быть объектом."
            raw_user_id = raw_participant.get("user_id")
            try:
                user_id = int(raw_user_id)
            except (TypeError, ValueError):
                return None, f"У участника №{participant_index} в `{nom_id}` некорректный `user_id`."
            if user_id <= 0:
                return None, f"У участника №{participant_index} в `{nom_id}` ID должен быть положительным."
            if user_id in seen_user_ids:
                return None, f"Discord ID `{user_id}` повторяется в `{nom_id}`."
            seen_user_ids.add(user_id)

            display_name = raw_participant.get("display_name")
            if not isinstance(display_name, str) or not display_name.strip():
                return None, f"У участника `{user_id}` в `{nom_id}` отсутствует `display_name`."

            participants.append(
                {
                    "id": f"p_{user_id}",
                    "display_name": display_name.strip()[:80],
                    "user_id": user_id,
                    "custom": False,
                }
            )

        if not participants and not allow_custom:
            return None, (
                f"В `{nom_id}` нет участников и отключены собственные варианты. "
                "Добавьте хотя бы одного участника или включите `allow_custom`."
            )

        normalized_nomination = {
            "title": title.strip(),
            "emoji": emoji,
            "description": description.strip(),
            "color": f"#{color.lstrip('#').upper()}",
            "allow_custom": allow_custom,
            "status": "open",
            "panel_message_id": None,
            "panel_channel_id": None,
            "participants": participants,
            "votes": {},
            "winner_id": None,
            "announcement_pending": False,
        }
        if nomination_background is not None:
            normalized_nomination["background"] = nomination_background.strip()
        normalized["nominations"][nom_id] = normalized_nomination

    return normalized, None


def _merge_setup_state(
    existing_state: dict[str, Any] | None,
    imported_state: dict[str, Any],
) -> dict[str, Any]:
    """Merge config metadata without discarding live votes or published state."""
    if not existing_state or not existing_state.get("nominations"):
        return imported_state

    merged = dict(existing_state)
    merged["event_name"] = imported_state.get("event_name", merged.get("event_name", ALAY_EVENT_NAME))
    # Keep the existing event-wide background; nominations may override it individually.
    merged["background"] = existing_state.get("background") or imported_state.get("background", NOMINATION_BG_PATH)
    merged["channel_id"] = existing_state.get("channel_id")

    merged_nominations = dict(existing_state.get("nominations") or {})
    for nom_id, imported_nom in imported_state.get("nominations", {}).items():
        old_nom = merged_nominations.get(nom_id)
        if not isinstance(old_nom, dict):
            merged_nominations[nom_id] = imported_nom
            continue

        updated_nom = dict(old_nom)
        updated_nom.update(imported_nom)

        old_votes = old_nom.get("votes")
        if not isinstance(old_votes, dict):
            old_votes = {}
        updated_nom["votes"] = old_votes

        # Keep custom candidates and any removed configured candidate that still
        # has votes, so existing ballots never point to a missing participant.
        new_participants = list(imported_nom.get("participants") or [])
        known_ids = {str(p.get("id")) for p in new_participants if isinstance(p, dict)}
        voted_ids = {str(value) for value in old_votes.values()}
        for old_participant in old_nom.get("participants", []):
            if not isinstance(old_participant, dict):
                continue
            old_participant_id = str(old_participant.get("id", ""))
            must_keep = old_participant.get("custom", False) or old_participant_id in voted_ids
            if must_keep and old_participant_id and old_participant_id not in known_ids:
                new_participants.append(old_participant)
                known_ids.add(old_participant_id)
        updated_nom["participants"] = new_participants

        # These fields describe the live poll, not its editable configuration.
        for key, default in (
            ("status", "open"),
            ("panel_message_id", None),
            ("panel_channel_id", None),
            ("winner_id", None),
            ("announcement_pending", False),
        ):
            updated_nom[key] = old_nom.get(key, default)

        merged_nominations[nom_id] = updated_nom

    merged["nominations"] = merged_nominations
    return merged


async def _resolve_channel(bot: commands.Bot, channel_id: int | None) -> Any | None:
    if not channel_id:
        return None
    channel = bot.get_channel(int(channel_id))
    if channel is not None:
        return channel
    try:
        return await bot.fetch_channel(int(channel_id))
    except discord.NotFound:
        return None


class PagedEmbedView(discord.ui.View):
    """Небольшая пагинация для приватного списка результатов."""

    def __init__(self, embeds: list[discord.Embed]):
        super().__init__(timeout=180)
        self.embeds = embeds
        self.page = 0
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.previous_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= len(self.embeds) - 1

    @discord.ui.button(label="← Назад", style=discord.ButtonStyle.secondary, row=1)
    async def previous_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.page = max(0, self.page - 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.embeds[self.page], view=self)

    @discord.ui.button(label="Далее →", style=discord.ButtonStyle.secondary, row=1)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.page = min(len(self.embeds) - 1, self.page + 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.embeds[self.page], view=self)


class TieWinnerView(discord.ui.View):
    """Выбор победителя при ничьей; поддерживает более 25 лидеров страницами."""

    PAGE_SIZE = 25

    def __init__(
        self,
        admin_cog: "NominationsAdmin",
        guild_id: str,
        nom_id: str,
        leaders: list[dict[str, Any]],
        votes_count: int,
    ):
        super().__init__(timeout=120)
        self.admin_cog = admin_cog
        self.guild_id = guild_id
        self.nom_id = nom_id
        self.leaders = leaders
        self.votes_count = votes_count
        self.page = 0
        self._build_components()

    @property
    def pages(self) -> int:
        return max(1, (len(self.leaders) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)

    def _content(self) -> str:
        return (
            f"⚖️ Ничья: **{self.votes_count}** голосов у каждого лидера. "
            f"Выберите победителя (страница {self.page + 1}/{self.pages})."
        )

    def _build_components(self) -> None:
        self.clear_items()
        start = self.page * self.PAGE_SIZE
        current = self.leaders[start : start + self.PAGE_SIZE]
        select = discord.ui.Select(
            placeholder="Выберите победителя...",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(
                    label=str(p.get("display_name") or "Без имени")[:100],
                    value=str(p["id"]),
                )
                for p in current
            ],
        )
        select.callback = self._select_winner
        self.add_item(select)

        previous = discord.ui.Button(
            label="← Назад", style=discord.ButtonStyle.secondary,
            disabled=self.page <= 0, row=1,
        )
        previous.callback = self._previous_page
        self.add_item(previous)

        next_button = discord.ui.Button(
            label="Далее →", style=discord.ButtonStyle.secondary,
            disabled=self.page >= self.pages - 1, row=1,
        )
        next_button.callback = self._next_page
        self.add_item(next_button)

    async def _previous_page(self, interaction: discord.Interaction) -> None:
        self.page = max(0, self.page - 1)
        self._build_components()
        await interaction.response.edit_message(content=self._content(), view=self)

    async def _next_page(self, interaction: discord.Interaction) -> None:
        self.page = min(self.pages - 1, self.page + 1)
        self._build_components()
        await interaction.response.edit_message(content=self._content(), view=self)

    async def _select_winner(self, interaction: discord.Interaction) -> None:
        winner_id = str(self.children[0].values[0])
        self.stop()
        await interaction.response.defer(ephemeral=True)
        await self.admin_cog._do_announce(
            interaction, self.guild_id, self.nom_id, winner_id
        )


class NominationsAdmin(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._announcement_locks: dict[str, asyncio.Lock] = {}

    # ------------------------------------------------------------------
    # НАСТРОЙКА
    # ------------------------------------------------------------------
    @app_commands.command(name="vote_setup", description="Загрузить конфигурацию ALAY из JSON")
    @app_commands.default_permissions(administrator=True)
    async def vote_setup(self, interaction: discord.Interaction, file: discord.Attachment) -> None:
        if not _is_guild_interaction(interaction):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        if not file.filename.lower().endswith(".json"):
            await interaction.response.send_message("❌ Прикрепите файл с расширением `.json`.", ephemeral=True)
            return
        if file.size > MAX_CONFIG_BYTES:
            await interaction.response.send_message("❌ JSON-файл слишком большой (лимит 1 МБ).", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            raw_bytes = await file.read()
            data = json.loads(raw_bytes.decode("utf-8-sig"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            await interaction.followup.send(
                f"❌ Не удалось прочитать JSON: {exc}", ephemeral=True
            )
            return

        state, validation_error = _validate_setup_data(data)
        if validation_error:
            await interaction.followup.send(f"❌ Ошибка конфигурации: {validation_error}", ephemeral=True)
            return
        assert state is not None

        guild_id = str(interaction.guild.id)
        async with DATA_LOCK:
            all_votes = load_votes()
            existing_state = all_votes.get(guild_id)
            if existing_state and existing_state.get("nominations"):
                await interaction.followup.send(
                    "⚠️ Для защиты уже собранных голосов `/vote_setup` не заменяет "
                    "существующее мероприятие. Сначала выполните `/vote_reset`, "
                    "затем загрузите новую конфигурацию.",
                    ephemeral=True,
                )
                return
            all_votes[guild_id] = state
            saved = save_json_file(VOTES_FILE, all_votes)

        if not saved:
            await interaction.followup.send("❌ Не удалось сохранить конфигурацию на диск.", ephemeral=True)
            return

        log.info(
            "[ALAY] Загружена конфигурация: guild=%s admin=%s nominations=%s file=%s",
            interaction.guild.id, interaction.user.id, len(state["nominations"]), file.filename,
        )
        await interaction.followup.send(
            f"✅ Загружено номинаций: **{len(state['nominations'])}**. "
            "Следующий шаг — `/vote_publish`.",
            ephemeral=True,
        )

    @app_commands.command(
        name="vote_import_merge",
        description="Добавить или обновить номинации из JSON без сброса голосов",
    )
    @app_commands.default_permissions(administrator=True)
    async def vote_import_merge(self, interaction: discord.Interaction, file: discord.Attachment) -> None:
        """Safely merge JSON nominations into an active event, preserving ballots."""
        if not _is_guild_interaction(interaction):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        if not file.filename.lower().endswith(".json"):
            await interaction.response.send_message("❌ Прикрепите файл с расширением `.json`.", ephemeral=True)
            return
        if file.size > MAX_CONFIG_BYTES:
            await interaction.response.send_message("❌ JSON-файл слишком большой (лимит 1 МБ).", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            raw_bytes = await file.read()
            data = json.loads(raw_bytes.decode("utf-8-sig"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            await interaction.followup.send(f"❌ Не удалось прочитать JSON: {exc}", ephemeral=True)
            return

        imported_state, validation_error = _validate_setup_data(data)
        if validation_error:
            await interaction.followup.send(f"❌ Ошибка конфигурации: {validation_error}", ephemeral=True)
            return
        assert imported_state is not None

        guild_id = str(interaction.guild.id)
        async with DATA_LOCK:
            all_votes = load_votes()
            existing_state = all_votes.get(guild_id)
            merged_state = _merge_setup_state(existing_state, imported_state)
            all_votes[guild_id] = merged_state
            saved = save_json_file(VOTES_FILE, all_votes)

        if not saved:
            await interaction.followup.send("❌ Не удалось сохранить объединённую конфигурацию.", ephemeral=True)
            return

        imported_count = len(imported_state.get("nominations", {}))
        total_count = len(merged_state.get("nominations", {}))
        log.info(
            "[ALAY] Конфигурация объединена без сброса голосов: guild=%s admin=%s imported=%s total=%s file=%s",
            interaction.guild.id, interaction.user.id, imported_count, total_count, file.filename,
        )
        await interaction.followup.send(
            f"✅ Импортировано/обновлено номинаций: **{imported_count}**. "
            f"Всего в мероприятии: **{total_count}**. Голоса, существующие панели и кастомные варианты сохранены. "
            "Следующий шаг — `/vote_publish`, чтобы обновить активные панели.",
            ephemeral=True,
        )

    # ------------------------------------------------------------------
    # РУЧНОЕ УПРАВЛЕНИЕ
    # ------------------------------------------------------------------
    @app_commands.command(name="vote_create_nomination", description="Создать номинацию вручную")
    @app_commands.describe(
        nom_id="Уникальный ID (латиница, цифры, _ или -)",
        title="Название номинации",
        emoji="Эмодзи номинации",
        description="Описание",
        allow_custom="Разрешить собственные варианты?",
    )
    @app_commands.default_permissions(administrator=True)
    async def vote_create_nomination(
        self,
        interaction: discord.Interaction,
        nom_id: str,
        title: str,
        emoji: str = "🍁",
        description: str = "",
        allow_custom: bool = True,
    ) -> None:
        if not _is_guild_interaction(interaction):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        nom_id = nom_id.lower().strip()
        title = title.strip()
        if not NOMINATION_ID_RE.fullmatch(nom_id):
            await interaction.response.send_message("❌ Некорректный ID номинации.", ephemeral=True)
            return
        if not title or len(title) > 100 or len(description) > 3500:
            await interaction.response.send_message("❌ Проверьте длину названия и описания.", ephemeral=True)
            return

        guild_id = str(interaction.guild.id)
        async with DATA_LOCK:
            all_votes = load_votes()
            state = all_votes.setdefault(guild_id, _default_guild_state())
            if nom_id in state.setdefault("nominations", {}):
                error = f"❌ Номинация `{nom_id}` уже существует."
                saved = False
            else:
                state["nominations"][nom_id] = {
                    "title": title,
                    "emoji": emoji[:100],
                    "description": description,
                    "color": NOMINATION_DEFAULT_COLOR,
                    "allow_custom": allow_custom,
                    "status": "open",
                    "panel_message_id": None,
                    "panel_channel_id": None,
                    "participants": [],
                    "votes": {},
                    "winner_id": None,
                    "announcement_pending": False,
                }
                saved = save_json_file(VOTES_FILE, all_votes)
                error = None if saved else "❌ Не удалось сохранить номинацию."

        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        log.info(
            "[ALAY] Создана номинация: guild=%s admin=%s nomination=%s title=%s",
            interaction.guild.id, interaction.user.id, nom_id, title,
        )
        await interaction.response.send_message(
            f"✅ Создана номинация **{title}**. Добавьте участников перед публикацией.",
            ephemeral=True,
        )

    @app_commands.command(name="vote_add_participant", description="Добавить кандидата в номинацию")
    @app_commands.describe(nom_id="ID номинации", user="Участник", display_name="Имя на кнопке")
    @app_commands.default_permissions(administrator=True)
    async def vote_add_participant(
        self,
        interaction: discord.Interaction,
        nom_id: str,
        user: discord.Member,
        display_name: str,
    ) -> None:
        if not _is_guild_interaction(interaction):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        display_name = display_name.strip()
        if not display_name:
            await interaction.response.send_message("❌ Имя на кнопке не должно быть пустым.", ephemeral=True)
            return

        guild_id = str(interaction.guild.id)
        async with DATA_LOCK:
            all_votes = load_votes()
            nom = all_votes.get(guild_id, {}).get("nominations", {}).get(nom_id)
            if not nom:
                error = "❌ Номинация не найдена."
                saved = False
            elif nom.get("status") != "open":
                error = "🔒 Добавлять кандидатов можно только в открытой номинации."
                saved = False
            else:
                participants = nom.setdefault("participants", [])
                existing = next(
                    (p for p in participants if _safe_user_id(p) == user.id), None
                )
                ordinary_count = sum(not p.get("custom", False) for p in participants)
                if existing and not existing.get("custom", False):
                    error = "❌ Этот участник уже есть среди основных кандидатов."
                    saved = False
                elif ordinary_count >= NOMINATION_MAX_PARTICIPANTS:
                    error = f"❌ Достигнут лимит в {NOMINATION_MAX_PARTICIPANTS} основных кандидатов."
                    saved = False
                elif existing:
                    # Переводим кастомного кандидата в основной, сохраняя его ID и голоса.
                    existing["custom"] = False
                    existing["display_name"] = display_name[:80]
                    existing.pop("author_id", None)
                    saved = save_json_file(VOTES_FILE, all_votes)
                    error = None if saved else "❌ Не удалось сохранить изменения."
                else:
                    participants.append(
                        {
                            "id": f"p_{user.id}",
                            "display_name": display_name[:80],
                            "user_id": user.id,
                            "custom": False,
                        }
                    )
                    saved = save_json_file(VOTES_FILE, all_votes)
                    error = None if saved else "❌ Не удалось сохранить кандидата."

        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        log.info(
            "[ALAY] Кандидат добавлен/переведён в основные: guild=%s admin=%s nomination=%s candidate=%s",
            interaction.guild.id, interaction.user.id, nom_id, user.id,
        )
        await interaction.response.send_message(
            f"✅ {user.mention} добавлен как **{display_name[:80]}**.", ephemeral=True
        )
        await self._update_panel_if_exists(interaction.guild.id, nom_id)

    @app_commands.command(name="vote_remove_participant", description="Удалить кандидата и его голоса")
    @app_commands.describe(nom_id="ID номинации", user="Участник")
    @app_commands.default_permissions(administrator=True)
    async def vote_remove_participant(
        self,
        interaction: discord.Interaction,
        nom_id: str,
        user: discord.Member,
    ) -> None:
        if not _is_guild_interaction(interaction):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return

        guild_id = str(interaction.guild.id)
        async with DATA_LOCK:
            all_votes = load_votes()
            nom = all_votes.get(guild_id, {}).get("nominations", {}).get(nom_id)
            if not nom:
                error = "❌ Номинация не найдена."
                removed_votes = 0
                saved = False
            elif nom.get("status") != "open":
                error = "🔒 Изменять состав кандидатов можно только в открытой номинации."
                removed_votes = 0
                saved = False
            else:
                target = next(
                    (p for p in nom.get("participants", []) if _safe_user_id(p) == user.id),
                    None,
                )
                if target is None:
                    error = "❌ Участник не найден среди кандидатов этой номинации."
                    removed_votes = 0
                    saved = False
                else:
                    target_id = str(target["id"])
                    nom["participants"] = [
                        p for p in nom.get("participants", [])
                        if str(p.get("id")) != target_id
                    ]
                    old_votes = nom.setdefault("votes", {})
                    before = len(old_votes)
                    nom["votes"] = {
                        voter_id: candidate_id
                        for voter_id, candidate_id in old_votes.items()
                        if str(candidate_id) != target_id
                    }
                    removed_votes = before - len(nom["votes"])
                    saved = save_json_file(VOTES_FILE, all_votes)
                    error = None if saved else "❌ Не удалось сохранить изменения."

        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        log.info(
            "[ALAY] Кандидат удалён: guild=%s admin=%s nomination=%s candidate=%s removed_votes=%s",
            interaction.guild.id, interaction.user.id, nom_id, user.id, removed_votes,
        )
        await interaction.response.send_message(
            f"✅ {user.mention} удалён. Удалено голосов за него: **{removed_votes}**.",
            ephemeral=True,
        )
        await self._update_panel_if_exists(interaction.guild.id, nom_id)

    # ------------------------------------------------------------------
    # АДМИН-ПАНЕЛЬ И ЭКСПОРТ
    # ------------------------------------------------------------------
    @app_commands.command(name="vote_admin", description="Открыть приватную панель ALAY")
    @app_commands.default_permissions(administrator=True)
    async def vote_admin(self, interaction: discord.Interaction) -> None:
        if not _is_guild_interaction(interaction):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return

        async with DATA_LOCK:
            guild_data = load_votes().get(str(interaction.guild.id))

        if not guild_data or not guild_data.get("nominations"):
            await interaction.response.send_message("❌ Мероприятие не настроено (`/vote_setup`).", ephemeral=True)
            return

        embed = discord.Embed(
            title="🍁 ALAY · Панель ведущего",
            description=(
                f"**{guild_data.get('event_name', ALAY_EVENT_NAME)}**\n"
                "Выберите номинацию, чтобы посмотреть голоса, изменить статус "
                "или объявить победителя. Результаты доступны только администрации."
            ),
            color=discord.Color(ALAY_CRIMSON),
        )
        embed.set_footer(text="ALATHEA · Alathea Legends Awards of the Year")

        download_button = discord.ui.Button(
            label="📥 Скачать все голоса (JSON)",
            style=discord.ButtonStyle.secondary,
            row=1,
        )

        async def download_callback(i: discord.Interaction) -> None:
            if i.guild is None:
                await i.response.send_message("Команда доступна только на сервере.", ephemeral=True)
                return
            async with DATA_LOCK:
                fresh_guild_data = load_votes().get(str(i.guild.id), {})

            report: dict[str, Any] = {
                "event_name": fresh_guild_data.get("event_name", ALAY_EVENT_NAME),
                "guild_id": str(i.guild.id),
                "exported_at": datetime.now(timezone.utc).isoformat(),
                "nominations": {},
            }

            for nomination_id, nom in fresh_guild_data.get("nominations", {}).items():
                votes = nom.get("votes", {})
                result_rows = []
                vote_mapping = []
                for voter_id, candidate_id in votes.items():
                    vote_mapping.append(
                        {
                            "voter_id": str(voter_id),
                            "participant_id": str(candidate_id),
                        }
                    )

                for participant in nom.get("participants", []):
                    participant_id = str(participant.get("id"))
                    voters = [
                        str(voter_id)
                        for voter_id, candidate_id in votes.items()
                        if str(candidate_id) == participant_id
                    ]
                    result_rows.append(
                        {
                            "participant_id": participant_id,
                            "display_name": participant.get("display_name", "Без имени"),
                            "user_id": str(participant.get("user_id", "")),
                            "custom": bool(participant.get("custom", False)),
                            "votes": len(voters),
                            "voters": voters,
                        }
                    )

                report["nominations"][nomination_id] = {
                    "title": nom.get("title", nomination_id),
                    "status": nom.get("status", "unknown"),
                    "total_votes": len(votes),
                    "participants": result_rows,
                    "votes_by_voter": vote_mapping,
                    "winner_id": nom.get("winner_id"),
                }

            payload = json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8")
            buffer = io.BytesIO(payload)
            buffer.seek(0)
            await i.response.send_message(
                "📥 Полная выгрузка результатов и соответствия «кто за кого голосовал»:",
                file=discord.File(buffer, filename="alay_votes_full.json"),
                ephemeral=True,
            )

        download_button.callback = download_callback
        view = discord.ui.View(timeout=300)
        view.add_item(NominationSelect(self.bot, str(interaction.guild.id), guild_data["nominations"]))
        view.add_item(download_button)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    # ------------------------------------------------------------------
    # ПУБЛИКАЦИЯ И СБРОС
    # ------------------------------------------------------------------
    @app_commands.command(name="vote_publish", description="Опубликовать или перепубликовать панели ALAY")
    @app_commands.describe(channel="Текстовый канал для номинаций")
    @app_commands.default_permissions(administrator=True)
    async def vote_publish(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
    ) -> None:
        if not _is_guild_interaction(interaction):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)

        guild_id = str(interaction.guild.id)
        async with DATA_LOCK:
            initial_state = load_votes().get(guild_id)
        if not initial_state or not initial_state.get("nominations"):
            await interaction.followup.send("❌ Сначала настройте номинации.", ephemeral=True)
            return

        # Сначала удаляем старые активные панели из ИХ исходных каналов.
        # Объявленные карточки победителей не трогаем.
        deletion_failures: list[str] = []
        for nom_id, nom in initial_state["nominations"].items():
            if nom.get("status") == "announced":
                continue
            old_message_id = nom.get("panel_message_id")
            old_channel_id = nom.get("panel_channel_id") or initial_state.get("channel_id")
            if not old_message_id or not old_channel_id:
                continue
            try:
                old_channel = await _resolve_channel(self.bot, int(old_channel_id))
                if old_channel is None:
                    # Канал уже удалён — удалять сообщение в нём больше негде.
                    continue
                old_message = await old_channel.fetch_message(int(old_message_id))
                await old_message.delete()
            except discord.NotFound:
                pass
            except (discord.Forbidden, discord.HTTPException) as exc:
                deletion_failures.append(f"{nom_id}: {exc}")
                log.warning(
                    "[ALAY] Не удалось удалить старую панель перед публикацией: guild=%s nomination=%s channel=%s error=%s",
                    interaction.guild.id, nom_id, old_channel_id, exc,
                )

        if deletion_failures:
            details = "\n".join(f"• {item}" for item in deletion_failures[:8])
            await interaction.followup.send(
                "⚠️ Не удалось удалить все старые панели. Новые не публиковались, "
                "чтобы не создавать дубликаты. Проверьте права бота и повторите команду.\n"
                f"{details}",
                ephemeral=True,
            )
            return

        async with DATA_LOCK:
            all_votes = load_votes()
            guild_data = all_votes.get(guild_id)
            if not guild_data:
                await interaction.followup.send("❌ Конфигурация была удалена во время публикации.", ephemeral=True)
                return
            old_guild_channel_id = initial_state.get("channel_id")
            for nom in guild_data.get("nominations", {}).values():
                if nom.get("status") == "announced":
                    # Старые карточки остаются в прежнем канале и должны удаляться
                    # оттуда при /vote_reset или удалении номинации.
                    if not nom.get("panel_channel_id") and old_guild_channel_id:
                        nom["panel_channel_id"] = old_guild_channel_id
                else:
                    nom["panel_message_id"] = None
                    nom["panel_channel_id"] = None
            guild_data["channel_id"] = channel.id
            saved = save_json_file(VOTES_FILE, all_votes)

        if not saved:
            await interaction.followup.send("❌ Не удалось сохранить канал публикации.", ephemeral=True)
            return

        posted = 0
        errors: list[str] = []
        nominations = list(guild_data.get("nominations", {}).items())
        total = len(nominations)

        for position, (nom_id, nom_data) in enumerate(nominations, start=1):
            if nom_data.get("status") == "announced":
                continue
            ordinary_count = sum(
                not p.get("custom", False)
                for p in nom_data.get("participants", [])
            )
            if ordinary_count == 0 and not nom_data.get("allow_custom", False):
                errors.append(f"{nom_id}: нет кандидатов и отключены собственные варианты")
                continue

            embed = _make_nomination_embed(
                guild_data.get("event_name", ALAY_EVENT_NAME),
                nom_data,
                position,
                total,
            )
            view = NominationView(
                cog=self.bot.get_cog("Nominations"),
                guild_id=guild_id,
                nom_id=nom_id,
                participants=nom_data.get("participants", []),
                allow_custom=nom_data.get("allow_custom", False),
                is_closed=nom_data.get("status") != "open",
            )

            nomination_file = None
            if nom_id in CANDIDATE_CARD_NOMINATIONS:
                try:
                    image_bytes = await build_nomination_candidates_card(
                        guild=interaction.guild,
                        participants=nom_data.get("participants", []),
                        background_path=_nomination_background_path(guild_data, nom_data),
                    )
                    filename = f"alay_{nom_id}_nominees.png"
                    embed.set_image(url=f"attachment://{filename}")
                    nomination_file = discord.File(io.BytesIO(image_bytes), filename=filename)
                except Exception:
                    # The vote panel must remain publishable even if image generation fails.
                    log.exception("[ALAY] Не удалось собрать карточку кандидатов: guild=%s nomination=%s", interaction.guild.id, nom_id)

            try:
                if nomination_file is not None:
                    message = await channel.send(embed=embed, view=view, file=nomination_file)
                else:
                    message = await channel.send(embed=embed, view=view)
            except discord.HTTPException as exc:
                errors.append(f"{nom_id}: не удалось отправить панель ({exc})")
                log.warning(
                    "[ALAY] Не удалось отправить панель: guild=%s nomination=%s channel=%s error=%s",
                    interaction.guild.id, nom_id, channel.id, exc,
                )
                continue

            async with DATA_LOCK:
                fresh_votes = load_votes()
                live_nom = (
                    fresh_votes.get(guild_id, {})
                    .get("nominations", {})
                    .get(nom_id)
                )
                if live_nom is None:
                    try:
                        await message.delete()
                    except discord.HTTPException:
                        pass
                    errors.append(f"{nom_id}: запись исчезла во время публикации")
                    continue
                live_nom["panel_message_id"] = message.id
                live_nom["panel_channel_id"] = channel.id
                saved = save_json_file(VOTES_FILE, fresh_votes)

            if not saved:
                try:
                    await message.delete()
                except discord.HTTPException:
                    pass
                errors.append(f"{nom_id}: сообщение отправлено, но ID не удалось сохранить")
                continue
            posted += 1

        if errors:
            log.warning(
                "[ALAY] Публикация завершилась частично: guild=%s admin=%s channel=%s posted=%s failed=%s",
                interaction.guild.id, interaction.user.id, channel.id, posted, len(errors),
            )
        else:
            log.info(
                "[ALAY] Панели опубликованы: guild=%s admin=%s channel=%s posted=%s",
                interaction.guild.id, interaction.user.id, channel.id, posted,
            )
        summary = f"✅ Опубликовано панелей: **{posted}** в {channel.mention}."
        if errors:
            summary += "\n\n⚠️ Не удалось обработать:\n" + "\n".join(f"• {e}" for e in errors[:8])
        await interaction.followup.send(summary, ephemeral=True)

    @app_commands.command(name="vote_reset", description="Удалить панели и полностью сбросить ALAY")
    @app_commands.default_permissions(administrator=True)
    async def vote_reset(self, interaction: discord.Interaction) -> None:
        if not _is_guild_interaction(interaction):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)

        guild_id = str(interaction.guild.id)
        async with DATA_LOCK:
            all_votes = load_votes()
            guild_data = all_votes.get(guild_id)
            if guild_data:
                # Сначала закрываем все активные номинации, чтобы во время
                # удаления сообщений не принимались новые голоса.
                for nom in guild_data.get("nominations", {}).values():
                    if nom.get("status") != "announced":
                        nom["status"] = "closed"
                closed_saved = save_json_file(VOTES_FILE, all_votes)
            else:
                closed_saved = True
        if not guild_data:
            await interaction.followup.send("❌ Данных мероприятия и так нет.", ephemeral=True)
            return
        if not closed_saved:
            await interaction.followup.send("❌ Не удалось закрыть голосование перед сбросом. Данные не удалены.", ephemeral=True)
            return

        failures: list[str] = []
        for nom_id, nom in guild_data.get("nominations", {}).items():
            message_id = nom.get("panel_message_id")
            channel_id = nom.get("panel_channel_id") or guild_data.get("channel_id")
            if not message_id or not channel_id:
                continue
            try:
                channel = await _resolve_channel(self.bot, int(channel_id))
                if channel is None:
                    continue
                message = await channel.fetch_message(int(message_id))
                await message.delete()
            except discord.NotFound:
                pass
            except (discord.Forbidden, discord.HTTPException) as exc:
                failures.append(f"{nom_id}: {exc}")

        if failures:
            log.warning(
                "[ALAY] Сброс выполнен не полностью: guild=%s admin=%s failures=%s details=%s",
                interaction.guild.id, interaction.user.id, len(failures), "; ".join(failures[:5]),
            )
            # Если часть сообщений не удалось удалить, хотя бы синхронизируем
            # их визуальный статус с уже закрытым состоянием в базе.
            for nom_id, nom in guild_data.get("nominations", {}).items():
                if nom.get("status") != "announced":
                    await self._update_panel_if_exists(interaction.guild.id, nom_id)
            details = "\n".join(f"• {item}" for item in failures[:8])
            await interaction.followup.send(
                "⚠️ Не все сообщения удалось удалить. Остатки голосования закрыты, "
                "данные сохранены, чтобы можно было повторить сброс после исправления прав.\n" + details,
                ephemeral=True,
            )
            return

        async with DATA_LOCK:
            all_votes = load_votes()
            all_votes.pop(guild_id, None)
            saved = save_json_file(VOTES_FILE, all_votes)

        if saved:
            log.info(
                "[ALAY] Мероприятие полностью сброшено: guild=%s admin=%s nominations=%s",
                interaction.guild.id, interaction.user.id, len(guild_data.get("nominations", {})),
            )
            await interaction.followup.send(
                "✅ Панели удалены, голоса и конфигурация ALAY полностью сброшены.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "❌ Сообщения удалены, но файл данных не удалось обновить. Повторите `/vote_reset`.",
                ephemeral=True,
            )

    # ------------------------------------------------------------------
    # ВСПОМОГАТЕЛЬНЫЕ МЕТОДЫ
    # ------------------------------------------------------------------
    async def _update_panel_if_exists(self, guild_id: int, nom_id: str) -> bool:
        guild_key = str(guild_id)
        async with DATA_LOCK:
            guild_data = load_votes().get(guild_key, {})
            nom = guild_data.get("nominations", {}).get(nom_id)
        if not nom or nom.get("status") == "announced":
            return False

        message_id = nom.get("panel_message_id")
        channel_id = nom.get("panel_channel_id") or guild_data.get("channel_id")
        if not message_id or not channel_id:
            return False

        try:
            channel = await _resolve_channel(self.bot, int(channel_id))
            if channel is None:
                log.warning("Канал панели номинации %s удалён или недоступен", nom_id)
                return False
            message = await channel.fetch_message(int(message_id))
            all_nom_ids = list(guild_data.get("nominations", {}))
            position = all_nom_ids.index(nom_id) + 1 if nom_id in all_nom_ids else None
            embed = _make_nomination_embed(
                guild_data.get("event_name", ALAY_EVENT_NAME),
                nom,
                position,
                len(all_nom_ids) if position else None,
            )
            view = NominationView(
                cog=self.bot.get_cog("Nominations"),
                guild_id=guild_key,
                nom_id=nom_id,
                participants=nom.get("participants", []),
                allow_custom=nom.get("allow_custom", False),
                is_closed=nom.get("status") != "open",
            )
            if nom_id in CANDIDATE_CARD_NOMINATIONS:
                guild = self.bot.get_guild(int(guild_key)) or getattr(channel, "guild", None)
                image_bytes = await build_nomination_candidates_card(
                    guild=guild,
                    participants=nom.get("participants", []),
                    background_path=_nomination_background_path(guild_data, nom),
                )
                filename = f"alay_{nom_id}_nominees.png"
                embed.set_image(url=f"attachment://{filename}")
                image_file = discord.File(io.BytesIO(image_bytes), filename=filename)
                await message.edit(embed=embed, view=view, attachments=[image_file])
            else:
                await message.edit(embed=embed, view=view)
            return True
        except discord.NotFound:
            log.warning("Панель номинации %s уже удалена из Discord", nom_id)
        except (discord.Forbidden, discord.HTTPException) as exc:
            log.warning("Не удалось обновить панель %s: %s", nom_id, exc)
        except Exception:
            log.exception("[ALAY] Неожиданная ошибка при обновлении панели %s", nom_id)
        return False

    async def _do_announce(
        self,
        interaction: discord.Interaction,
        guild_id: str,
        nom_id: str,
        winner_id: str,
    ) -> None:
        """Сначала обновляет публичное сообщение, затем фиксирует status=announced."""
        lock_key = f"{guild_id}:{nom_id}"
        announce_lock = self._announcement_locks.setdefault(lock_key, asyncio.Lock())

        async with announce_lock:
            async with DATA_LOCK:
                all_votes = load_votes()
                guild_data = all_votes.get(guild_id)
                nom = (guild_data or {}).get("nominations", {}).get(nom_id)
                if not guild_data or not nom:
                    await interaction.followup.send("❌ Номинация больше не существует.", ephemeral=True)
                    return
                if nom.get("status") == "announced":
                    await interaction.followup.send("Эта номинация уже объявлена.", ephemeral=True)
                    return
                if nom.get("status") != "closed":
                    await interaction.followup.send("Сначала закройте голосование.", ephemeral=True)
                    return

                winner = next(
                    (p for p in nom.get("participants", []) if str(p.get("id")) == str(winner_id)),
                    None,
                )
                if winner is None:
                    await interaction.followup.send("❌ Выбранный кандидат больше не найден.", ephemeral=True)
                    return

                votes = nom.get("votes", {})
                vote_counts: dict[str, int] = {}
                for candidate_id in votes.values():
                    candidate_key = str(candidate_id)
                    vote_counts[candidate_key] = vote_counts.get(candidate_key, 0) + 1
                if not vote_counts or vote_counts.get(str(winner_id), 0) != max(vote_counts.values()):
                    await interaction.followup.send(
                        "❌ Результаты изменились. Повторно откройте админ-панель и проверьте лидеров.",
                        ephemeral=True,
                    )
                    return

                channel_id = nom.get("panel_channel_id") or guild_data.get("channel_id")
                message_id = nom.get("panel_message_id")
                if not channel_id or not message_id:
                    await interaction.followup.send(
                        "❌ У номинации нет опубликованной панели. Выполните `/vote_publish`.",
                        ephemeral=True,
                    )
                    return

                # Флаг помогает диагностировать прерванную публикацию карточки.
                nom["announcement_pending"] = True
                saved_pending = save_json_file(VOTES_FILE, all_votes)
                if not saved_pending:
                    await interaction.followup.send("❌ Не удалось зафиксировать начало объявления.", ephemeral=True)
                    return
                nomination_snapshot = dict(nom)
                background_path = _nomination_background_path(guild_data, nomination_snapshot)

            try:
                user: discord.abc.User | None = None
                if interaction.guild is not None:
                    user = interaction.guild.get_member(int(winner.get("user_id", 0)))
                    if user is None:
                        try:
                            user = await interaction.guild.fetch_member(int(winner.get("user_id", 0)))
                        except (discord.NotFound, discord.Forbidden, discord.HTTPException, ValueError):
                            user = None

                image_bytes = await build_winner_card(
                    user=user,
                    display_name=str(winner.get("display_name") or "Без имени"),
                    nomination_title=str(nomination_snapshot.get("title") or nom_id),
                    background_path=background_path,
                )

                channel = await _resolve_channel(self.bot, int(channel_id))
                if channel is None:
                    raise RuntimeError(f"Канал {channel_id} недоступен")
                message = await channel.fetch_message(int(message_id))
                image_file = discord.File(io.BytesIO(image_bytes), filename="alay_winner.png")
                winner_embed = discord.Embed(color=discord.Color(ALAY_CRIMSON))
                winner_embed.set_image(url="attachment://alay_winner.png")
                winner_embed.set_footer(text="🍁 ALAY · ALATHEA · Alathea Legends Awards of the Year")
                await message.edit(
                    content=f"🏆 **{nomination_snapshot['title']} · Победитель: {winner['display_name']}**",
                    embed=winner_embed,
                    attachments=[image_file],
                    view=None,
                )
            except Exception as exc:
                log.exception("[ALAY] Не удалось объявить победителя: guild=%s admin=%s nomination=%s", guild_id, interaction.user.id, nom_id)
                async with DATA_LOCK:
                    fresh_votes = load_votes()
                    live_nom = fresh_votes.get(guild_id, {}).get("nominations", {}).get(nom_id)
                    if live_nom:
                        live_nom["announcement_pending"] = False
                        save_json_file(VOTES_FILE, fresh_votes)
                await interaction.followup.send(
                    f"⚠️ Карточку не удалось опубликовать: `{exc}`. Голосование осталось закрытым; попробуйте объявить повторно.",
                    ephemeral=True,
                )
                return

            async with DATA_LOCK:
                fresh_votes = load_votes()
                live_nom = fresh_votes.get(guild_id, {}).get("nominations", {}).get(nom_id)
                if live_nom is None:
                    await interaction.followup.send(
                        "⚠️ Карточка опубликована, но запись номинации исчезла из файла данных.",
                        ephemeral=True,
                    )
                    return
                live_nom["status"] = "announced"
                live_nom["winner_id"] = str(winner_id)
                live_nom["announcement_pending"] = False
                saved_final = save_json_file(VOTES_FILE, fresh_votes)

            if saved_final:
                log.info(
                    "[ALAY] Победитель объявлен: guild=%s admin=%s nomination=%s winner=%s votes=%s",
                    guild_id, interaction.user.id, nom_id, winner.get("user_id"),
                    vote_counts.get(str(winner_id), 0),
                )
                await interaction.followup.send(
                    f"✅ **{winner['display_name']}** объявлен победителем ALAY! 🍁",
                    ephemeral=True,
                )
            else:
                await interaction.followup.send(
                    "⚠️ Карточка уже опубликована, но не удалось сохранить финальный статус. "
                    "Проверьте `votes.json` перед повторным объявлением.",
                    ephemeral=True,
                )


# ------------------------------------------------------------------
# SELECT И ДЕЙСТВИЯ АДМИН-ПАНЕЛИ
# ------------------------------------------------------------------
def _safe_user_id(participant: dict[str, Any]) -> int | None:
    try:
        return int(participant.get("user_id"))
    except (TypeError, ValueError):
        return None


class NominationSelect(discord.ui.Select):
    def __init__(self, bot: commands.Bot, guild_id: str, nominations: dict[str, Any]):
        self.bot = bot
        self.guild_id = guild_id
        options = []
        for nom_id, data in list(nominations.items())[:25]:
            status = data.get("status", "open")
            status_emoji = "🟢" if status == "open" else "🔴" if status == "closed" else "🏆"
            options.append(
                discord.SelectOption(
                    label=str(data.get("title") or nom_id)[:100],
                    value=str(nom_id),
                    description=f"Статус: {status.upper()}"[:100],
                    emoji=status_emoji,
                )
            )
        super().__init__(
            placeholder="Выберите номинацию...",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        nom_id = self.values[0]
        view = NominationActionView(self.bot, self.guild_id, nom_id)
        await interaction.response.send_message(
            f"🍁 Управление номинацией **{nom_id}**:",
            view=view,
            ephemeral=True,
        )


class NominationActionView(discord.ui.View):
    def __init__(self, bot: commands.Bot, guild_id: str, nom_id: str):
        super().__init__(timeout=300)
        self.bot = bot
        self.guild_id = guild_id
        self.nom_id = nom_id

    @discord.ui.button(label="📊 Голоса", style=discord.ButtonStyle.primary, row=0)
    async def btn_votes(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        async with DATA_LOCK:
            nom = (
                load_votes().get(self.guild_id, {})
                .get("nominations", {})
                .get(self.nom_id)
            )
        if not nom:
            await interaction.response.send_message("❌ Номинация не найдена.", ephemeral=True)
            return

        votes = nom.get("votes", {})
        counts: dict[str, int] = {}
        for candidate_id in votes.values():
            candidate_key = str(candidate_id)
            counts[candidate_key] = counts.get(candidate_key, 0) + 1

        sorted_participants = sorted(
            nom.get("participants", []),
            key=lambda p: (
                counts.get(str(p.get("id")), 0),
                str(p.get("display_name", "")).casefold(),
            ),
            reverse=True,
        )
        pages: list[discord.Embed] = []
        page_text = ""

        def flush_page() -> None:
            nonlocal page_text
            if page_text:
                pages.append(
                    discord.Embed(
                        title=f"🍁 ALAY · {nom['title']} · Голоса",
                        description=page_text,
                        color=discord.Color(ALAY_CRIMSON),
                    )
                )
                page_text = ""

        for participant in sorted_participants:
            participant_id = str(participant.get("id"))
            count = counts.get(participant_id, 0)
            if count == 0:
                continue
            voters = [
                str(voter_id)
                for voter_id, candidate_id in votes.items()
                if str(candidate_id) == participant_id
            ]
            safe_name = discord.utils.escape_markdown(
                discord.utils.escape_mentions(str(participant.get("display_name") or "Без имени"))
            )
            lines = [f"**{count}** — {safe_name}"]
            lines.extend(
                "> " + ", ".join(f"<@{voter_id}>" for voter_id in voters[offset : offset + 12])
                for offset in range(0, len(voters), 12)
            )

            for line in lines:
                # Discord embed description ограничен 4096 символами.
                # Делим список проголосовавших по строкам, не отбрасывая ID.
                if page_text and len(page_text) + len(line) + 2 > 3600:
                    flush_page()
                page_text += line + "\n"
            page_text += "\n"

        flush_page()
        if not pages:
            pages = [
                discord.Embed(
                    title=f"🍁 ALAY · {nom['title']} · Голоса",
                    description="Пока никто не проголосовал.",
                    color=discord.Color(ALAY_CRIMSON),
                )
            ]
        for index, embed in enumerate(pages, start=1):
            embed.set_footer(text=f"Страница {index}/{len(pages)} · Всего голосов: {len(votes)} · Видно только администрации")

        # discord.py ожидает, что необязательный аргумент view будет пропущен,
        # а не явно передан как None. Иначе некоторые версии обращаются к
        # None.is_finished() внутри InteractionResponse.send_message().
        if len(pages) > 1:
            await interaction.response.send_message(
                embed=pages[0],
                view=PagedEmbedView(pages),
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                embed=pages[0],
                ephemeral=True,
            )

    @discord.ui.button(label="🔒 Закрыть / 🔓 Открыть", style=discord.ButtonStyle.secondary, row=0)
    async def btn_toggle(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        async with DATA_LOCK:
            all_votes = load_votes()
            nom = all_votes.get(self.guild_id, {}).get("nominations", {}).get(self.nom_id)
            if not nom:
                error = "❌ Номинация не найдена."
                saved = False
                new_status = None
            elif nom.get("status") == "announced":
                error = "❌ Объявленную номинацию нельзя открыть или закрыть."
                saved = False
                new_status = None
            else:
                nom["status"] = "closed" if nom.get("status") == "open" else "open"
                new_status = nom["status"]
                saved = save_json_file(VOTES_FILE, all_votes)
                error = None if saved else "❌ Не удалось сохранить статус."

        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        cog = self.bot.get_cog("NominationsAdmin")
        if cog:
            await cog._update_panel_if_exists(int(self.guild_id), self.nom_id)
        status_text = "закрыто 🔒" if new_status == "closed" else "открыто 🔓"
        log.info(
            "[ALAY] Статус голосования изменён: guild=%s admin=%s nomination=%s status=%s",
            self.guild_id, interaction.user.id, self.nom_id, new_status,
        )
        await interaction.followup.send(f"✅ Голосование теперь **{status_text}**.", ephemeral=True)

    @discord.ui.button(label="🏆 Объявить", style=discord.ButtonStyle.success, row=1)
    async def btn_announce(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        async with DATA_LOCK:
            nom = (
                load_votes().get(self.guild_id, {})
                .get("nominations", {})
                .get(self.nom_id)
            )
        if not nom:
            await interaction.response.send_message("❌ Номинация не найдена.", ephemeral=True)
            return
        if nom.get("status") == "announced":
            await interaction.response.send_message("Эта номинация уже объявлена.", ephemeral=True)
            return
        if nom.get("status") != "closed":
            await interaction.response.send_message("Сначала закройте голосование, затем объявляйте победителя.", ephemeral=True)
            return

        votes = nom.get("votes", {})
        counts: dict[str, int] = {}
        for candidate_id in votes.values():
            candidate_key = str(candidate_id)
            counts[candidate_key] = counts.get(candidate_key, 0) + 1
        if not counts:
            await interaction.response.send_message("❌ Нет голосов для объявления победителя.", ephemeral=True)
            return

        max_votes = max(counts.values())
        leaders = [
            p for p in nom.get("participants", [])
            if counts.get(str(p.get("id")), 0) == max_votes
        ]
        if not leaders:
            await interaction.response.send_message("❌ Не удалось определить лидеров. Проверьте данные голосования.", ephemeral=True)
            return

        if len(leaders) > 1:
            tie_view = TieWinnerView(
                self.bot.get_cog("NominationsAdmin"),
                self.guild_id,
                self.nom_id,
                leaders,
                max_votes,
            )
            await interaction.response.send_message(
                tie_view._content(),
                view=tie_view,
                ephemeral=True,
            )
            return

        winner = leaders[0]
        confirm_view = discord.ui.View(timeout=90)
        confirm_button = discord.ui.Button(
            label=f"🏆 Объявить: {str(winner.get('display_name') or 'победитель')[:65]}",
            style=discord.ButtonStyle.success,
        )

        async def confirm_callback(i: discord.Interaction) -> None:
            await i.response.defer(ephemeral=True)
            cog = self.bot.get_cog("NominationsAdmin")
            if cog:
                await cog._do_announce(i, self.guild_id, self.nom_id, str(winner["id"]))

        confirm_button.callback = confirm_callback
        confirm_view.add_item(confirm_button)
        await interaction.response.send_message(
            f"Победитель: **{winner.get('display_name', 'Без имени')}** · **{max_votes}** голосов.\nОпубликовать карточку ALAY?",
            view=confirm_view,
            ephemeral=True,
        )

    @discord.ui.button(label="🗑️ Удалить", style=discord.ButtonStyle.danger, row=1)
    async def btn_delete(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        confirm_view = discord.ui.View(timeout=60)
        confirm_button = discord.ui.Button(
            label="Да, удалить навсегда",
            style=discord.ButtonStyle.danger,
        )
        cancel_button = discord.ui.Button(
            label="Отмена",
            style=discord.ButtonStyle.secondary,
        )

        async def confirm_callback(i: discord.Interaction) -> None:
            await i.response.defer(ephemeral=True)
            async with DATA_LOCK:
                snapshot = load_votes()
                guild_data = snapshot.get(self.guild_id, {})
                nom = guild_data.get("nominations", {}).get(self.nom_id)
            if not nom:
                await i.edit_original_response(content="❌ Номинация уже удалена.", view=None)
                return

            message_id = nom.get("panel_message_id")
            channel_id = nom.get("panel_channel_id") or guild_data.get("channel_id")
            if message_id and not channel_id:
                await i.edit_original_response(
                    content="⚠️ Неизвестен канал публичной панели. Данные номинации сохранены.",
                    view=None,
                )
                return
            if message_id and channel_id:
                try:
                    channel = await _resolve_channel(self.bot, int(channel_id))
                    if channel is not None:
                        message = await channel.fetch_message(int(message_id))
                        await message.delete()
                    # Если канал уже удалён, публичное сообщение также недоступно.
                except discord.NotFound:
                    pass
                except (discord.Forbidden, discord.HTTPException) as exc:
                    await i.edit_original_response(
                        content=f"⚠️ Не удалось удалить сообщение ({exc}). Данные номинации сохранены.",
                        view=None,
                    )
                    return

            async with DATA_LOCK:
                all_votes = load_votes()
                live_guild = all_votes.get(self.guild_id, {})
                live_nominations = live_guild.get("nominations", {})
                if self.nom_id not in live_nominations:
                    saved = True
                else:
                    del live_nominations[self.nom_id]
                    if not live_nominations:
                        live_guild["channel_id"] = None
                    saved = save_json_file(VOTES_FILE, all_votes)

            if saved:
                log.info(
                    "[ALAY] Номинация удалена: guild=%s admin=%s nomination=%s",
                    self.guild_id, i.user.id, self.nom_id,
                )
            result = (
                f"✅ Номинация `{self.nom_id}`, её панель и голоса удалены."
                if saved
                else "⚠️ Сообщение удалено, но файл данных не удалось сохранить. Повторите удаление."
            )
            await i.edit_original_response(content=result, view=None)

        async def cancel_callback(i: discord.Interaction) -> None:
            await i.response.edit_message(content="Удаление отменено.", view=None)

        confirm_button.callback = confirm_callback
        cancel_button.callback = cancel_callback
        confirm_view.add_item(confirm_button)
        confirm_view.add_item(cancel_button)
        await interaction.response.send_message(
            f"⚠️ Удалить **{self.nom_id}**? Будут удалены публичное сообщение, все голоса и запись номинации.",
            view=confirm_view,
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(NominationsAdmin(bot))
