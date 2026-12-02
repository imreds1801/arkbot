"""Comandos de administración. TODOS restringidos a OWNER_ID (+ EXTRA_ADMIN_IDS)."""
import logging
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands

import config
from utils.checks import NotOwner, embed
from utils.storage import guild_config

log = logging.getLogger("ark.admin")


class Admin(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def interaction_check(self, interaction: discord.Interaction) -> bool:  # type: ignore[override]
        if config.is_admin_id(interaction.user.id):
            return True
        raise NotOwner("No tienes permiso para usar este comando.")

    async def mod_log(self, guild: discord.Guild, title: str, desc: str, color: int = 0xE74C3C):
        ch = discord.utils.get(guild.text_channels, name="📋-logs")
        if ch is None:
            cfg = guild_config.get(str(guild.id), {})
            ch = guild.get_channel(cfg.get("log_channel", 0))
        if ch:
            try:
                await ch.send(embed=embed(title, desc, color))
            except discord.HTTPException:
                pass

    # ================================================================ moderación
    @app_commands.command(name="ban", description="Banea a un usuario")
    @app_commands.describe(borrar_dias="Días de mensajes a borrar (0-7)")
    @app_commands.guild_only()
    async def ban(self, interaction: discord.Interaction, usuario: discord.User, motivo: str = "Sin motivo",
                  borrar_dias: app_commands.Range[int, 0, 7] = 0):
        try:
            await usuario.send(f"🔨 Has sido baneado de **{interaction.guild.name}**. Motivo: {motivo}")
        except discord.HTTPException:
            pass
        await interaction.guild.ban(usuario, reason=f"{interaction.user}: {motivo}",
                                    delete_message_seconds=borrar_dias * 86400)
        await interaction.response.send_message(f"🔨 {usuario.mention} baneado. Motivo: {motivo}")
        await self.mod_log(interaction.guild, "🔨 Ban", f"{usuario} (`{usuario.id}`)\n**Motivo:** {motivo}")

    @app_commands.command(name="unban", description="Desbanea a un usuario por su ID")
    @app_commands.guild_only()
    async def unban(self, interaction: discord.Interaction, user_id: str, motivo: str = "Sin motivo"):
        if not user_id.isdigit():
            return await interaction.response.send_message("ID inválida.", ephemeral=True)
        user = discord.Object(id=int(user_id))
        try:
            await interaction.guild.unban(user, reason=f"{interaction.user}: {motivo}")
        except discord.NotFound:
            return await interaction.response.send_message("Ese usuario no está baneado.", ephemeral=True)
        await interaction.response.send_message(f"✅ <@{user_id}> desbaneado.")
        await self.mod_log(interaction.guild, "✅ Unban", f"<@{user_id}>\n**Motivo:** {motivo}", 0x2ECC71)

    @app_commands.command(name="kick", description="Expulsa a un usuario")
    @app_commands.guild_only()
    async def kick(self, interaction: discord.Interaction, usuario: discord.Member, motivo: str = "Sin motivo"):
        try:
            await usuario.send(f"👢 Has sido expulsado de **{interaction.guild.name}**. Motivo: {motivo}")
        except discord.HTTPException:
            pass
        await usuario.kick(reason=f"{interaction.user}: {motivo}")
        await interaction.response.send_message(f"👢 {usuario.mention} expulsado. Motivo: {motivo}")
        await self.mod_log(interaction.guild, "👢 Kick", f"{usuario} (`{usuario.id}`)\n**Motivo:** {motivo}")

    @app_commands.command(name="timeout", description="Aísla (mutea) a un usuario X minutos")
    @app_commands.guild_only()
    async def timeout(self, interaction: discord.Interaction, usuario: discord.Member,
                      minutos: app_commands.Range[int, 1, 40320], motivo: str = "Sin motivo"):
        await usuario.timeout(timedelta(minutes=minutos), reason=f"{interaction.user}: {motivo}")
        await interaction.response.send_message(f"🔇 {usuario.mention} aislado {minutos} min. Motivo: {motivo}")
        await self.mod_log(interaction.guild, "🔇 Timeout", f"{usuario} — {minutos} min\n**Motivo:** {motivo}",
                           0xF1C40F)

    @app_commands.command(name="untimeout", description="Quita el aislamiento a un usuario")
    @app_commands.guild_only()
    async def untimeout(self, interaction: discord.Interaction, usuario: discord.Member):
        await usuario.timeout(None, reason=f"Quitado por {interaction.user}")
        await interaction.response.send_message(f"🔊 {usuario.mention} ya puede hablar.")

    @app_commands.command(name="clear", description="Borra mensajes del canal")
    @app_commands.guild_only()
    async def clear(self, interaction: discord.Interaction, cantidad: app_commands.Range[int, 1, 100],
                    usuario: discord.Member | None = None):
        await interaction.response.defer(ephemeral=True)
        check = (lambda m: m.author.id == usuario.id) if usuario else (lambda m: True)
        deleted = await interaction.channel.purge(limit=cantidad, check=check)
        await interaction.followup.send(f"🧹 {len(deleted)} mensajes borrados.", ephemeral=True)

    @app_commands.command(name="lock", description="Bloquea un canal (nadie puede escribir)")
    @app_commands.guild_only()
    async def lock(self, interaction: discord.Interaction, canal: discord.TextChannel | None = None):
        canal = canal or interaction.channel
        g = interaction.guild
        await canal.set_permissions(g.default_role, send_messages=False)
        member = g.get_role(config.MEMBER_ROLE_ID)
        if member:
            await canal.set_permissions(member, view_channel=True, send_messages=False)
        await interaction.response.send_message(f"🔒 {canal.mention} bloqueado.")

    @app_commands.command(name="unlock", description="Desbloquea un canal")
    @app_commands.guild_only()
    async def unlock(self, interaction: discord.Interaction, canal: discord.TextChannel | None = None):
        canal = canal or interaction.channel
        g = interaction.guild
        await canal.set_permissions(g.default_role, send_messages=None)
        member = g.get_role(config.MEMBER_ROLE_ID)
        if member:
            await canal.set_permissions(member, view_channel=True, send_messages=True)
        await interaction.response.send_message(f"🔓 {canal.mention} desbloqueado.")

    # ================================================================ canales
    canal = app_commands.Group(name="canal", description="Gestionar canales (solo owner)", guild_only=True)

    @canal.command(name="crear", description="Crea un canal de texto o voz")
    @app_commands.choices(tipo=[app_commands.Choice(name="Texto", value="text"),
                                app_commands.Choice(name="Voz", value="voice")])
    @app_commands.describe(privado="Si es privado solo lo verá el rol indicado (y el staff)")
    async def canal_crear(self, interaction: discord.Interaction, nombre: str, tipo: app_commands.Choice[str],
                          categoria: discord.CategoryChannel | None = None, privado: bool = False,
                          rol_con_acceso: discord.Role | None = None):
        g = interaction.guild
        overwrites = {}
        if privado:
            overwrites[g.default_role] = discord.PermissionOverwrite(view_channel=False)
            overwrites[g.me] = discord.PermissionOverwrite(view_channel=True, send_messages=True, connect=True)
            staff = g.get_role(config.STAFF_ROLE_ID)
            if staff:
                overwrites[staff] = discord.PermissionOverwrite(view_channel=True, send_messages=True, connect=True)
            if rol_con_acceso:
                overwrites[rol_con_acceso] = discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                                         connect=True)
        kwargs = {"category": categoria, "reason": f"Creado por {interaction.user}"}
        if overwrites:
            kwargs["overwrites"] = overwrites
        if tipo.value == "voice":
            ch = await g.create_voice_channel(nombre, **kwargs)
        else:
            ch = await g.create_text_channel(nombre, **kwargs)
        await interaction.response.send_message(f"✅ Canal creado: {ch.mention}", ephemeral=True)

    @canal.command(name="borrar", description="Borra un canal")
    async def canal_borrar(self, interaction: discord.Interaction, canal: discord.abc.GuildChannel):
        await interaction.response.send_message(f"🗑️ Borrando **{canal.name}**...", ephemeral=True)
        await canal.delete(reason=f"Borrado por {interaction.user}")

    @canal.command(name="renombrar", description="Cambia el nombre de un canal")
    async def canal_renombrar(self, interaction: discord.Interaction, canal: discord.abc.GuildChannel, nombre: str):
        await canal.edit(name=nombre)
        await interaction.response.send_message(f"✏️ Renombrado a **{nombre}**.", ephemeral=True)

    @canal.command(name="tema", description="Cambia el tema/descripción de un canal de texto")
    async def canal_tema(self, interaction: discord.Interaction, canal: discord.TextChannel, texto: str):
        await canal.edit(topic=texto)
        await interaction.response.send_message("✏️ Tema actualizado.", ephemeral=True)

    @canal.command(name="slowmode", description="Pone modo lento en un canal (0 = quitar)")
    async def canal_slowmode(self, interaction: discord.Interaction, canal: discord.TextChannel,
                             segundos: app_commands.Range[int, 0, 21600]):
        await canal.edit(slowmode_delay=segundos)
        await interaction.response.send_message(f"🐢 Slowmode de {canal.mention}: {segundos}s.", ephemeral=True)

    @canal.command(name="mover", description="Mueve un canal a otra categoría")
    async def canal_mover(self, interaction: discord.Interaction, canal: discord.abc.GuildChannel,
                          categoria: discord.CategoryChannel, sincronizar_permisos: bool = True):
        await canal.edit(category=categoria, sync_permissions=sincronizar_permisos)
        await interaction.response.send_message(f"📦 Movido a **{categoria.name}**.", ephemeral=True)

    @canal.command(name="permiso", description="Da o quita ver un canal a un rol")
    async def canal_permiso(self, interaction: discord.Interaction, canal: discord.abc.GuildChannel,
                            rol: discord.Role, puede_ver: bool, puede_escribir: bool = True):
        await canal.set_permissions(rol, view_channel=puede_ver, send_messages=puede_escribir if puede_ver else None,
                                    connect=puede_ver)
        await interaction.response.send_message(f"🔐 Permisos de {rol.mention} en **{canal.name}** actualizados.",
                                                ephemeral=True)

    categoria = app_commands.Group(name="categoria", description="Gestionar categorías (solo owner)", guild_only=True)

    @categoria.command(name="crear", description="Crea una categoría")
    async def categoria_crear(self, interaction: discord.Interaction, nombre: str, solo_miembros: bool = True):
        g = interaction.guild
        ow = {}
        member = g.get_role(config.MEMBER_ROLE_ID)
        if solo_miembros and member:
            ow = {g.default_role: discord.PermissionOverwrite(view_channel=False),
                  member: discord.PermissionOverwrite(view_channel=True)}
            staff = g.get_role(config.STAFF_ROLE_ID)
            if staff:
                ow[staff] = discord.PermissionOverwrite(view_channel=True)
        cat = await g.create_category(nombre, overwrites=ow)
        await interaction.response.send_message(f"📁 Categoría **{cat.name}** creada.", ephemeral=True)

    @categoria.command(name="borrar", description="Borra una categoría (y opcionalmente sus canales)")
    async def categoria_borrar(self, interaction: discord.Interaction, categoria: discord.CategoryChannel,
                               borrar_canales: bool = False):
        await interaction.response.defer(ephemeral=True)
        name = categoria.name
        if borrar_canales:
            for ch in list(categoria.channels):
                await ch.delete(reason=f"Borrado por {interaction.user}")
        await categoria.delete()
        try:
            await interaction.followup.send(f"🗑️ Categoría **{name}** borrada.", ephemeral=True)
        except discord.HTTPException:
            pass

    # ================================================================ roles
    rol = app_commands.Group(name="rol", description="Gestionar roles (solo owner)", guild_only=True)

    @rol.command(name="dar", description="Da un rol a un usuario")
    async def rol_dar(self, interaction: discord.Interaction, usuario: discord.Member, rol: discord.Role):
        await usuario.add_roles(rol, reason=f"Por {interaction.user}")
        await interaction.response.send_message(f"✅ {rol.mention} → {usuario.mention}", ephemeral=True)

    @rol.command(name="quitar", description="Quita un rol a un usuario")
    async def rol_quitar(self, interaction: discord.Interaction, usuario: discord.Member, rol: discord.Role):
        await usuario.remove_roles(rol, reason=f"Por {interaction.user}")
        await interaction.response.send_message(f"➖ {rol.mention} quitado a {usuario.mention}", ephemeral=True)

    @rol.command(name="crear", description="Crea un rol")
    @app_commands.describe(color="Color en hex, ej: #E67E22")
    async def rol_crear(self, interaction: discord.Interaction, nombre: str, color: str = "#99AAB5",
                        separado: bool = False, mencionable: bool = False):
        try:
            c = discord.Color(int(color.lstrip("#"), 16))
        except ValueError:
            c = discord.Color.default()
        r = await interaction.guild.create_role(name=nombre, color=c, hoist=separado, mentionable=mencionable)
        await interaction.response.send_message(f"✅ Rol {r.mention} creado.", ephemeral=True)

    @rol.command(name="borrar", description="Borra un rol")
    async def rol_borrar(self, interaction: discord.Interaction, rol: discord.Role):
        name = rol.name
        await rol.delete(reason=f"Por {interaction.user}")
        await interaction.response.send_message(f"🗑️ Rol **{name}** borrado.", ephemeral=True)

    # ================================================================ mensajes
    @app_commands.command(name="anuncio", description="Envía un anuncio con embed")
    @app_commands.guild_only()
    async def anuncio(self, interaction: discord.Interaction, canal: discord.TextChannel, titulo: str,
                      mensaje: str, mencionar_miembros: bool = False):
        e = embed(f"📢 {titulo}", mensaje.replace("\\n", "\n"))
        e.set_footer(text=f"Anuncio de {interaction.user.display_name}")
        content = None
        if mencionar_miembros:
            r = interaction.guild.get_role(config.MEMBER_ROLE_ID)
            content = r.mention if r else None
        await canal.send(content=content, embed=e, allowed_mentions=discord.AllowedMentions(roles=True))
        await interaction.response.send_message("✅ Anuncio enviado.", ephemeral=True)

    @app_commands.command(name="decir", description="El bot escribe un mensaje en un canal")
    @app_commands.guild_only()
    async def decir(self, interaction: discord.Interaction, canal: discord.TextChannel, mensaje: str):
        await canal.send(mensaje.replace("\\n", "\n"), allowed_mentions=discord.AllowedMentions.none())
        await interaction.response.send_message("✅ Enviado.", ephemeral=True)

    # ================================================================ bot
    @app_commands.command(name="sync", description="Resincroniza los comandos slash")
    async def sync(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        if interaction.guild:
            self.bot.tree.copy_global_to(guild=interaction.guild)
            cmds = await self.bot.tree.sync(guild=interaction.guild)
        else:
            cmds = await self.bot.tree.sync()
        await interaction.followup.send(f"🔄 {len(cmds)} comandos sincronizados.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Admin(bot))
