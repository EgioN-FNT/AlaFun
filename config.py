"""Константы, пути и общие объекты."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import discord
from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_BOT_TOKEN") or os.getenv("DISCORD_TOKEN")

# --- Кубик ---
DICE_MIN = 1
DICE_MAX = 20
ROLL_COUNT = 8
EDIT_INTERVAL_S = 0.2
USER_COOLDOWN_S = 5.0

INITIAL_TEXT = "Императоры кинули ваш кубик судьбы..."
EMBED_COLOR = discord.Color.from_rgb(88, 101, 242)
EMBED_TITLE = "🎲 Кубик судьбы"

# --- Цветовые роли ---
COLOR_ROLE_TOP_ID = 1415779488528203799
COLOR_ROLE_BOTTOM_ID = 1415779353345658971

# --- VIP ---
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
VIP_69_IDS = frozenset({974999269004148746})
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
TEXT_69 = ("Ваши помыслы туманны, но Императорам это нравится. Вы на 69% {action}.",)
TEXT_75 = (
    "Вы почти Импераподобны, Архангел. Императоры довольны вами. Вы на 75% {action}! 👑",
    "Вы — самый верный слуга Императоров, Архангел. Вы на 75% {action}.",
)
EMPEROR_WORD = "император"

# --- Файлы данных ---
DATA_DIR = Path(os.environ.get("DATA_DIR", "."))
DATA_DIR.mkdir(parents=True, exist_ok=True)

COUNTS_FILE = DATA_DIR / "counts.json"
REWARDS_FILE = DATA_DIR / "rewards.json"
COUNTING_FILE = DATA_DIR / "counting.json"

DATA_LOCK = asyncio.Lock()

HISTORY_SCAN_MAX = 5000
HISTORY_SCAN_DEFAULT = 1000
REFUND_THRESHOLD = 500

# --- Пасхалка ---
EMPEROR_CHANNEL_ID = 1268647175961972928
EMPEROR_GIF_PATH = "vapseto.gif"
FNT_GIF_PATH = "vo_imya_fnt.gif"  

# --- Проценты ---
PERCENT_TITLE = "🔮 Весы Императоров"
PERCENT_COLOR = discord.Color.purple()
PERCENT_INTRO = "Императоры изучают вашу душу"
PERCENT_DOT_FRAMES = (".", "..", "...")
PERCENT_DOT_CYCLES = 2
PERCENT_EDIT_INTERVAL_S = 0.4

PERCENT_TIERS: tuple[tuple[int, int, tuple[str, ...]], ...] = (
    (0, 0, (
        "Абсолютный ноль. Вы на 0% {action}.",
        "Императоры не нашли в вас этого. 0% {action}.",
    )),
    (1, 15, (
        "Искра есть, но она едва тлеет. Вы на {percent}% {action}.",
        "Императоры едва заметили это. Вы на {percent}% {action}.",
    )),
    (16, 35, (
        "Слабовато, но начало положено. Вы на {percent}% {action}.",
        "Императоры сомневаются, но дают вам шанс. {percent}% {action}.",
    )),
    (36, 50, ("Вы на верном пути, но до идеала далеко. Вы на {percent}% {action}.",)),
    (51, 70, (
        "Императоры довольны вами. Вы на {percent}% {action}.",
        "Хороший результат! Вы на {percent}% {action}.",
    )),
    (71, 84, (
        "Впечатляюще! Вы на {percent}% {action}.",
        "Императоры наблюдают за вами с одобрением. {percent}% {action}.",
    )),
    (85, 99, (
        "Вы почти достигли совершенства. {percent}% {action}.",
        "Великолепно! Вы на {percent}% {action}.",
    )),
    (100, 100, ("Императоры узрели абсолютную истину! Вы на 100% {action}! 🎉",)),
)


VOTES_FILE = DATA_DIR / "votes.json"
NOMINATION_BG_PATH = "assets/nominations/bg.png"
NOMINATION_FONT_PATH: str | None = None 
NOMINATION_MAX_PARTICIPANTS = 10
# --- ALAY: Alathea Legends Awards of the Year ---
ALAY_EVENT_NAME = "ALAY — Alathea Legends Awards of the Year"
NOMINATION_DEFAULT_COLOR = "#A92535"
