from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import sys
from pathlib import Path
from typing import Any
import datetime
import ast
import operator
import math
import re

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from rich.console import Console
from rich.logging import RichHandler
from rich.panel import Panel

# ==========================================
# НАСТРОЙКА ЛОГИРОВАНИЯ
# ==========================================
load_dotenv()

console = Console()

logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    datefmt="[%X]",
    handlers=[RichHandler(console=console, rich_tracebacks=True, markup=True)]
)

log = logging.getLogger("alafun-bot")

# ==========================================
# КОНСТАНТЫ И КОНФИГУРАЦИЯ
# ==========================================
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")

DICE_MIN = 1
DICE_MAX = 20
COLOR_ROLE_TOP_ID = 1415779488528203799
COLOR_ROLE_BOTTOM_ID = 1415779353345658971
ROLL_COUNT = 8
EDIT_INTERVAL_S = 0.2
USER_COOLDOWN_S = 5.0

INITIAL_TEXT = "Императоры кинули ваш кубик судьбы..."
EMBED_COLOR = discord.Color.from_rgb(88, 101, 242)
EMBED_TITLE = "🎲 Кубик судьбы"

VIP_IDS = frozenset({743045383764049962, 1217457275225112626})
VIP_25_IDS = frozenset({
    1247639212073812063, 706168663329210449, 1513269139194773504,
    604944158142103587, 632893088146260005, 825639032074928128,
    1410260842708074507, 825340887596007464, 838294142072651796,
    1346116223749980181, 790325676468076574, 507502716155854848,
    1067644373036175400, 1093596791716450354,
})
VIP_50_IDS = frozenset({
    1270988863661146112, 1267060866554003577, 1527223954677436529,
})
VIP_69_IDS = frozenset({
    974999269004148746,
})
VIP_75_IDS = frozenset({
    533690155932844032, 981370062663483433, 740904136895102999,
    1247210866387062835,
})

TEXT_25 = (
    "За вашей спиной расправились белые крылья. Вы Ангел и на 25% {action}! 🕊️",
    "Императоры узрели в вас искру истинного света. Вы Ангел и на 25% {action}!",
)
TEXT_50 = (
    "Вы — верный клинок в руках Императоров. Вы Примарх и на 50% {action}! ⚔️",
    "Императоры увидели в тебе своего сына... Рады тебя видеть, Примарх. Вы на 50% {action}.",
)
TEXT_69 = (
    "Ваши помыслы туманны, но Императорам это нравится. Вы на 69% {action}.",
)
TEXT_75 = (
    "Вы почти Импераподобны, Архангел. Императоры довольны вами. Вы на 75% {action}! 👑",
    "Вы — самый верный слуга Императоров, Архангел. Вы на 75% {action}.",
)
EMPEROR_WORD = "император"

DATA_DIR = Path(os.environ.get("DATA_DIR", "."))
DATA_DIR.mkdir(parents=True, exist_ok=True)

COUNTS_FILE = DATA_DIR / "counts.json"
REWARDS_FILE = DATA_DIR / "rewards.json"
COUNTING_FILE = DATA_DIR / "counting.json"
DATA_LOCK = asyncio.Lock()
HISTORY_SCAN_MAX = 5000
HISTORY_SCAN_DEFAULT = 1000
REFUND_THRESHOLD = 200
EMPEROR_CHANNEL_ID = 1268647175961972928
EMPEROR_GIF_PATH = "vapseto.gif"

PERCENT_TITLE = "🔮 Весы Императоров"
PERCENT_COLOR = discord.Color.purple()
PERCENT_INTRO = "Императоры изучают вашу душу"
PERCENT_DOT_FRAMES = (".", "..", "...")
PERCENT_DOT_CYCLES = 2
PERCENT_EDIT_INTERVAL_S = 0.4

PERCENT_TIERS: tuple[tuple[int, int, tuple[str, ...]], ...] = (
    (
        0, 0,
        (
            "Абсолютный ноль. Вы на 0% {action}.",
            "Императоры не нашли в вас этого. 0% {action}.",
        ),
    ),
    (
        1, 15,
        (
            "Искра есть, но она едва тлеет. Вы на {percent}% {action}.",
            "Императоры едва заметили это. Вы на {percent}% {action}.",
        ),
    ),
    (
        16, 35,
        (
            "Слабовато, но начало положено. Вы на {percent}% {action}.",
            "Императоры сомневаются, но дают вам шанс. {percent}% {action}.",
        ),
    ),
    (
        36, 50,
        ("Вы на верном пути, но до идеала далеко. Вы на {percent}% {action}.",),
    ),
    (
        51, 70,
        (
            "Императоры довольны вами. Вы на {percent}% {action}.",
            "Хороший результат! Вы на {percent}% {action}.",
        ),
    ),
    (
        71, 84,
        (
            "Впечатляюще! Вы на {percent}% {action}.",
            "Императоры наблюдают за вами с одобрением. {percent}% {action}.",
        ),
    ),
    (
        85, 99,
        (
            "Вы почти достигли совершенства. {percent}% {action}.",
            "Великолепно! Вы на {percent}% {action}.",
        ),
    ),
    (
        100, 100,
        ("Императоры узрели абсолютную истину! Вы на 100% {action}! 🎉",),
    ),
)

