"""Публичная система голосования ALAY: кнопки и кастомные варианты."""
from __future__ import annotations

import logging
import uuid
from typing import Any

import discord
from discord.ext import commands

from config import DATA_LOCK, NOMINATION_MAX_PARTICIPANTS, VOTES_FILE
from utils import load_votes, save_json_file

log = logging.getLogger(__name__)


def _participant_user_id(participant: dict[str, Any]) -> int | None:
    """Безопасно привести сохранённый Discord ID к int."""
    try:
        return int(participant.get("user_id"))
    except (TypeError, ValueError):
        return None


class CustomUserSelect(discord.ui.UserSelect):
    """Эфемерный выбор кандидата, отсутствующего среди публичных кнопок."""

    def __init__(self, cog: "Nominations", guild_id: str, nom_id: str):
        super().__init__(
            placeholder="Выберите участника для голоса...",
            min_values=1,
            max_values=1,
        )
        self.cog = cog
        self.guild_id = guild_id
        self.nom_id = nom_id

    async def callback(self, interaction: discord.Interaction) -> None:
        selected_user = self.values[0]
        if selected_user.bot:
            await interaction.response.send_message(
                "❌ За ботов голосовать нельзя.", ephemeral=True
            )
            return

        display_name = getattr(selected_user, "display_name", None) or selected_user.name
        await self.cog.process_vote(
            interaction,
            self.guild_id,
            self.nom_id,
            user_id=selected_user.id,
            display_name=display_name,
        )


class CustomVoteView(discord.ui.View):
    """Временная View для эфемерного UserSelect."""

    def __init__(self, cog: "Nominations", guild_id: str, nom_id: str):
        super().__init__(timeout=60)
        self.add_item(CustomUserSelect(cog, guild_id, nom_id))


class NominationView(discord.ui.View):
    """Постоянная публичная панель. Кастомные кандидаты не создают кнопки."""

    def __init__(
        self,
        cog: "Nominations",
        guild_id: str,
        nom_id: str,
        participants: list[dict[str, Any]],
        allow_custom: bool,
        is_closed: bool = False,
    ):
        super().__init__(timeout=None)
        self.cog = cog
        self.guild_id = str(guild_id)
        self.nom_id = nom_id

        # Кастомные кандидаты хранятся в БД и участвуют в подсчёте,
        # но в публичной панели отображаются только обычные кандидаты.
        button_participants = [
            p for p in participants if not p.get("custom", False)
        ][:NOMINATION_MAX_PARTICIPANTS]

        for index, participant in enumerate(button_participants):
            participant_id = str(participant["id"])
            display_name = str(participant.get("display_name") or "Без имени")
            button = discord.ui.Button(
                label=display_name[:80],
                style=discord.ButtonStyle.secondary,
                custom_id=(
                    f"alay:v:{self.guild_id}:{self.nom_id}:{participant_id}"
                ),
                disabled=is_closed,
                row=index // 5,
            )
            button.callback = self.make_vote_callback(participant_id)
            self.add_item(button)

        if allow_custom:
            # При 0–5 участниках это второй ряд; при 6–10 — третий.
            custom_row = (len(button_participants) + 4) // 5
            custom_button = discord.ui.Button(
                label="✏️ Свой вариант",
                style=discord.ButtonStyle.success,
                custom_id=f"alay:c:{self.guild_id}:{self.nom_id}",
                disabled=is_closed,
                row=custom_row,
            )
            custom_button.callback = self.custom_callback
            self.add_item(custom_button)

    def make_vote_callback(self, participant_id: str):
        async def callback(interaction: discord.Interaction) -> None:
            await self.cog.process_vote(
                interaction,
                self.guild_id,
                self.nom_id,
                participant_id=participant_id,
            )

        return callback

    async def custom_callback(self, interaction: discord.Interaction) -> None:
        view = CustomVoteView(self.cog, self.guild_id, self.nom_id)
        await interaction.response.send_message(
            "Выберите участника для своего варианта. Если он уже есть среди "
            "кандидатов, голос будет засчитан за существующую запись.",
            view=view,
            ephemeral=True,
        )


