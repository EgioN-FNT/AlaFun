"""Логика считалочки: общая милость Императоров, рекорды и рефанды."""
from __future__ import annotations

import datetime
import logging
import secrets

import discord
from discord import app_commands
from discord.ext import commands

from config import COUNTING_FILE, DATA_LOCK, REFUND_THRESHOLD
from cogs.counting_settings import (
    INITIAL_MISTAKES,
    MAX_MISTAKES,
    MIRACLE_CHANCE_PERCENT,
)
from math_engine import evaluate_expression
from utils import handle_app_command_error, load_counting, save_json_file

log = logging.getLogger(__name__)


GOLD = discord.Color.from_rgb(184, 154, 88)
RED = discord.Color.from_rgb(145, 55, 62)
PURPLE = discord.Color.from_rgb(113, 83, 151)


def _event_embed(
    title: str,
    description: str,
    color: discord.Color,
    footer: str | None = None,
) -> discord.Embed:
    """Единый стиль системных событий считалочки."""
    embed = discord.Embed(title=title, description=description, color=color)
    if footer:
        embed.set_footer(text=footer)
    return embed


def _normalise_counting_state(counting: dict) -> None:
    """Мягкая миграция старого counting.json без потери статистики."""
    try:
        remaining = int(counting.get("mistakes_remaining", INITIAL_MISTAKES))
    except (TypeError, ValueError):
        remaining = INITIAL_MISTAKES

    counting["mistakes_max"] = MAX_MISTAKES
    counting["mistakes_remaining"] = max(0, min(remaining, MAX_MISTAKES))
    counting["miracle_used"] = counting.get("miracle_used", False) is True

    # Номер, восстановленный рефандом. Он нужен, чтобы повторное прохождение
    # именно этого шага не выдавало бонусное право за рекорд.
    retry_number = counting.get("refund_retry_number")
    if retry_number is not None:
        try:
            counting["refund_retry_number"] = int(retry_number)
        except (TypeError, ValueError):
            counting.pop("refund_retry_number", None)

    if not isinstance(counting.get("users"), dict):
        counting["users"] = {}


def _roll_imperial_miracle() -> bool:
    """Ровно 1% вероятности: один шанс чуда на один период исчерпанной милости."""
    return secrets.randbelow(100) < MIRACLE_CHANCE_PERCENT


def _resolve_mistake(counting: dict) -> str:
    """Вернуть outcome: forgiven, miracle или reset; изменить запас милости."""
    remaining = int(counting.get("mistakes_remaining", INITIAL_MISTAKES))
    if remaining > 0:
        counting["mistakes_remaining"] = remaining - 1
        return "forgiven"

    if not counting.get("miracle_used", False):
        # Попытка расходуется независимо от результата броска: повторных
        # попыток по 1% в том же периоде исчерпанной милости не будет.
        counting["miracle_used"] = True
        if _roll_imperial_miracle():
            return "miracle"

    return "reset"


def _grant_record_mistake(counting: dict) -> bool:
    """Пополнить общий запас за новый рекорд, не превышая лимит в два права."""
    remaining = int(counting.get("mistakes_remaining", INITIAL_MISTAKES))
    if remaining >= MAX_MISTAKES:
        return False
    counting["mistakes_remaining"] = remaining + 1
    counting["miracle_used"] = False
    return True