# ==========================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ (ТЕКСТ И UI)
# ==========================================
def make_embed(
    description: str,
    *,
    title: str = EMBED_TITLE,
    color: discord.Color = EMBED_COLOR,
) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=color)


def animation_description(value: int) -> str:
    return f"{INITIAL_TEXT}\n🎲 **{value}**"


def final_description(value: int) -> str:
    return f"{INITIAL_TEXT}\n\n## 🎲 Вам выпало **{value}**"


def lowercase_first(text: str) -> str:
    stripped = text.strip()
    if not stripped:
        return stripped
    return stripped[0].lower() + stripped[1:]


def mentions_emperor(action: str) -> bool:
    return EMPEROR_WORD in action.casefold()


def pick_percent_phrase(percent: int, action: str) -> str:
    for low, high, templates in PERCENT_TIERS:
        if low <= percent <= high:
            template = random.choice(templates)
            return template.format(percent=percent, action=action)
    return f"Вы на {percent}% {action}."


def resolve_percent_result(user_id: int, raw_action: str) -> tuple[int, str]:
    action = lowercase_first(raw_action)
    emperor = mentions_emperor(raw_action)

    if not emperor:
        percent = random.randint(0, 100)
        flavor = pick_percent_phrase(percent, action)
        heading = f"## Вы на {percent}% {action}!"
        return percent, f"{flavor}\n\n{heading}"

    if user_id in VIP_IDS:
        percent = 100
        text = f"Император посмотрел в зеркало. Вы на 100% {action}! 👑"
        return percent, f"## {text}"

    percent = 0
    templates = None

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

# ==========================================
# МАТЕМАТИЧЕСКИЙ ДВИЖОК (СЧИТАЛОЧКИ)
# ==========================================
ALLOWED_OPERATORS = {
    ast.Add: operator.add, 
    ast.Sub: operator.sub, 
    ast.Mult: operator.mul,
    ast.Div: operator.truediv, 
    ast.FloorDiv: operator.floordiv, 
    ast.Mod: operator.mod,
    ast.Pow: operator.pow, 
    ast.USub: operator.neg, 
    ast.UAdd: operator.pos,
}

def safe_log(x: float, base: float) -> int:
    if base <= 0 or base == 1 or x <= 0:
        raise ValueError("Invalid log arguments")
    
    res = math.log(x, base)
    return round(res) 

ALLOWED_FUNCTIONS = {
    'sqrt': math.sqrt,
    'factorial': math.factorial,
    'log': safe_log,
}

def evaluate_expression(expr: str) -> int | None:
    expr = expr.replace("²", "**2")
    expr = expr.replace("^", "**")
    expr = re.sub(r'(\d+)!', r'factorial(\1)', expr)
    
    if len(expr) > 100:
        return None
        
    try:
        node = ast.parse(expr, mode='eval')
    except SyntaxError:
        return None

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        elif isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float)):
                return node.value
            raise ValueError("Invalid constant")
        elif isinstance(node, ast.BinOp):
            left = _eval(node.left)
            right = _eval(node.right)
            op_type = type(node.op)
            if op_type not in ALLOWED_OPERATORS:
                raise ValueError("Invalid operator")
            if op_type == ast.Pow and (abs(right) > 100 or abs(left) > 10000):
                raise ValueError("Number too large")
            return ALLOWED_OPERATORS[op_type](left, right)
        elif isinstance(node, ast.UnaryOp):
            operand = _eval(node.operand)
            op_type = type(node.op)
            if op_type not in ALLOWED_OPERATORS:
                raise ValueError("Invalid unary operator")
            return ALLOWED_OPERATORS[op_type](operand)
        elif isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise ValueError("Invalid function call")
            func_name = node.func.id
            
            if func_name not in ALLOWED_FUNCTIONS:
                raise ValueError("Function not allowed")
                
            args = [_eval(arg) for arg in node.args]
            
            if func_name == 'factorial' and (args[0] < 0 or args[0] > 50):
                raise ValueError("Invalid factorial argument")
                
            if func_name == 'log' and len(args) != 2:
                raise ValueError("Log requires exactly 2 arguments")
                
            return ALLOWED_FUNCTIONS[func_name](*args)
        else:
            raise ValueError("Invalid node")

    try:
        result = _eval(node)
        if isinstance(result, float):
            if result.is_integer():
                return int(result)
            else:
                return None
        elif isinstance(result, int):
            return result
        return None
    except Exception:
        return None

# ==========================================
# РАБОТА С ФАЙЛАМИ (JSON)
# ==========================================
def load_json_file(path: Path, default: Any) -> Any:
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return default
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        log.warning("Failed to read %s: %s", path.name, exc)
        return default
    return data if data is not None else default