class Nominations(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self) -> None:
        """Восстановить persistent views для неопубликованных результатов."""
        async with DATA_LOCK:
            all_votes = load_votes()

        restored = 0
        for guild_id, guild_data in all_votes.items():
            for nom_id, nom_data in guild_data.get("nominations", {}).items():
                if nom_data.get("status", "open") == "announced":
                    continue

                view = NominationView(
                    cog=self,
                    guild_id=guild_id,
                    nom_id=nom_id,
                    participants=nom_data.get("participants", []),
                    allow_custom=nom_data.get("allow_custom", False),
                    is_closed=nom_data.get("status") != "open",
                )
                self.bot.add_view(view)
                restored += 1

        if restored:
            log.info("[ALAY] Восстановлены постоянные панели после перезапуска: count=%s", restored)

    async def process_vote(
        self,
        interaction: discord.Interaction,
        guild_id: str,
        nom_id: str,
        participant_id: str | None = None,
        user_id: int | None = None,
        display_name: str | None = None,
    ) -> None:
        """Записать/изменить один голос, не раскрывая его другим участникам."""
        if interaction.guild is None or str(interaction.guild.id) != str(guild_id):
            await interaction.response.send_message(
                "❌ Эта панель не относится к текущему серверу.", ephemeral=True
            )
            return

        created_custom = False
        error_message: str | None = None
        selected_name: str | None = None

        async with DATA_LOCK:
            all_votes = load_votes()
            guild_data = all_votes.get(str(guild_id))
            nom_data = (guild_data or {}).get("nominations", {}).get(nom_id)

            if not guild_data:
                error_message = "❌ Данные мероприятия не найдены."
            elif not nom_data:
                error_message = "❌ Номинация не найдена."
            elif nom_data.get("status") != "open":
                error_message = "🔒 Голосование уже закрыто."
            elif user_id is not None and not nom_data.get("allow_custom", False):
                error_message = "❌ Собственные варианты для этой номинации отключены."
            else:
                participants = nom_data.setdefault("participants", [])

                if user_id is not None:
                    # Если кандидат уже есть (обычный или добавленный ранее),
                    # используем его запись, не создавая дубликат.
                    existing = next(
                        (
                            p for p in participants
                            if _participant_user_id(p) == int(user_id)
                        ),
                        None,
                    )
                    if existing:
                        participant_id = str(existing["id"])
                        selected_name = str(existing.get("display_name") or display_name or "Без имени")
                    else:
                        participant_id = f"c_{uuid.uuid4().hex[:12]}"
                        selected_name = (display_name or "Без имени").strip()[:80]
                        participants.append(
                            {
                                "id": participant_id,
                                "display_name": selected_name,
                                "user_id": int(user_id),
                                "custom": True,
                                "author_id": interaction.user.id,
                            }
                        )
                        created_custom = True
                else:
                    selected = next(
                        (p for p in participants if str(p.get("id")) == str(participant_id)),
                        None,
                    )
                    if selected is None:
                        error_message = "❌ Этот вариант больше недоступен. Обновите панель."
                    else:
                        selected_name = str(selected.get("display_name") or "Без имени")
                        participant_id = str(selected["id"])

                if error_message is None and participant_id is not None:
                    voter_key = str(interaction.user.id)
                    votes = nom_data.setdefault("votes", {})
                    old_vote = votes.get(voter_key)
                    votes[voter_key] = participant_id

                    if not save_json_file(VOTES_FILE, all_votes):
                        error_message = "❌ Не удалось сохранить голос. Попробуйте ещё раз."

        if error_message:
            await interaction.response.send_message(error_message, ephemeral=True)
            return

        if old_vote is not None and old_vote != participant_id:
            message = f"✅ Ваш голос изменён на **{selected_name}**."
        else:
            message = f"✅ Ваш голос за **{selected_name}** принят."

        if created_custom:
            message += " Новый вариант сохранён без добавления кнопки на общую панель."

        await interaction.response.send_message(message, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Nominations(bot))
