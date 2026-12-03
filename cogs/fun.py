"""/d20, /percent."""
from __future__ import annotations

import asyncio
import logging
import random

import discord
from discord import app_commands
from discord.ext import commands

from config import (
    DICE_MAX, DICE_MIN, EDIT_INTERVAL_S, INITIAL_TEXT, PERCENT_COLOR,
    PERCENT_DOT_CYCLES, PERCENT_DOT_FRAMES, PERCENT_INTRO, PERCENT_TITLE,
    ROLL_COUNT, USER_COOLDOWN_S,
)
from utils import (
    animation_description, final_description, handle_app_command_error,
    make_embed, resolve_percent_result,
)

log = logging.getLogger(__name__)

class Fun(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_app_command_error(self, interaction, error):
        await handle_app_command_error(interaction, error)

    @app_commands.command(name="d20", description="Кинуть кубик судьбы (1-20)")
    @app_commands.checks.cooldown(1, USER_COOLDOWN_S)
    async def d20(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(embed=make_embed(INITIAL_TEXT))
        message = await interaction.original_response()

        for i in range(ROLL_COUNT):
            is_final = i == ROLL_COUNT - 1
            if is_final:
                final_number = random.randint(DICE_MIN, DICE_MAX)
                description = final_description(final_number)
            else:
                description = animation_description(random.randint(DICE_MIN, DICE_MAX))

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
        except discord.HTTPException:
            await asyncio.sleep(1.0)
            try:
                await message.edit(content=None, embed=final_embed)
            except discord.HTTPException:
                await interaction.followup.send(embed=final_embed)

    @app_commands.command(name="percent", description="Насколько процентов я...")
    @app_commands.describe(действие="Текст, который пойдет после 'Насколько процентов я...'")
    @app_commands.checks.cooldown(1, USER_COOLDOWN_S)
    async def percent(self, interaction: discord.Interaction, действие: str) -> None:
        _, result = resolve_percent_result(interaction.user.id, действие)

        await interaction.response.send_message(
            embed=make_embed(f"{PERCENT_INTRO}.", title=PERCENT_TITLE, color=PERCENT_COLOR)
        )
        message = await interaction.original_response()

        frames = PERCENT_DOT_FRAMES * PERCENT_DOT_CYCLES
        for index, dots in enumerate(frames):
            if index == len(frames) - 1:
                break
            try:
                await message.edit(embed=make_embed(
                    f"{PERCENT_INTRO}{dots}", title=PERCENT_TITLE, color=PERCENT_COLOR,
                ))
            except discord.HTTPException as exc:
                log.warning("Сбой анимации: %s", exc)
                await asyncio.sleep(1.0)
            await asyncio.sleep(0.5)

        final_embed = make_embed(result, title=PERCENT_TITLE, color=PERCENT_COLOR)
        try:
            await message.edit(embed=final_embed)
        except discord.HTTPException:
            await asyncio.sleep(1.0)
            try:
                await message.edit(embed=final_embed)
            except discord.HTTPException:
                await interaction.followup.send(embed=final_embed)

async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Fun(bot))