def save_json_file(path: Path, data: Any) -> bool:
    try:
        with path.open("w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        return True
    except OSError as exc:
        log.error("Failed to write %s: %s", path.name, exc)
        return False


def load_counts() -> dict[str, int]:
    raw = load_json_file(COUNTS_FILE, {})
    if not isinstance(raw, dict):
        log.warning("counts.json is not an object; resetting to empty")
        return {}
    counts: dict[str, int] = {}
    for key, value in raw.items():
        try:
            counts[str(key)] = int(value)
        except (TypeError, ValueError):
            continue
    return counts


def load_rewards() -> list[dict[str, int]]:
    raw = load_json_file(REWARDS_FILE, [])
    if not isinstance(raw, list):
        log.warning("rewards.json is not a list; resetting to empty")
        return []
    rewards: list[dict[str, int]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            rewards.append(
                {
                    "channel_id": int(item["channel_id"]),
                    "role_id": int(item["role_id"]),
                    "required_messages": int(item["required_messages"]),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    return rewards


def load_counting() -> dict:
    raw = load_json_file(COUNTING_FILE, {})
    if not isinstance(raw, dict):
        return {}
    return raw


def find_rewards_for_channel(
    rewards: list[dict[str, int]], channel_id: int
) -> list[dict[str, int]]:
    return [reward for reward in rewards if reward["channel_id"] == channel_id]

# ==========================================
# UI ЭЛЕМЕНТЫ (КНОПКИ)
# ==========================================
class ColorRoleCleanupView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Очистить", 
        style=discord.ButtonStyle.primary, 
        custom_id="cleanup_color_roles_btn", 
        emoji="🧹"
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
            role for role in interaction.user.roles
            if bottom_role.position < role.position < top_role.position
        ]

        if not roles_to_remove:
            await interaction.response.send_message("У вас нет цветовых ролей для удаления.", ephemeral=True)
            return

        confirm_view = discord.ui.View(timeout=60)
        
        async def confirm_callback(confirm_interaction: discord.Interaction):
            await confirm_interaction.response.defer(ephemeral=True)
            
            for i in range(0, len(roles_to_remove), 10):
                chunk = roles_to_remove[i:i+10]
                try:
                    await interaction.user.remove_roles(*chunk)
                    await asyncio.sleep(1.0)
                except discord.HTTPException as exc:
                    log.warning("Failed to remove some roles: %s", exc)
                    await confirm_interaction.followup.send("Произошла ошибка при удалении некоторых ролей.", ephemeral=True)
                    return

            await confirm_interaction.followup.send(f"Успешно удалено {len(roles_to_remove)} цветовых ролей!", ephemeral=True)

        async def cancel_callback(cancel_interaction: discord.Interaction):
            await cancel_interaction.response.send_message("Удаление ролей отменено.", ephemeral=True)

        confirm_button = discord.ui.Button(label="Да, удалить", style=discord.ButtonStyle.danger, emoji="🗑️")
        confirm_button.callback = confirm_callback
        
        cancel_button = discord.ui.Button(label="Отмена", style=discord.ButtonStyle.secondary)
        cancel_button.callback = cancel_callback

        confirm_view.add_item(confirm_button)
        confirm_view.add_item(cancel_button)

        await interaction.response.send_message(
            f"Вы уверены, что хотите удалить **{len(roles_to_remove)}** цветовых ролей? Это действие нельзя отменить.",
            view=confirm_view,
            ephemeral=True
        )

# ==========================================
# ИНИЦИАЛИЗАЦИЯ БОТА
# ==========================================
class AlaFunBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)

    async def setup_hook(self) -> None:
        self.add_view(ColorRoleCleanupView())
        synced = await self.tree.sync()
        log.info("Synced %s global app command(s)", len(synced))


bot = AlaFunBot()

# ==========================================
# СОБЫТИЯ
# ==========================================
@bot.event
async def on_ready() -> None:
    user = bot.user
    console.print(Panel.fit(
        f"[bold green]Успешный вход![/bold green]\n"
        f"Аккаунт: [cyan]{user}[/cyan] (ID: {user.id if user else '?'})",
        title="[bold green]✅ AlaFun онлайн[/bold green]",
        border_style="green"
    ))


@bot.event
async def on_message(message: discord.Message) -> None:
    if message.author.bot or message.guild is None:
        return
    
    if message.channel.id == EMPEROR_CHANNEL_ID:
        if "слава императору" in message.content.lower():
            try:
                file = discord.File(EMPEROR_GIF_PATH)
                await message.channel.send(file=file)
                
                await asyncio.sleep(0.5) 
                
                await message.channel.send("Правильнее будет Императорам")
            except FileNotFoundError:
                log.error(f"Файл {EMPEROR_GIF_PATH} не найден в папке с ботом!")
            except discord.HTTPException as exc:
                log.warning("Не удалось отправить пасхалку: %s", exc)
            return
        
    async with DATA_LOCK:
        all_counting = load_counting()
        guild_key = str(message.guild.id)
        counting = all_counting.get(guild_key)
        
        if counting and counting.get("channel_id") == message.channel.id:
            content = message.content.strip()
            user_key = str(message.author.id)
            
            if "users" not in counting:
                counting["users"] = {}
            if user_key not in counting["users"]:
                counting["users"][user_key] = {"messages": 0, "refunds": 0}
            counting["users"][user_key]["messages"] += 1
            
            if counting["users"][user_key]["messages"] % REFUND_THRESHOLD == 0:
                counting["users"][user_key]["refunds"] += 1
                save_json_file(COUNTING_FILE, all_counting)
                await message.reply(f"🎁 {message.author.mention} написал {REFUND_THRESHOLD} сообщений в этом канале и получает **1 рефанд счёта**! (Используйте `/counting_refund` при ошибке).")
            
            first_word = content.split()[0] if content else ""
            
            number = None
            math_expr = None
            
            if first_word.isdigit():
                number = int(first_word)
            else:
                evaluated = evaluate_expression(first_word)
                if evaluated is not None:
                    number = evaluated
                    math_expr = first_word
            
            if number is not None:
                expected = counting.get("current_count", 1)
                last_user = counting.get("last_user_id")
                
                if message.author.id == last_user:
                    await message.add_reaction("❌")
                    await message.reply(f"**{message.author.mention}**, нельзя писать дважды подряд! Счёт сброшен. Следующее число — **1**.")
                    
                    counting["last_break"] = {
                        "broken_count": expected, 
                        "time": discord.utils.utcnow().isoformat(), 
                        "user_id": message.author.id
                    }
                    counting["current_count"] = 1
                    counting["last_user_id"] = None
                    counting["on_record_streak"] = False
                    save_json_file(COUNTING_FILE, all_counting)
                    
                elif number == expected:
                    counting["current_count"] += 1
                    counting["last_user_id"] = message.author.id

                    is_new_record = False
                    if counting["current_count"] > counting["high_score"]:
                        is_new_record = True
                        if not counting.get("on_record_streak", False):
                            if counting["high_score"] > 0: 
                                await message.reply("🏆 **Новый рекорд счёта сервера!**")
                            counting["on_record_streak"] = True
                        counting["high_score"] = counting["current_count"]
                    else:
                        counting["on_record_streak"] = False

                    save_json_file(COUNTING_FILE, all_counting)
                    await message.add_reaction("☑️" if is_new_record else "✅")
                    
                    if math_expr:
                        await message.reply(f"**{math_expr} = {number}**\nСледующее число — **{counting['current_count']}**.")
                    
                else:
                    await message.add_reaction("❌")
                    if math_expr:
                        await message.reply(f"**{message.author.mention}** испортил счёт на **{expected}** (введено `{math_expr}` = {number})! Следующее число — **1**.")
                    else:
                        await message.reply(f"**{message.author.mention}** испортил счёт на **{expected}**! Следующее число — **1**.")
                    
                    counting["last_break"] = {
                        "broken_count": expected, 
                        "time": discord.utils.utcnow().isoformat(), 
                        "user_id": message.author.id
                    }
                    counting["current_count"] = 1
                    counting["last_user_id"] = None
                    counting["on_record_streak"] = False
                    save_json_file(COUNTING_FILE, all_counting)

    try:
        async with DATA_LOCK:
            rewards = load_rewards()
            channel_rewards = find_rewards_for_channel(rewards, message.channel.id)
            
            if channel_rewards:
                counts = load_counts()
                user_key = str(message.author.id)
                new_count = counts.get(user_key, 0) + 1
                counts[user_key] = new_count
                save_json_file(COUNTS_FILE, counts)

        for reward in channel_rewards:
            if new_count != reward["required_messages"]:
                continue

            role = message.guild.get_role(reward["role_id"])
            if role is None:
                log.warning(
                    "Reward role %s not found in guild %s",
                    reward["role_id"],
                    message.guild.id,
                )
                continue

            if not isinstance(message.author, discord.Member):
                continue

            if role in message.author.roles:
                continue

            try:
                await message.author.add_roles(
                    role, reason=f"Награда за {new_count} сообщений"
                )
            except discord.Forbidden as exc:
                log.warning(
                    "Нет прав выдать роль %s пользователю %s: %s",
                    role.id,
                    message.author.id,
                    exc,
                )
            except discord.HTTPException as exc:
                log.warning("Не удалось выдать роль %s: %s", role.id, exc)
    finally:
        await bot.process_commands(message)

# ==========================================
# КОМАНДЫ: РАЗВЛЕЧЕНИЯ (D20 И ПРОЦЕНТЫ)
# ==========================================
@bot.tree.command(
    name="d20",
    description="Кинуть кубик судьбы (1-20)",
)
@app_commands.checks.cooldown(1, USER_COOLDOWN_S)
async def d20(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(embed=make_embed(INITIAL_TEXT))
    message = await interaction.original_response()

    for i in range(ROLL_COUNT):
        is_final = i == ROLL_COUNT - 1

        if is_final:
            final_number = random.randint(DICE_MIN, DICE_MAX)
            description = final_description(final_number)
        else:
            value = random.randint(DICE_MIN, DICE_MAX)
            description = animation_description(value)

        try:
            await message.edit(content=None, embed=make_embed(description))
        except discord.HTTPException as exc:
            log.warning("Failed to edit roll animation: %s", exc)
            await asyncio.sleep(0.5)

        if not is_final:
            await asyncio.sleep(EDIT_INTERVAL_S)

    final_embed = make_embed(final_description(final_number))
    try:
        await message.edit(content=None, embed=final_embed)
    except discord.HTTPException as exc:
        log.warning("Сбой при отправке финала d20: %s", exc)
        await asyncio.sleep(1.0)
        try:
            await message.edit(content=None, embed=final_embed)
        except discord.HTTPException:
            await interaction.followup.send(embed=final_embed)


@bot.tree.command(
    name="percent",
    description="Насколько процентов я...",
)
@app_commands.describe(действие="Текст, который пойдет после 'Насколько процентов я...'")
@app_commands.checks.cooldown(1, USER_COOLDOWN_S)
async def percent(interaction: discord.Interaction, действие: str) -> None:
    _percent, result_description = resolve_percent_result(
        interaction.user.id,
        действие,
    )

    await interaction.response.send_message(
        embed=make_embed(
            f"{PERCENT_INTRO}.",
            title=PERCENT_TITLE,
            color=PERCENT_COLOR,
        )
    )
    message = await interaction.original_response()

    frames = PERCENT_DOT_FRAMES * PERCENT_DOT_CYCLES
    for index, dots in enumerate(frames):
        if index == len(frames) - 1:
            break
            
        try:
            await message.edit(
                content=None,
                embed=make_embed(
                    f"{PERCENT_INTRO}{dots}",
                    title=PERCENT_TITLE,
                    color=PERCENT_COLOR,
                ),
            )
        except discord.HTTPException as exc:
            log.warning("Сбой анимации: %s", exc)
            await asyncio.sleep(1.0)

        await asyncio.sleep(0.5)

    final_embed = make_embed(result_description, title=PERCENT_TITLE, color=PERCENT_COLOR)
    try:
        await message.edit(content=None, embed=final_embed)
    except discord.HTTPException as exc:
        log.warning("Сбой при отправке финала: %s", exc)
        await asyncio.sleep(1.0)
        try:
            await message.edit(content=None, embed=final_embed)
        except discord.HTTPException:
            await interaction.followup.send(embed=final_embed)


# ==========================================
# КОМАНДЫ: НАГРАДЫ И РОЛИ
# ==========================================
@bot.tree.command(name="setup_cleanup", description="Отправить сообщение с кнопкой очистки ролей")
@app_commands.default_permissions(administrator=True)
async def setup_cleanup(interaction: discord.Interaction) -> None:
    embed = discord.Embed(
        title="Очистка цветовых ролей",
        description="Нажмите на кнопку ниже, чтобы удалить все цветовые роли.",
        color=discord.Color.blue()
    )
    await interaction.response.send_message(embed=embed, view=ColorRoleCleanupView())


@bot.tree.command(name="reward_add", description="Добавить или обновить награду за сообщения")
@app_commands.describe(
    channel="Канал, в котором считаются сообщения",
    role="Роль, которая выдаётся за достижение порога",
    messages="Сколько сообщений нужно набрать",
)
@app_commands.default_permissions(administrator=True)
async def reward_add(
    interaction: discord.Interaction,
    channel: discord.TextChannel,
    role: discord.Role,
    messages: int,
) -> None:
    if messages < 1:
        await interaction.response.send_message(
            "Число сообщений должно быть не меньше 1.",
            ephemeral=True,
        )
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
            rewards.append(
                {
                    "channel_id": channel.id,
                    "role_id": role.id,
                    "required_messages": messages,
                }
            )

        saved = save_json_file(REWARDS_FILE, rewards)

    if not saved:
        await interaction.response.send_message(
            "Не удалось сохранить rewards.json.",
            ephemeral=True,
        )
        return

    action = "обновлена" if overwritten else "добавлена"
    await interaction.response.send_message(
        f"Награда {action}: канал {channel.mention}, роль {role.mention}, "
        f"сообщений: **{messages}**.",
        ephemeral=True,
    )


@bot.tree.command(name="reward_list", description="Показать все награды за сообщения")
@app_commands.default_permissions(administrator=True)
async def reward_list(interaction: discord.Interaction) -> None:
    async with DATA_LOCK:
        rewards = load_rewards()

    if not rewards:
        await interaction.response.send_message(
            "Награды ещё не настроены.",
            ephemeral=True,
        )
        return

    guild = interaction.guild
    lines: list[str] = []
    for item in rewards:
        channel = guild.get_channel(item["channel_id"]) if guild else None
        role = guild.get_role(item["role_id"]) if guild else None
        channel_label = f"#{channel.name}" if channel else f"#{item['channel_id']}"
        role_label = f"@{role.name}" if role else f"@{item['role_id']}"
        lines.append(
            f"Канал: {channel_label}, Роль: {role_label}, "
            f"Сообщений: {item['required_messages']}"
        )

    await interaction.response.send_message("\n".join(lines), ephemeral=True)


@bot.tree.command(name="reward_remove", description="Удалить награду за сообщения в канале")
@app_commands.describe(
    channel="Канал, настройку которого нужно удалить",
    role="Роль (если не указана — удалятся ВСЕ награды этого канала)",
)
@app_commands.default_permissions(administrator=True)
async def reward_remove(
    interaction: discord.Interaction,
    channel: discord.TextChannel,
    role: discord.Role | None = None,
) -> None:
    async with DATA_LOCK:
        rewards = load_rewards()

        if role is None:
            remaining = [item for item in rewards if item["channel_id"] != channel.id]
        else:
            remaining = [
                item for item in rewards
                if not (item["channel_id"] == channel.id and item["role_id"] == role.id)
            ]

        if len(remaining) == len(rewards):
            await interaction.response.send_message(
                "Награда не найдена.",
                ephemeral=True,
            )
            return

        saved = save_json_file(REWARDS_FILE, remaining)

    if not saved:
        await interaction.response.send_message(
            "Не удалось сохранить rewards.json.",
            ephemeral=True,
        )
        return

    if role is None:
        await interaction.response.send_message(
            f"Все награды канала {channel.mention} удалены.",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            f"Награда для канала {channel.mention} и роли {role.mention} удалена.",
            ephemeral=True,
        )


@bot.tree.command(name="count_stats", description="Статистика сообщений в отслеживаемых каналах")
@app_commands.describe(user="Участник (если не указан — сумма по всем)")
@app_commands.default_permissions(administrator=True)
async def count_stats(
    interaction: discord.Interaction,
    user: discord.Member | None = None,
) -> None:
    async with DATA_LOCK:
        counts = load_counts()

    if user is None:
        total = sum(counts.values())
        await interaction.response.send_message(
            f"Всего сообщений в отслеживаемых каналах: **{total}**.",
            ephemeral=True,
        )
        return

    total = counts.get(str(user.id), 0)
    await interaction.response.send_message(
        f"У {user.mention} **{total}** сообщений в отслеживаемых каналах.",
        ephemeral=True,
    )


@bot.tree.command(
    name="count_history",
    description="Просканировать историю канала и добавить сообщения в статистику",
)
@app_commands.describe(
    channel="Канал, историю которого нужно просканировать",
    limit="Сколько сообщений просмотреть (по умолчанию 1000, максимум 5000)",
)
@app_commands.default_permissions(administrator=True)
async def count_history(
    interaction: discord.Interaction,
    channel: discord.TextChannel,
    limit: int = HISTORY_SCAN_DEFAULT,
) -> None:
    scan_limit = min(max(limit, 1), HISTORY_SCAN_MAX)

    try:
        async with DATA_LOCK:
            rewards = load_rewards()
    except Exception as exc:
        log.warning("Failed to load rewards.json for history scan: %s", exc)
        await interaction.response.send_message(
            "Не удалось прочитать rewards.json.",
            ephemeral=True,
        )
        return

    if not find_rewards_for_channel(rewards, channel.id):
        await interaction.response.send_message(
            f"Канал {channel.mention} не в списке отслеживания.",
            ephemeral=True,
        )
        return

    await interaction.response.send_message(
        "Начинаю сканирование истории... Это может занять некоторое время.",
        ephemeral=True,
    )

    new_counts: dict[str, int] = {}
    try:
        async for message in channel.history(limit=scan_limit):
            if message.author.bot:
                continue
            user_key = str(message.author.id)
            new_counts[user_key] = new_counts.get(user_key, 0) + 1
    except discord.Forbidden:
        await interaction.followup.send(
            f"Нет прав на чтение истории сообщений в канале {channel.mention}.",
            ephemeral=True,
        )
        return
    except discord.HTTPException as exc:
        log.warning("History scan failed in #%s: %s", channel.id, exc)
        await interaction.followup.send(
            "Не удалось просканировать историю канала.",
            ephemeral=True,
        )
        return

    try:
        async with DATA_LOCK:
            counts = load_counts()
            for user_key, extra in new_counts.items():
                counts[user_key] = counts.get(user_key, 0) + extra
            saved = save_json_file(COUNTS_FILE, counts)
    except Exception as exc:
        log.warning("Failed to update counts.json after history scan: %s", exc)
        await interaction.followup.send(
            "Не удалось сохранить counts.json.",
            ephemeral=True,
        )
        return

    if not saved:
        await interaction.followup.send(
            "Не удалось сохранить counts.json.",
            ephemeral=True,
        )
        return

    await interaction.followup.send(
        f"Сканирование завершено! Обработано {scan_limit} сообщений. Статистика обновлена.",
        ephemeral=True,
    )


# ==========================================
# КОМАНДЫ: СЧИТАЛОЧКА
# ==========================================
@bot.tree.command(name="counting_setup", description="Настроить канал для считалочки")
@app_commands.describe(channel="Канал, в котором будет идти игра")
@app_commands.default_permissions(administrator=True)
async def counting_setup(interaction: discord.Interaction, channel: discord.TextChannel) -> None:
    async with DATA_LOCK:
        all_counting = load_counting()
        guild_key = str(interaction.guild.id)
        
        all_counting[guild_key] = {
            "channel_id": channel.id,
            "current_count": 1,
            "last_user_id": None,
            "high_score": 0,
            "users": {},
            "last_break": None,
            "on_record_streak": False
        }
        save_json_file(COUNTING_FILE, all_counting)
    
    await interaction.response.send_message(
        f"✅ Считалочка настроена на канал {channel.mention}!\n"
        f"Начинайте с числа **1**. Нельзя писать одному человеку дважды подряд!",
        ephemeral=True
    )


@bot.tree.command(name="counting_reset", description="Сбросить текущий счёт в считалочке")
@app_commands.default_permissions(administrator=True)
async def counting_reset(interaction: discord.Interaction) -> None:
    async with DATA_LOCK:
        all_counting = load_counting()
        guild_key = str(interaction.guild.id)
        counting = all_counting.get(guild_key)
        
        if not counting:
            await interaction.response.send_message("❌ Считалочка не настроена на этом сервере.", ephemeral=True)
            return
            
        counting["current_count"] = 1
        counting["last_user_id"] = None
        counting["last_break"] = None
        counting["on_record_streak"] = False
        save_json_file(COUNTING_FILE, all_counting)
    
    await interaction.response.send_message("🔄 Счёт сброшен. Следующее число — **1**.", ephemeral=True)


@bot.tree.command(name="counting_stats", description="Статистика считалочки")
async def counting_stats(interaction: discord.Interaction) -> None:
    async with DATA_LOCK:
        all_counting = load_counting()
        guild_key = str(interaction.guild.id)
        counting = all_counting.get(guild_key)
    
    if not counting:
        await interaction.response.send_message("Считалочка ещё не настроена на этом сервере.", ephemeral=True)
        return
        
    embed = discord.Embed(title="🔢 Статистика считалочки", color=discord.Color.green())
    embed.add_field(name="Текущий счёт", value=f"**{counting['current_count']}**", inline=False)
    embed.add_field(name="Рекорд сервера", value=f"**{counting['high_score']}**", inline=False)
    
    refund_list = []
    for user_id, data in counting.get("users", {}).items():
        if data.get("refunds", 0) > 0:
            member = interaction.guild.get_member(int(user_id))
            if member:
                refund_list.append(f"{member.mention}: {data['refunds']} шт.")
            else:
                refund_list.append(f"<@{user_id}>: {data['refunds']} шт.")
    
    if refund_list:
        embed.add_field(name="Доступные рефанды", value="\n".join(refund_list), inline=False)
    else:
        embed.add_field(name="Доступные рефанды", value="Ни у кого нет рефандов", inline=False)
        
    user_key = str(interaction.user.id)
    user_data = counting.get("users", {}).get(user_key, {"messages": 0, "refunds": 0})
    user_messages = user_data.get("messages", 0)
    
    threshold = globals().get("REFUND_THRESHOLD", 200) 
    remaining = threshold - (user_messages % threshold)
    
    embed.set_footer(text=f"Чтобы получить рефанд, напишите {threshold} чисел. Вам осталось ещё {remaining}.")
        
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="counting_refund", description="Вернуть счёт (использует 1 рефанд)")
async def counting_refund(interaction: discord.Interaction) -> None:
    async with DATA_LOCK:
        all_counting = load_counting()
        guild_key = str(interaction.guild.id)
        counting = all_counting.get(guild_key)
        
        if not counting:
            await interaction.response.send_message("❌ Считалочка не настроена на этом сервере.", ephemeral=True)
            return

        user_key = str(interaction.user.id)
        last_break = counting.get("last_break")
        if not last_break:
            await interaction.response.send_message("❌ Нет недавних ошибок, которые можно отменить.", ephemeral=True)
            return
            
        break_time = discord.utils.parse_time(last_break["time"])
        if discord.utils.utcnow() - break_time > datetime.timedelta(minutes=5):
            await interaction.response.send_message("❌ Слишком много времени прошло с момента ошибки. Счёт уже не вернуть.", ephemeral=True)
            return
            
        user_data = counting.get("users", {}).get(user_key, {"messages": 0, "refunds": 0})
        if user_data.get("refunds", 0) < 1:
            await interaction.response.send_message(f"❌ У вас нет рефандов. (Вы получаете рефанд за каждые {REFUND_THRESHOLD} сообщений в канале)", ephemeral=True)
            return
            
        user_data["refunds"] -= 1
        counting["users"][user_key] = user_data
        
        counting["current_count"] = last_break["broken_count"]
        counting["last_user_id"] = None
        if counting["current_count"] < counting["high_score"]:
            counting["on_record_streak"] = False
        counting["last_break"] = None 
        save_json_file(COUNTING_FILE, all_counting)
        
    await interaction.response.send_message(
        f"✅ {interaction.user.mention} использовал рефанд! **Счёт восстановлен**.\n"
        f"Следующее число должно быть **{last_break['broken_count']}**."
    )


@bot.tree.command(name="counting_give_refund", description="Выдать рефанды пользователю (Админ)")
@app_commands.describe(
    user="Пользователь, которому нужно выдать рефанды",
    amount="Количество рефандов (по умолчанию 1)"
)
@app_commands.default_permissions(administrator=True)
async def counting_give_refund(
    interaction: discord.Interaction,
    user: discord.Member,
    amount: int = 1,
) -> None:
    if amount < 1:
        await interaction.response.send_message("Количество рефандов должно быть не меньше 1.", ephemeral=True)
        return

    async with DATA_LOCK:
        all_counting = load_counting()
        guild_key = str(interaction.guild.id)
        counting = all_counting.get(guild_key)
        
        if not counting:
            await interaction.response.send_message("❌ Считалочка не настроена на этом сервере.", ephemeral=True)
            return

        user_key = str(user.id)
        if "users" not in counting:
            counting["users"] = {}
        if user_key not in counting["users"]:
            counting["users"][user_key] = {"messages": 0, "refunds": 0}
            
        counting["users"][user_key]["refunds"] += amount
        save_json_file(COUNTING_FILE, all_counting)
        
    await interaction.response.send_message(
        f"✅ {user.mention} успешно выдано **{amount}** рефанд(ов) счёта!", 
        ephemeral=True
    )


@bot.tree.command(name="counting_remove", description="Удалить канал из отслеживания и стереть статистику этого сервера")
@app_commands.default_permissions(administrator=True)
async def counting_remove(interaction: discord.Interaction) -> None:
    await interaction.response.send_message("⏳ Удаляю данные считалочки...", ephemeral=True)

    async with DATA_LOCK:
        all_counting = load_counting()
        guild_key = str(interaction.guild.id)
        
        if guild_key in all_counting:
            del all_counting[guild_key]
            save_json_file(COUNTING_FILE, all_counting)
            await interaction.edit_original_response(content="✅ Считалочка на этом сервере удалена, а статистика стёрта.")
        else:
            await interaction.edit_original_response(content="❌ На этом сервере считалочка и так не была настроена.")


# ==========================================
# ОБРАБОТКА ОШИБОК И ЗАПУСК
# ==========================================
async def handle_app_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    if isinstance(error, app_commands.CommandOnCooldown):
        text = (
            f"Подождите ещё {error.retry_after:.1f} с. "
            f"/ Wait {error.retry_after:.1f}s."
        )
        try:
            if interaction.response.is_done():
                await interaction.followup.send(text, ephemeral=True)
            else:
                await interaction.response.send_message(text, ephemeral=True)
        except discord.HTTPException as exc:
            log.warning("Failed to send cooldown notice: %s", exc)
        return

    log.exception("Unhandled error in /%s: %s", interaction.command, error)
    try:
        notice = "Не удалось выполнить команду. / The command failed. Try again."
        if interaction.response.is_done():
            await interaction.followup.send(notice, ephemeral=True)
        else:
            await interaction.response.send_message(notice, ephemeral=True)
    except discord.HTTPException:
        pass


d20.error(handle_app_command_error)
percent.error(handle_app_command_error)
reward_add.error(handle_app_command_error)
reward_list.error(handle_app_command_error)
reward_remove.error(handle_app_command_error)
count_stats.error(handle_app_command_error)
count_history.error(handle_app_command_error)
counting_setup.error(handle_app_command_error)
counting_reset.error(handle_app_command_error)
counting_stats.error(handle_app_command_error)
counting_refund.error(handle_app_command_error)
counting_give_refund.error(handle_app_command_error)
counting_remove.error(handle_app_command_error)


def main() -> None:
    if not DISCORD_TOKEN:
        log.error("DISCORD_TOKEN is not set. Copy .env.example to .env and add your bot token.")
        sys.exit(1)
        
    console.print(Panel.fit(
        "[bold green]Бот AlaFun запускается...[/bold green]\n"
        "[dim]Императоры наблюдают за вами[/dim]",
        title="[bold yellow]⚙️ Инициализация[/bold yellow]",
        border_style="blue"
    ))
    
    bot.run(DISCORD_TOKEN)


if __name__ == "__main__":
    main()