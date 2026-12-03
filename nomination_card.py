"""Генерация карточки лауреата ALAY на фирменном фоне Алатеи."""
from __future__ import annotations

import asyncio
import io
import logging
import os
import unicodedata

import discord
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from config import NOMINATION_BG_PATH, NOMINATION_FONT_PATH

log = logging.getLogger(__name__)

CARD_W = 1280
CARD_H = 720
AVATAR_SIZE = 176
PANEL_TOP = 178
PANEL_HEIGHT = 364
PANEL_WIDTH = 340
LEFT_PANEL_X = 36
RIGHT_PANEL_X = CARD_W - PANEL_WIDTH - 36

INK = (5, 7, 10, 218)
CRIMSON = (190, 35, 48, 235)
GOLD = (216, 184, 115, 255)
WHITE = (247, 244, 239, 255)
MUTED = (190, 190, 195, 255)


def _load_font(size: int, *, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Загрузить TTF с поддержкой кириллицы из конфигурации или системы."""
    candidates: list[str] = []
    if NOMINATION_FONT_PATH:
        candidates.append(NOMINATION_FONT_PATH)

    if bold:
        candidates.extend(
            [
                "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
                "C:/Windows/Fonts/arialbd.ttf",
                "C:/Windows/Fonts/Arial.ttf",
            ]
        )
    else:
        candidates.extend(
            [
                "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
                "C:/Windows/Fonts/arial.ttf",
            ]
        )

    for path in candidates:
        try:
            if os.path.isfile(path):
                return ImageFont.truetype(path, size)
        except OSError:
            continue

    log.warning(
        "Не найден TTF-шрифт с кириллицей. Укажите NOMINATION_FONT_PATH "
        "в config.py; используется встроенный шрифт Pillow."
    )
    return ImageFont.load_default()


def _clean_graphic_text(value: str) -> str:
    """Убирает emoji из надписей на PNG, чтобы Arial/DejaVu не рисовали □.

    Исходное Discord-имя не меняется: фильтрация применяется только к тексту
    внутри изображения. В сообщении Discord остаётся полное имя пользователя.
    """
    cleaned: list[str] = []
    for char in str(value):
        codepoint = ord(char)
        category = unicodedata.category(char)
        is_emoji_or_symbol = (
            category == "So"
            or 0x1F000 <= codepoint <= 0x1FAFF
            or 0x1FC00 <= codepoint <= 0x1FFFF
            or 0x2300 <= codepoint <= 0x23FF
            or 0x2600 <= codepoint <= 0x27BF
            or 0x2B00 <= codepoint <= 0x2BFF
            or 0x1F1E6 <= codepoint <= 0x1F1FF
            or 0x1F3FB <= codepoint <= 0x1F3FF
            or codepoint in {0x200D, 0x20E3, 0xFE0E, 0xFE0F}
        )
        if not is_emoji_or_symbol:
            cleaned.append(char)
    return " ".join("".join(cleaned).split())


def _fit_font(
    text: str,
    max_width: int,
    start_size: int,
    min_size: int = 18,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Подобрать размер однострочного текста под заданную ширину."""
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    for size in range(start_size, min_size - 1, -2):
        font = _load_font(size)
        bbox = probe.textbbox((0, 0), text, font=font)
        if bbox[2] - bbox[0] <= max_width:
            return font
    return _load_font(min_size)


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> list[str]:
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        bbox = draw.textbbox((0, 0), candidate, font=font)
        if bbox[2] - bbox[0] <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _draw_centered(
    draw: ImageDraw.ImageDraw,
    text: str,
    center_x: int,
    y: int,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: tuple[int, int, int, int],
) -> None:
    bbox = draw.textbbox((0, 0), text, font=font)
    width = bbox[2] - bbox[0]
    draw.text((center_x - width // 2, y), text, font=font, fill=fill)


def _draw_name_fallback(display_name: str) -> Image.Image:
    """Создать лаконичную заглушку аватара, если Discord-аватар недоступен."""
    image = Image.new("RGBA", (AVATAR_SIZE, AVATAR_SIZE), (28, 13, 17, 255))
    draw = ImageDraw.Draw(image)
    draw.ellipse(
        (3, 3, AVATAR_SIZE - 4, AVATAR_SIZE - 4),
        outline=CRIMSON,
        width=5,
    )
    initials = "".join(part[0] for part in display_name.split()[:2]).upper() or "A"
    font = _fit_font(initials, AVATAR_SIZE - 32, 64, 30)
    _draw_centered(draw, initials, AVATAR_SIZE // 2, 48, font, WHITE)
    return image


async def build_winner_card(
    user: discord.abc.User | None,
    display_name: str,
    nomination_title: str,
    background_path: str | None = None,
) -> bytes:
    """Собрать карточку 1280×720, сохранив весь трофей ALAY без обрезки."""
    bg_path = background_path or NOMINATION_BG_PATH
    try:
        with Image.open(bg_path) as source:
            source_rgb = source.convert("RGB")
            # Сначала создаём тёмное размытие на весь 16:9 холст для боковых полей.
            # Затем целиком вписываем оригинальный bg.png по центру: важные части
            # трофея, верхушка клёна и надпись ALAY на основании не обрезаются.
            blurred_fill = ImageOps.fit(
                source_rgb,
                (CARD_W, CARD_H),
                method=Image.Resampling.LANCZOS,
                centering=(0.5, 0.5),
            ).filter(ImageFilter.GaussianBlur(radius=24))
            blurred_fill = ImageEnhance.Brightness(blurred_fill).enhance(0.32)
            fitted_foreground = ImageOps.contain(
                source_rgb,
                (CARD_W - 200, CARD_H),
                method=Image.Resampling.LANCZOS,
            )
            background = blurred_fill
            foreground_x = (CARD_W - fitted_foreground.width) // 2
            background.paste(fitted_foreground, (foreground_x, 0))
    except (FileNotFoundError, OSError) as exc:
        log.warning("Не удалось открыть фон '%s': %s", bg_path, exc)
        background = Image.new("RGB", (CARD_W, CARD_H), (12, 10, 13))

    canvas = background.convert("RGBA")
    overlay = Image.new("RGBA", (CARD_W, CARD_H), (0, 0, 0, 0))
    overlay_draw = ImageDraw.Draw(overlay)

    # Полупрозрачные боковые пластины оставляют центральный клён и V открытыми.
    for panel_x in (LEFT_PANEL_X, RIGHT_PANEL_X):
        overlay_draw.rounded_rectangle(
            (
                panel_x,
                PANEL_TOP,
                panel_x + PANEL_WIDTH,
                PANEL_TOP + PANEL_HEIGHT,
            ),
            radius=20,
            fill=INK,
            outline=CRIMSON,
            width=2,
        )
        overlay_draw.line(
            (panel_x + 24, PANEL_TOP + 54, panel_x + PANEL_WIDTH - 24, PANEL_TOP + 54),
            fill=(190, 35, 48, 180),
            width=2,
        )

    canvas = Image.alpha_composite(canvas, overlay)
    draw = ImageDraw.Draw(canvas)

    # Левая панель: аватар и имя лауреата.
    left_center = LEFT_PANEL_X + PANEL_WIDTH // 2
    _draw_centered(
        draw,
        "ЛАУРЕАТ ALAY",
        left_center,
        PANEL_TOP + 20,
        _load_font(22),
        GOLD,
    )

    avatar: Image.Image
    try:
        if user is None:
            raise ValueError("Discord member is unavailable")
        avatar_bytes = await user.display_avatar.with_size(512).read()
        with Image.open(io.BytesIO(avatar_bytes)) as avatar_source:
            avatar = ImageOps.fit(
                avatar_source.convert("RGBA"),
                (AVATAR_SIZE, AVATAR_SIZE),
                method=Image.Resampling.LANCZOS,
            )
    except Exception as exc:
        log.warning("Не удалось получить аватар победителя: %s", exc)
        avatar = _draw_name_fallback(display_name)

    avatar_x = left_center - AVATAR_SIZE // 2
    avatar_y = PANEL_TOP + 82

    # Красное внешнее свечение и тонкий светлый кант.
    draw.ellipse(
        (
            avatar_x - 9,
            avatar_y - 9,
            avatar_x + AVATAR_SIZE + 8,
            avatar_y + AVATAR_SIZE + 8,
        ),
        outline=(190, 35, 48, 255),
        width=8,
    )
    avatar_mask = Image.new("L", (AVATAR_SIZE, AVATAR_SIZE), 0)
    ImageDraw.Draw(avatar_mask).ellipse(
        (0, 0, AVATAR_SIZE - 1, AVATAR_SIZE - 1), fill=255
    )
    canvas.paste(avatar, (avatar_x, avatar_y), avatar_mask)
    draw = ImageDraw.Draw(canvas)
    draw.ellipse(
        (avatar_x, avatar_y, avatar_x + AVATAR_SIZE - 1, avatar_y + AVATAR_SIZE - 1),
        outline=(235, 226, 215, 255),
        width=3,
    )

    # Некоторые системные TTF (например, Arial) не содержат emoji-глифов.
    # Убираем их только на изображении, сохраняя исходное имя в Discord.
    safe_name = _clean_graphic_text(display_name) or "Без имени"
    name_size = 32
    name_font = _load_font(name_size)
    name_lines = _wrap_text(draw, safe_name, name_font, PANEL_WIDTH - 34)
    # Сначала стараемся уместить имя в одну строку, уменьшая кегль.
    while len(name_lines) > 1 and name_size > 20:
        name_size -= 2
        name_font = _load_font(name_size)
        name_lines = _wrap_text(draw, safe_name, name_font, PANEL_WIDTH - 34)
    if len(name_lines) > 2:
        name_lines = name_lines[:2]
        last = name_lines[-1]
        while last and draw.textbbox((0, 0), last + "…", font=name_font)[2] > PANEL_WIDTH - 34:
            last = last[:-1]
        name_lines[-1] = last.rstrip() + "…"

    name_y = PANEL_TOP + (245 if len(name_lines) == 2 else 287)
    for line in name_lines:
        _draw_centered(draw, line, left_center, name_y, name_font, WHITE)
        name_y += name_size + 5
    _draw_centered(
        draw,
        "ALATHEA",
        left_center,
        PANEL_TOP + 333,
        _load_font(17),
        MUTED,
    )

    # Правая панель: название категории, автоматически переносим длинный текст.
    right_center = RIGHT_PANEL_X + PANEL_WIDTH // 2
    _draw_centered(
        draw,
        "НОМИНАЦИЯ",
        right_center,
        PANEL_TOP + 28,
        _load_font(22),
        GOLD,
    )

    title = " ".join(nomination_title.split()) or "Номинация ALAY"
    title_font_size = 38
    title_font = _load_font(title_font_size)
    title_lines = _wrap_text(draw, title, title_font, PANEL_WIDTH - 48)
    while len(title_lines) > 4 and title_font_size > 24:
        title_font_size -= 2
        title_font = _load_font(title_font_size)
        title_lines = _wrap_text(draw, title, title_font, PANEL_WIDTH - 48)

    line_height = title_font_size + 13
    total_text_height = len(title_lines) * line_height
    title_y = PANEL_TOP + 132 + max(0, (130 - total_text_height) // 2)
    for line in title_lines[:4]:
        _draw_centered(draw, line, right_center, title_y, title_font, WHITE)
        title_y += line_height

    draw.line(
        (RIGHT_PANEL_X + 42, PANEL_TOP + 292, RIGHT_PANEL_X + PANEL_WIDTH - 42, PANEL_TOP + 292),
        fill=(190, 35, 48, 190),
        width=2,
    )
    _draw_centered(
        draw,
        "ALATHEA LEGENDS",
        right_center,
        PANEL_TOP + 312,
        _load_font(19),
        GOLD,
    )
    _draw_centered(
        draw,
        "AWARDS OF THE YEAR",
        right_center,
        PANEL_TOP + 338,
        _load_font(16),
        MUTED,
    )

    output = io.BytesIO()
    canvas.convert("RGB").save(output, format="PNG", optimize=True)
    return output.getvalue()


# ---------------------------------------------------------------------------
# ALAY nomination overview card (candidate avatars)
# ---------------------------------------------------------------------------
# All points are defined directly on the original 1536x1024 background.
# This avoids separate X/Y stretching of a mock-up and keeps every row level.
_CANDIDATE_REFERENCE_W = 1536
_CANDIDATE_REFERENCE_H = 1024
_CANDIDATE_MAIN_SLOTS = (
    # Four columns are evenly spaced and symmetrically drawn toward the center.
    # This leaves a clear diagonal gap to nominees 9 and 10 at the sides.
    (330, 270),   # 1 — upper row, left outer
    (622, 270),   # 2 — upper row, left inner
    (914, 270),   # 3 — upper row, right inner
    (1206, 270),  # 4 — upper row, right outer
    (330, 670),   # 5 — lower row, left outer
    (622, 670),   # 6 — lower row, left inner
    (914, 670),   # 7 — lower row, right inner
    (1206, 670),  # 8 — lower row, right outer
)
_CANDIDATE_EXTRA_SLOTS = (
    (150, 470),   # 9 — far left, same horizontal axis and safe margin
    (1386, 470),  # 10 — far right, same horizontal axis and safe margin
)
_CANDIDATE_DIAMETER_REFERENCE = 208


def _candidate_initials(display_name: str) -> str:
    safe = _clean_graphic_text(display_name).strip()
    words = safe.split()
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][:1] + words[-1][:1]).upper()


def _candidate_fallback_avatar(display_name: str, size: int) -> Image.Image:
    """Readable placeholder used only when a member/avatar cannot be fetched."""
    image = Image.new("RGBA", (size, size), (28, 8, 15, 255))
    draw = ImageDraw.Draw(image)
    # Subtle concentric crimson/silver rings, matching the trophy palette.
    draw.ellipse((4, 4, size - 5, size - 5), fill=(61, 10, 25, 255))
    draw.ellipse((size * 0.12, size * 0.12, size * 0.88, size * 0.88), fill=(31, 8, 17, 255))
    initials = _candidate_initials(display_name)
    font = _fit_font(initials, int(size * 0.68), int(size * 0.40), 24)
    _draw_centered(draw, initials, size // 2, int(size * 0.31), font, WHITE)
    return image


async def _fetch_candidate_avatar(
    guild: discord.Guild | None,
    participant: dict,
    avatar_size: int,
) -> Image.Image:
    """Fetch one nominee's current Discord avatar; degrade gracefully to initials."""
    display_name = str(participant.get("display_name") or "Без имени")
    if guild is None:
        return _candidate_fallback_avatar(display_name, avatar_size)

    try:
        user_id = int(participant.get("user_id"))
        member = guild.get_member(user_id)
        if member is None:
            member = await guild.fetch_member(user_id)
        asset = member.display_avatar.with_format("png").with_size(256)
        avatar_bytes = await asset.read()
        with Image.open(io.BytesIO(avatar_bytes)) as source:
            return ImageOps.fit(
                source.convert("RGBA"),
                (avatar_size, avatar_size),
                method=Image.Resampling.LANCZOS,
            )
    except Exception as exc:
        log.info(
            "Для кандидата %s не удалось загрузить аватар; используется заглушка: %s",
            participant.get("user_id"), exc,
        )
        return _candidate_fallback_avatar(display_name, avatar_size)


def _select_candidate_slots(count: int) -> list[tuple[int, int]]:
    """Distribute up to eight nominees across the eight main positions."""
    if count <= 0:
        return []
    if count >= len(_CANDIDATE_MAIN_SLOTS):
        return list(_CANDIDATE_MAIN_SLOTS)
    if count == 1:
        # A single nominee gets a balanced, prominent upper-inner position.
        return [_CANDIDATE_MAIN_SLOTS[1]]
    # Evenly sample the fixed two-row grid for smaller groups. The full set of
    # eight nominees uses all positions: four aligned above and four below.
    indices = [round(index * (len(_CANDIDATE_MAIN_SLOTS) - 1) / (count - 1)) for index in range(count)]
    return [_CANDIDATE_MAIN_SLOTS[index] for index in indices]


async def build_nomination_candidates_card(
    guild: discord.Guild | None,
    participants: list[dict],
    background_path: str | None = None,
) -> bytes:
    """Compose a full-frame ALAY nomination image with up to ten circular avatars.

    Eight nominees use the main positions. Nominees nine and ten use the far
    left and far right positions shown in the supplied mock-up. No crop is made
    to the original background image.
    """
    bg_path = background_path or NOMINATION_BG_PATH
    try:
        with Image.open(bg_path) as source:
            background = source.convert("RGBA")
    except (FileNotFoundError, OSError) as exc:
        log.warning("Не удалось открыть фон карточки номинации '%s': %s", bg_path, exc)
        background = Image.new("RGBA", (1536, 1024), (13, 3, 10, 255))

    width, height = background.size
    scale_x = width / _CANDIDATE_REFERENCE_W
    scale_y = height / _CANDIDATE_REFERENCE_H
    # Use one scale for avatar circles so they remain perfectly round for
    # alternate-sized backgrounds; the shipped background is 1536x1024.
    avatar_diameter = max(96, round(_CANDIDATE_DIAMETER_REFERENCE * min(scale_x, scale_y)))
    avatar_inner_size = max(80, avatar_diameter - 16)

    nominees = [
        item for item in (participants or [])
        if isinstance(item, dict) and not item.get("custom", False)
    ][:10]
    main_count = min(len(nominees), 8)
    slots = _select_candidate_slots(main_count)
    if len(nominees) > 8:
        slots.extend(_CANDIDATE_EXTRA_SLOTS[: len(nominees) - 8])

    avatars = await asyncio.gather(*(
        _fetch_candidate_avatar(guild, participant, avatar_inner_size)
        for participant in nominees
    ))

    # Blurred crimson halos sit behind the avatars without obscuring the trophy.
    glow = Image.new("RGBA", background.size, (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    centers: list[tuple[int, int]] = []
    for reference_x, reference_y in slots:
        center_x = round(reference_x * scale_x)
        center_y = round(reference_y * scale_y)
        centers.append((center_x, center_y))
        radius = avatar_diameter // 2
        glow_draw.ellipse(
            (center_x - radius - 13, center_y - radius - 13,
             center_x + radius + 13, center_y + radius + 13),
            fill=(174, 12, 42, 155),
        )
    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(8, round(12 * min(scale_x, scale_y)))))
    background = Image.alpha_composite(background, glow)

    draw = ImageDraw.Draw(background)
    for (center_x, center_y), avatar in zip(centers, avatars):
        avatar_x = center_x - avatar_inner_size // 2
        avatar_y = center_y - avatar_inner_size // 2
        mask = Image.new("L", (avatar_inner_size, avatar_inner_size), 0)
        ImageDraw.Draw(mask).ellipse(
            (0, 0, avatar_inner_size - 1, avatar_inner_size - 1), fill=255
        )
        background.paste(avatar, (avatar_x, avatar_y), mask)
        draw = ImageDraw.Draw(background)
        outer = avatar_diameter // 2
        # Bright silver outer rim and a narrow deep-red inner rim.
        draw.ellipse(
            (center_x - outer, center_y - outer,
             center_x + outer, center_y + outer),
            outline=(247, 239, 230, 255),
            width=max(4, round(5 * min(scale_x, scale_y))),
        )
        draw.ellipse(
            (avatar_x - 2, avatar_y - 2,
             avatar_x + avatar_inner_size + 1, avatar_y + avatar_inner_size + 1),
            outline=(157, 24, 48, 255),
            width=max(2, round(2 * min(scale_x, scale_y))),
        )

    output = io.BytesIO()
    background.convert("RGB").save(output, format="PNG", optimize=True)
    return output.getvalue()
