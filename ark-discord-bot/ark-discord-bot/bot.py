"""Bot de Discord para servidor de ARK: entrevistas, música y administración."""
import logging
import sys

import discord
from discord import app_commands
from discord.ext import commands

import config
from utils.checks import NotOwner, embed

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(name)s: %(message)s",
                    datefmt="%H:%M:%S")
log = logging.getLogger("ark")

COGS = ["cogs.setup", "cogs.applications", "cogs.music", "cogs.admin"]


class ArkBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True        # on_member_join y gestión de roles
        intents.voice_states = True   # música
        super().__init__(command_prefix=commands.when_mentioned, intents=intents, help_command=None)

    async def setup_hook(self) -> None:
        for cog in COGS:
            await self.load_extension(cog)
            log.info("Cargado %s", cog)

        if config.GUILD_ID:
            guild = discord.Object(id=config.GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            log.info("%d comandos sincronizados en el servidor %s (instantáneo)", len(synced), config.GUILD_ID)
        else:
            synced = await self.tree.sync()
            log.info("%d comandos sincronizados globalmente (puede tardar hasta 1h)", len(synced))

    async def on_ready(self) -> None:
        log.info("Conectado como %s (%s) en %d servidores", self.user, self.user.id, len(self.guilds))
        await self.change_presence(activity=discord.Game(name="ARK: Survival 🦖 | /ayuda"))


bot = ArkBot()


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, NotOwner):
        msg = "⛔ Solo el owner del bot puede usar este comando."
    elif isinstance(error, app_commands.CheckFailure):
        msg = "⛔ No puedes usar este comando aquí."
    elif isinstance(error, app_commands.CommandInvokeError) and isinstance(error.original, discord.Forbidden):
        msg = "❌ Me faltan permisos (o el rol del bot está por debajo del rol/usuario objetivo)."
    else:
        log.exception("Error en /%s", interaction.command.qualified_name if interaction.command else "?",
                      exc_info=error)
        msg = "❌ Ha ocurrido un error inesperado."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except discord.HTTPException:
        pass


@bot.tree.command(name="ayuda", description="Lista de comandos del bot")
async def ayuda(interaction: discord.Interaction):
    e = embed("🦖 Comandos del bot")
    e.add_field(name="🎵 Música (todos)", inline=False,
                value="`/play` `/skip` `/pause` `/resume` `/stop` `/leave` `/queue` `/nowplaying` "
                      "`/volume` `/loop` `/shuffle` `/remove` `/clearqueue`")
    if config.is_admin_id(interaction.user.id):
        e.add_field(name="⚙️ Setup (owner)", inline=False,
                    value="`/setup todo` `/setup entrevistas` `/setup servidor` `/setup panel` `/setup bloquear`")
        e.add_field(name="📝 Solicitudes (owner)", inline=False,
                    value="`/solicitud ver` `/solicitud reset` `/solicitud aceptar`")
        e.add_field(name="🔨 Moderación (owner)", inline=False,
                    value="`/ban` `/unban` `/kick` `/timeout` `/untimeout` `/clear` `/lock` `/unlock`")
        e.add_field(name="📁 Canales y roles (owner)", inline=False,
                    value="`/canal crear|borrar|renombrar|tema|slowmode|mover|permiso` "
                          "`/categoria crear|borrar` `/rol dar|quitar|crear|borrar`")
        e.add_field(name="📢 Otros (owner)", inline=False, value="`/anuncio` `/decir` `/sync`")
    await interaction.response.send_message(embed=e, ephemeral=True)


def main() -> None:
    if not config.TOKEN:
        log.critical("Falta DISCORD_TOKEN en el archivo .env")
        sys.exit(1)
    bot.run(config.TOKEN, log_handler=None)


if __name__ == "__main__":
    main()
