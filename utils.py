"""UI-хелперы, JSON-хранилище, общий обработчик ошибок."""
from __future__ import annotations

import json
import logging
import os
import random
import tempfile
from typing import Any

import discord
from discord import app_commands

from config import (
    COUNTS_FILE, COUNTING_FILE, EMBED_COLOR, EMBED_TITLE, EMPEROR_WORD,
    INITIAL_TEXT, PERCENT_TIERS, REWARDS_FILE, VOTES_FILE, TEXT_25, TEXT_50, TEXT_69,
    TEXT_75, VIP_25_IDS, VIP_50_IDS, VIP_69_IDS, VIP_75_IDS, VIP_IDS,
)

log = logging.getLogger(__name__)

# ---------- Текстовые / embed-хелперы ----------
def make_embed(description: str, *, title: str = EMBED_TITLE,
               color: discord.Color = EMBED_COLOR) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=color)

def load_votes() -> dict:
    """Загрузить состояние номинаций. При повреждении/отсутствии — пустой dict."""
    try:
        with open(VOTES_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        log.warning("Failed to read %s: %s", VOTES_FILE.name, exc)
        return {}
    return data if isinstance(data, dict) else {}

def animation_description(value: int) -> str:
    return f"{INITIAL_TEXT}\n🎲 **{value}**"

def final_description(value: int) -> str:
    return f"{INITIAL_TEXT}\n\n## 🎲 Вам выпало **{value}**"

def lowercase_first(text: str) -> str:
    stripped = text.strip()
    return stripped[:1].lower() + stripped[1:] if stripped else stripped

def mentions_emperor(action: str) -> bool:
    return EMPEROR_WORD in action.casefold()

def pick_percent_phrase(percent: int, action: str) -> str:
    for low, high, templates in PERCENT_TIERS:
        if low <= percent <= high:
            return random.choice(templates).format(percent=percent, action=action)
    return f"Вы на {percent}% {action}."

def resolve_percent_result(user_id: int, raw_action: str) -> tuple[int, str]:
    action = lowercase_first(raw_action)
    emperor = mentions_emperor(raw_action)

    if not emperor:
        percent = random.randint(0, 100)
        flavor = pick_percent_phrase(percent, action)
        return percent, f"{flavor}\n\n## Вы на {percent}% {action}!"

    if user_id in VIP_IDS:
        percent = 100
        return percent, f"## Император посмотрел в зеркало. Вы на 100% {action}! 👑"

    percent, templates = 0, None
    if user_id in VIP_25_IDS:
        percent, templates = 25, TEXT_25
    elif user_id in VIP_50_IDS:
        percent, templates = 50, TEXT_50
    elif user_id in VIP_69_IDS:
        percent, templates = 69, TEXT_69
    elif user_id in VIP_75_IDS:
        percent, templates = 75, TEXT_75

    if templates:
        text = random.choice(templates).format(action=action)
        return percent, f"## {text}"

    text = f"Смертный, не смей равнять себя с Императорами. Вы на 0% {action}."
    return 0, f"## {text}"

# ---------- JSON-хранилище ----------
def load_json_file(path, default: Any) -> Any:
    try:
        with path.open(encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return default
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        log.warning("Failed to read %s: %s", path.name, exc)
        return default
    return data if data is not None else default

def save_json_file(path, data: Any) -> bool:
    """Атомарно сохранить JSON, чтобы сбой записи не обнулил файл данных."""
    temp_path = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            temp_path = fh.name
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp_path, path)
        return True
    except (OSError, TypeError, ValueError) as exc:
        log.error("Failed to write %s: %s", path.name, exc)
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
        return False

def load_counts() -> dict[str, int]:
    raw = load_json_file(COUNTS_FILE, {})
    if not isinstance(raw, dict):
        return {}
    counts: dict[str, int] = {}
    for k, v in raw.items():
        try:
            counts[str(k)] = int(v)
        except (TypeError, ValueError):
            continue
    return counts

def load_rewards() -> list[dict[str, int]]:
    raw = load_json_file(REWARDS_FILE, [])
    if not isinstance(raw, list):
        return []
    rewards: list[dict[str, int]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            rewards.append({
                "channel_id": int(item["channel_id"]),
                "role_id": int(item["role_id"]),
                "required_messages": int(item["required_messages"]),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return rewards

def load_counting() -> dict:
    raw = load_json_file(COUNTING_FILE, {})
    return raw if isinstance(raw, dict) else {}

def find_rewards_for_channel(rewards: list[dict[str, int]], channel_id: int) -> list[dict[str, int]]:
    return [r for r in rewards if r["channel_id"] == channel_id]

# ---------- Общий обработчик ошибок слеш-команд ----------
async def handle_app_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    if isinstance(error, app_commands.CommandOnCooldown):
        text = f"Подождите ещё {error.retry_after:.1f} с. / Wait {error.retry_after:.1f}s."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(text, ephemeral=True)
            else:
                await interaction.response.send_message(text, ephemeral=True)
        except discord.HTTPException as exc:
            log.warning("Failed to send cooldown notice: %s", exc)
        return

    command_name = getattr(interaction.command, "qualified_name", None) or str(interaction.command)
    guild_id = interaction.guild.id if interaction.guild else None
    user_id = interaction.user.id if interaction.user else None
    log.exception(
        "[COMMAND] Ошибка slash-команды: command=%s guild=%s user=%s error=%s",
        command_name, guild_id, user_id, error,
    )
    try:
        notice = "Не удалось выполнить команду. / The command failed. Try again."
        if interaction.response.is_done():
            await interaction.followup.send(notice, ephemeral=True)
        else:
            await interaction.response.send_message(notice, ephemeral=True)
    except discord.HTTPException:
        pass