class Counting(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_app_command_error(self, interaction, error):
        await handle_app_command_error(interaction, error)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        refund_awarded = False
        reaction: str | None = None
        event_embed: discord.Embed | None = None
        expression_reply: str | None = None
        audit_events: list[tuple[str, tuple[object, ...]]] = []

        async with DATA_LOCK:
            all_counting = load_counting()
            guild_key = str(message.guild.id)
            counting = all_counting.get(guild_key)
            if not counting or counting.get("channel_id") != message.channel.id:
                return

            _normalise_counting_state(counting)

            content = message.content.strip()
            user_key = str(message.author.id)
            users = counting["users"]
            if not isinstance(users.get(user_key), dict):
                users[user_key] = {"messages": 0, "refunds": 0}
            users[user_key].setdefault("messages", 0)
            users[user_key].setdefault("refunds", 0)
            users[user_key]["messages"] += 1

            # Персональный рефанд выдаётся за сообщения, но сообщение
            # на пороге также должно пройти обычную проверку считалочки.
            if users[user_key]["messages"] % REFUND_THRESHOLD == 0:
                users[user_key]["refunds"] += 1
                refund_awarded = True
                audit_events.append((
                    "[COUNTING] Выдан личный рефанд: guild=%s user=%s user_messages=%s refunds=%s",
                    (guild_key, message.author.id, users[user_key]["messages"], users[user_key]["refunds"]),
                ))

            first_word = content.split()[0] if content else ""
            number: int | None = None
            math_expr: str | None = None

            if first_word.isdigit():
                number = int(first_word)
            else:
                evaluated = evaluate_expression(first_word)
                if evaluated is not None:
                    number = evaluated
                    math_expr = first_word

            if number is not None:
                # Старый рефанд действителен, пока после сброса никто не
                # пытался продолжить счёт. Любая числовая попытка закрывает его.
                counting["last_break"] = None
                expected = int(counting.get("current_count", 1))
                last_user = counting.get("last_user_id")
                refund_retry_number = counting.get("refund_retry_number")
                is_refund_retry = (
                    refund_retry_number is not None
                    and number == expected
                    and number == int(refund_retry_number)
                )

                # Ошибка: повторный ход того же участника или неверное число.
                error_reason: str | None = None
                if message.author.id == last_user:
                    error_reason = "Нельзя отправлять два числа подряд."
                elif number != expected:
                    error_reason = f"Ожидалось число **{expected}**, а получено **{number}**."

                if error_reason is not None:
                    reaction = "❌"
                    outcome = _resolve_mistake(counting)
                    mistakes_remaining = counting["mistakes_remaining"]

                    if outcome == "forgiven":
                        audit_events.append((
                            "[COUNTING] Ошибка прощена: guild=%s user=%s expected=%s received=%s grace=%s/%s",
                            (guild_key, message.author.id, expected, number,
                             mistakes_remaining, MAX_MISTAKES),
                        ))
                        event_embed = _event_embed(
                            "🛡️ Милость Императоров",
                            f"**Ошибка прощена.** {error_reason}\n\n"
                            f"Счёт сохранён. Следующее число — **{expected}**.",
                            GOLD,
                            footer=(
                                f"Осталось прав на ошибку: "
                                f"{mistakes_remaining}/{MAX_MISTAKES}"
                            ),
                        )

                    elif outcome == "miracle":
                        audit_events.append((
                            "[COUNTING] Чудо Алатеи сработало: guild=%s user=%s expected=%s received=%s",
                            (guild_key, message.author.id, expected, number),
                        ))
                        # Секретное чудо — один успешный шанс до следующего
                        # пополнения милости или полного сброса.
                        event_embed = _event_embed(
                            "✨ Чудо Алатеи!",
                            "Императоры решили не замечать вашу ошибку. Счёт спасён!\n\n"
                            f"Следующее число — **{expected}**.",
                            PURPLE,
                            footer="Милость исчерпана, но судьба решила иначе.",
                        )

                    else:
                        audit_events.append((
                            "[COUNTING] Счёт сброшен: guild=%s user=%s expected=%s received=%s reason=%s",
                            (guild_key, message.author.id, expected, number, error_reason),
                        ))
                        # Запоминаем число и время ошибки для рефанда.
                        # Сам запас милости после рефанда не восстанавливается.
                        counting["last_break"] = {
                            "broken_count": expected,
                            "time": discord.utils.utcnow().isoformat(),
                            "user_id": message.author.id,
                        }
                        # Если прежний рефанд не успел восстановить игру до
                        # нового сброса, его бонусное исключение больше не нужно.
                        counting.pop("refund_retry_number", None)
                        counting["current_count"] = 1
                        counting["last_user_id"] = None
                        counting["on_record_streak"] = False
                        counting["mistakes_remaining"] = INITIAL_MISTAKES
                        counting["miracle_used"] = False

                        event_embed = _event_embed(
                            "⚖️ Милость исчерпана",
                            f"{error_reason}\n\n"
                            "Запас прощения закончился. **Счёт сброшен.**\n"
                            "Следующее число — **1**.",
                            RED,
                            footer="Рефанд можно использовать в течение 5 минут.",
                        )

                else:
                    # Верное число: продолжаем цепочку.
                    counting["current_count"] = expected + 1
                    counting["last_user_id"] = message.author.id
                    if is_refund_retry:
                        # Рефанд возвращает саму попытку, но не даёт за неё
                        # дополнительную защиту через награду за рекорд.
                        counting.pop("refund_retry_number", None)

                    previous_high_score = int(counting.get("high_score", 0))
                    is_new_record = counting["current_count"] > previous_high_score
                    record_started = is_new_record and not counting.get("on_record_streak", False)

                    if is_new_record:
                        counting["high_score"] = counting["current_count"]
                        if record_started:
                            counting["on_record_streak"] = True
                            # Первое значение — стартовая отметка, награда
                            # выдаётся только за преодоление существующего рекорда.
                            if previous_high_score > 0:
                                remaining = counting["mistakes_remaining"]

                                old_record_value = max(0, previous_high_score - 1)
                                new_record_value = counting["current_count"] - 1
                                if is_refund_retry:
                                    audit_events.append((
                                        "[COUNTING] Новый рекорд обновлён после рефанда без бонуса: guild=%s old=%s new=%s user=%s",
                                        (guild_key, max(0, previous_high_score - 1),
                                         counting["current_count"] - 1, message.author.id),
                                    ))
                                    # Этот конкретный шаг был возвращён рефандом:
                                    # рекорд обновляем, но право за него не выдаём.
                                    record_text = (
                                        "Сервер преодолел предыдущий результат!\n"
                                        "Но этот шаг восстановлен рефандом — "
                                        "дополнительное право за него не начисляется."
                                    )
                                else:
                                    bonus_granted = _grant_record_mistake(counting)
                                    remaining = counting["mistakes_remaining"]
                                    if bonus_granted:
                                        audit_events.append((
                                            "[COUNTING] Новый рекорд и бонус милости: guild=%s old=%s new=%s grace=%s/%s user=%s",
                                            (guild_key, max(0, previous_high_score - 1),
                                             counting["current_count"] - 1, remaining,
                                             MAX_MISTAKES, message.author.id),
                                        ))
                                        record_text = (
                                            "Сервер преодолел предыдущий результат! "
                                            "Императоры даруют вам:\n"
                                            "**🎁 +1 право на ошибку!**\n\n"
                                            f"Общий запас милости: **{remaining}/{MAX_MISTAKES}**."
                                        )
                                    else:
                                        audit_events.append((
                                            "[COUNTING] Новый рекорд без бонуса: запас милости полон; guild=%s old=%s new=%s user=%s",
                                            (guild_key, max(0, previous_high_score - 1),
                                             counting["current_count"] - 1, message.author.id),
                                        ))
                                        record_text = (
                                            "Сервер преодолел предыдущий результат!\n"
                                            "Но запас милости уже полон: "
                                            f"**{remaining}/{MAX_MISTAKES}**. "
                                            "Дополнительное право не потребовалось."
                                        )

                                event_embed = _event_embed(
                                    "🏆 Новый рекорд Алатеи!",
                                    f"{record_text}\n\n"
                                    f"Рекорд обновлён: **{old_record_value} → {new_record_value}**.",
                                    GOLD,
                                    footer="Алатея считает дальше. Во славу Императоров!",
                                )
                            else:
                                audit_events.append((
                                    "[COUNTING] Установлен первый рекорд: guild=%s record=%s user=%s",
                                    (guild_key, max(0, counting["current_count"] - 1), message.author.id),
                                ))
                    else:
                        counting["on_record_streak"] = False

                    reaction = "☑️" if is_new_record else "✅"
                    if math_expr:
                        expression_reply = (
                            f"**{math_expr} = {number}**\n"
                            f"Следующее число — **{counting['current_count']}**."
                        )

            # Сохраняем и обычные текстовые сообщения: рефанды считаются
            # именно по количеству сообщений, а не только по числам.
            saved = save_json_file(COUNTING_FILE, all_counting)
            if not saved:
                log.error("[COUNTING] Не удалось сохранить состояние: guild=%s", guild_key)
            else:
                for audit_message, audit_args in audit_events:
                    log.info(audit_message, *audit_args)

        # Сетевые запросы выполняются уже после освобождения DATA_LOCK.
        if refund_awarded:
            try:
                await message.reply(
                    f"🎁 {message.author.mention} написал {REFUND_THRESHOLD} сообщений "
                    "в этом канале и получает **1 рефанд счёта**! "
                    "(Используйте `/counting_refund` при ошибке)."
                )
            except discord.HTTPException as exc:
                log.warning("Не удалось отправить уведомление о рефанде: %s", exc)

        if reaction:
            try:
                await message.add_reaction(reaction)
            except discord.HTTPException as exc:
                log.warning("Не удалось добавить реакцию к сообщению считалочки: %s", exc)

        if event_embed:
            try:
                await message.reply(embed=event_embed)
            except discord.HTTPException as exc:
                log.warning("Не удалось отправить системную плашку считалочки: %s", exc)

        if expression_reply:
            try:
                await message.reply(expression_reply)
            except discord.HTTPException as exc:
                log.warning("Не удалось отправить результат вычисления: %s", exc)

    @app_commands.command(name="counting_stats", description="Статистика считалочки")
    async def counting_stats(self, interaction: discord.Interaction) -> None:
        async with DATA_LOCK:
            all_counting = load_counting()
            counting = all_counting.get(str(interaction.guild.id))
            if counting:
                _normalise_counting_state(counting)

        if not counting:
            await interaction.response.send_message(
                "Считалочка ещё не настроена на этом сервере.", ephemeral=True
            )
            return

        current_count = int(counting.get("current_count", 1))
        high_score = int(counting.get("high_score", 0))
        mistakes_remaining = counting["mistakes_remaining"]
        shields = "🛡️" * mistakes_remaining + "▫️" * (MAX_MISTAKES - mistakes_remaining)

        embed = discord.Embed(
            title="🍁 Считалочка Алатеи",
            description="Счёт во имя Императоров, где каждый имеет значение.",
            color=GOLD,
        )
        embed.add_field(name="Следующее число", value=f"**{current_count}**", inline=True)
        record_value = max(0, high_score - 1)
        embed.add_field(
            name="Рекорд сервера",
            value=f"**{record_value if high_score else 0}**",
            inline=True,
        )
        embed.add_field(
            name="🛡️ Милость Императоров",
            value=f"{shields}  **{mistakes_remaining}/{MAX_MISTAKES}**\n"
            "Общий запас прав на ошибку для всего сервера.",
            inline=False,
        )

        refund_list = []
        for user_id, data in counting.get("users", {}).items():
            if data.get("refunds", 0) > 0:
                member = interaction.guild.get_member(int(user_id))
                label = member.mention if member else f"<@{user_id}>"
                refund_list.append(f"{label}: {data['refunds']} шт.")

        refund_text = "\n".join(refund_list) if refund_list else "Ни у кого нет рефандов"
        if len(refund_text) > 1024:
            refund_text = refund_text[:990] + "\n… список сокращён"
        embed.add_field(name="Доступные рефанды", value=refund_text, inline=False)

        user_key = str(interaction.user.id)
        user_data = counting.get("users", {}).get(user_key, {"messages": 0, "refunds": 0})
        messages_until_refund = REFUND_THRESHOLD - (user_data.get("messages", 0) % REFUND_THRESHOLD)
        embed.set_footer(
            text=f"До следующего личного рефанда вам осталось сообщений: {messages_until_refund}."
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="counting_refund", description="Вернуть счёт (использует 1 рефанд)")
    async def counting_refund(self, interaction: discord.Interaction) -> None:
        async with DATA_LOCK:
            all_counting = load_counting()
            counting = all_counting.get(str(interaction.guild.id))
            if not counting:
                await interaction.response.send_message(
                    "❌ Считалочка не настроена на этом сервере.", ephemeral=True
                )
                return

            _normalise_counting_state(counting)
            user_key = str(interaction.user.id)
            last_break = counting.get("last_break")
            if not last_break:
                await interaction.response.send_message(
                    "❌ Нет недавних ошибок, которые можно отменить.", ephemeral=True
                )
                return

            break_time = discord.utils.parse_time(last_break["time"])
            if break_time is None or discord.utils.utcnow() - break_time > datetime.timedelta(minutes=5):
                await interaction.response.send_message(
                    "❌ Слишком много времени прошло с момента ошибки. Счёт уже не вернуть.",
                    ephemeral=True,
                )
                return

            user_data = counting.get("users", {}).get(user_key, {"messages": 0, "refunds": 0})
            if user_data.get("refunds", 0) < 1:
                await interaction.response.send_message(
                    f"❌ У вас нет рефандов. (Вы получаете рефанд за каждые {REFUND_THRESHOLD} сообщений в канале)",
                    ephemeral=True,
                )
                return

            user_data["refunds"] -= 1
            counting["users"][user_key] = user_data
            counting["current_count"] = last_break["broken_count"]
            counting["last_user_id"] = None
            # Рефанд возвращает только число. Милость остаётся исчерпанной:
            # права и попытка Чуда не восстанавливаются.
            counting["mistakes_remaining"] = 0
            counting["mistakes_max"] = MAX_MISTAKES
            counting["miracle_used"] = True
            counting["refund_retry_number"] = int(last_break["broken_count"])
            if counting["current_count"] < counting.get("high_score", 0):
                counting["on_record_streak"] = False
            counting["last_break"] = None

            if not save_json_file(COUNTING_FILE, all_counting):
                await interaction.response.send_message(
                    "❌ Не удалось сохранить восстановление счёта. Попробуйте ещё раз.",
                    ephemeral=True,
                )
                return

            next_number = last_break["broken_count"]
            remaining = counting["mistakes_remaining"]

        log.info(
            "[COUNTING] Рефанд использован: guild=%s user=%s restored_number=%s grace=%s/%s",
            interaction.guild.id,
            interaction.user.id,
            next_number,
            remaining,
            MAX_MISTAKES,
        )
        await interaction.response.send_message(
            f"✅ {interaction.user.mention} использовал рефанд! **Счёт восстановлен**.\n"
            f"Следующее число должно быть **{next_number}**.\n"
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Counting(bot))
