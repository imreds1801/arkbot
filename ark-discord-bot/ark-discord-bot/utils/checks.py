"""Checks de permisos reutilizables."""
import discord
from discord import app_commands

import config


class NotOwner(app_commands.CheckFailure):
    pass


def owner_only():
    """Solo el OWNER_ID (y EXTRA_ADMIN_IDS) pueden usar el comando."""

    async def predicate(interaction: discord.Interaction) -> bool:
        if config.is_admin_id(interaction.user.id):
            return True
        raise NotOwner("No tienes permiso para usar este comando.")

    return app_commands.check(predicate)


def is_staff(member: discord.abc.User) -> bool:
    if config.is_admin_id(member.id):
        return True
    if isinstance(member, discord.Member):
        return any(r.id == config.STAFF_ROLE_ID for r in member.roles) or member.guild_permissions.administrator
    return False


def embed(title: str, description: str = "", color: int = config.EMBED_COLOR) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=color)
