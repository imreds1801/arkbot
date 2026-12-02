"""Configuración automática del servidor: canales de entrevista + estructura ARK."""
import logging

import discord
from discord import app_commands
from discord.ext import commands

import config
from utils.checks import NotOwner, embed
from utils.storage import guild_config

log = logging.getLogger("ark.setup")

INTERVIEW_CATEGORY = "📋 ENTREVISTAS"
APPLY_CHANNEL = "📝-solicitar-acceso"
STAFF_LOG_CHANNEL = "📥-solicitudes-staff"

# Estructura del servidor ARK. Solo la ve el rol de miembro (aceptados) + staff.
# (nombre, tipo, solo_lectura_para_miembros)
SERVER_LAYOUT: dict[str, list[tuple[str, str, bool]]] = {
    "📢 INFORMACIÓN": [
        ("📜-normas", "text", True),
        ("📢-anuncios", "text", True),
        ("🔧-info-servidor", "text", True),
        ("📅-eventos", "text", True),
    ],
    "💬 COMUNIDAD": [
        ("💬-general", "text", False),
        ("📸-capturas", "text", False),
        ("🤝-comercio", "text", False),
        ("🏹-tribus", "text", False),
    ],
    "🦖 ARK": [
        ("🦖-dinos-y-crianza", "text", False),
        ("🗺️-mapas-y-bases", "text", False),
        ("💡-sugerencias", "text", False),
        ("🐞-reportar-bugs", "text", False),
    ],
    "🎵 MÚSICA": [
        ("🎵-comandos-musica", "text", False),
        ("🎶 Música", "voice", False),
    ],
    "🔊 VOZ": [
        ("🔊 General", "voice", False),
        ("⚔️ Tribu 1", "voice", False),
        ("⚔️ Tribu 2", "voice", False),
        ("💤 AFK", "voice", False),
    ],
}
STAFF_CATEGORY = "🛡️ STAFF"
STAFF_CHANNELS = [("🛡️-staff-chat", "text"), ("📋-logs", "text"), ("🔊 Staff", "voice")]


class Setup(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def interaction_check(self, interaction: discord.Interaction) -> bool:  # type: ignore[override]
        if config.is_admin_id(interaction.user.id):
            return True
        raise NotOwner("No tienes permiso para usar este comando.")

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _roles(guild: discord.Guild):
        return (
            guild.get_role(config.APPLICANT_ROLE_ID),
            guild.get_role(config.STAFF_ROLE_ID),
            guild.get_role(config.MEMBER_ROLE_ID),
        )

    @staticmethod
    async def _get_or_create_category(guild, name, overwrites) -> discord.CategoryChannel:
        cat = discord.utils.get(guild.categories, name=name)
        if cat:
            await cat.edit(overwrites=overwrites)
            return cat
        return await guild.create_category(name, overwrites=overwrites, reason="ARK setup")

    @staticmethod
    async def _get_or_create_channel(guild, category, name, kind="text", overwrites=None):
        pool = category.text_channels if kind == "text" else category.voice_channels
        ch = discord.utils.get(pool, name=name)
        if ch:
            if overwrites is not None:
                await ch.edit(overwrites=overwrites)
            return ch
        kwargs = {"category": category, "reason": "ARK setup"}
        if overwrites is not None:
            kwargs["overwrites"] = overwrites
        if kind == "voice":
            return await guild.create_voice_channel(name, **kwargs)
        return await guild.create_text_channel(name, **kwargs)

    # ------------------------------------------------------------ interviews
    async def setup_interviews(self, guild: discord.Guild) -> list[str]:
        notes: list[str] = []
        applicant, staff, member = self._roles(guild)
        for role, label in ((applicant, "aspirante"), (staff, "staff"), (member, "miembro")):
            if role is None:
                notes.append(f"⚠️ No encuentro el rol de {label} en este servidor.")

        me = guild.me
        base = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True,
                                            manage_messages=True, embed_links=True, read_message_history=True),
        }
        if staff:
            base[staff] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        if applicant:
            base[applicant] = discord.PermissionOverwrite(view_channel=True, send_messages=False, read_message_history=True)

        category = await self._get_or_create_category(guild, INTERVIEW_CATEGORY, base)

        apply_ow = dict(base)
        apply_ch = await self._get_or_create_channel(guild, category, APPLY_CHANNEL, "text", apply_ow)

        log_ow = {k: v for k, v in base.items() if k != applicant}
        log_ch = await self._get_or_create_channel(guild, category, STAFF_LOG_CHANNEL, "text", log_ow)

        cfg = guild_config.get(str(guild.id), {})
        cfg.update({"interview_category": category.id, "apply_channel": apply_ch.id, "log_channel": log_ch.id})
        await guild_config.set(str(guild.id), cfg)

        await self.send_apply_panel(apply_ch)
        notes.append(f"✅ Entrevistas listas: {apply_ch.mention} y {log_ch.mention}")
        return notes

    async def send_apply_panel(self, channel: discord.TextChannel) -> None:
        from cogs.applications import ApplyPanelView  # import diferido para evitar ciclos

        # Borrar paneles antiguos del bot para no duplicar
        async for msg in channel.history(limit=20):
            if msg.author == channel.guild.me and msg.components:
                try:
                    await msg.delete()
                except discord.HTTPException:
                    pass

        e = embed(
            "🦖 Entrevista de acceso — Servidor ARK",
            "¡Bienvenido/a! Para entrar al servidor tienes que pasar una pequeña entrevista.\n\n"
            "**Cómo funciona:**\n"
            "1️⃣ Pulsa **Empezar entrevista** y responde el cuestionario.\n"
            "2️⃣ Se creará un canal privado donde el staff revisará tus respuestas.\n"
            "3️⃣ Si te aceptan, tendrás acceso a todo el servidor automáticamente.\n\n"
            "Responde con sinceridad. Las respuestas de broma se rechazan.",
        )
        e.set_footer(text="Solo puedes tener una solicitud abierta a la vez.")
        await channel.send(embed=e, view=ApplyPanelView())

    # ---------------------------------------------------------- server layout
    async def setup_server(self, guild: discord.Guild) -> list[str]:
        notes: list[str] = []
        applicant, staff, member = self._roles(guild)
        me = guild.me
        created = 0

        for cat_name, channels in SERVER_LAYOUT.items():
            ow = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                me: discord.PermissionOverwrite(view_channel=True, send_messages=True, connect=True, speak=True),
            }
            if applicant:
                ow[applicant] = discord.PermissionOverwrite(view_channel=False)
            if member:
                ow[member] = discord.PermissionOverwrite(view_channel=True, send_messages=True, connect=True, speak=True)
            if staff:
                ow[staff] = discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_messages=True,
                                                        connect=True, speak=True, move_members=True)
            category = await self._get_or_create_category(guild, cat_name, ow)

            for name, kind, read_only in channels:
                ch_ow = None
                if read_only and member:
                    ch_ow = dict(ow)
                    ch_ow[member] = discord.PermissionOverwrite(view_channel=True, send_messages=False,
                                                                add_reactions=True, read_message_history=True)
                ch = await self._get_or_create_channel(guild, category, name, kind, ch_ow)
                if ch_ow is None:
                    await ch.edit(sync_permissions=True)
                created += 1
                if name == "💤 AFK" and isinstance(ch, discord.VoiceChannel):
                    try:
                        await guild.edit(afk_channel=ch, afk_timeout=900)
                    except discord.HTTPException:
                        pass

        # Categoría staff
        st_ow = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            me: discord.PermissionOverwrite(view_channel=True, send_messages=True),
        }
        if staff:
            st_ow[staff] = discord.PermissionOverwrite(view_channel=True, send_messages=True, connect=True, speak=True)
        st_cat = await self._get_or_create_category(guild, STAFF_CATEGORY, st_ow)
        for name, kind in STAFF_CHANNELS:
            ch = await self._get_or_create_channel(guild, st_cat, name, kind)
            await ch.edit(sync_permissions=True)
            created += 1

        cfg = guild_config.get(str(guild.id), {})
        music = discord.utils.get(guild.text_channels, name="🎵-comandos-musica")
        if music:
            cfg["music_channel"] = music.id
        await guild_config.set(str(guild.id), cfg)

        notes.append(f"✅ Estructura ARK lista ({created} canales revisados/creados).")
        return notes

    async def lock_other_channels(self, guild: discord.Guild) -> list[str]:
        """Oculta a @everyone todas las categorías que no son de entrevistas y se las da al rol de miembro."""
        applicant, staff, member = self._roles(guild)
        if member is None:
            return ["❌ No encuentro el rol de miembro; no bloqueo nada."]
        count = 0
        for cat in guild.categories:
            if cat.name == INTERVIEW_CATEGORY:
                continue
            await cat.set_permissions(guild.default_role, view_channel=False, reason="ARK lock")
            await cat.set_permissions(member, view_channel=True, reason="ARK lock")
            if staff:
                await cat.set_permissions(staff, view_channel=True, reason="ARK lock")
            count += 1
        for ch in guild.channels:
            if ch.category is None and not isinstance(ch, discord.CategoryChannel):
                await ch.set_permissions(guild.default_role, view_channel=False, reason="ARK lock")
                await ch.set_permissions(member, view_channel=True, reason="ARK lock")
                count += 1
        return [f"🔒 {count} categorías/canales ocultos para quien no tenga el rol {member.mention}."]

    async def full_setup(self, guild: discord.Guild) -> list[str]:
        notes = await self.setup_interviews(guild)
        notes += await self.setup_server(guild)
        return notes

    # ------------------------------------------------------------- events
    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        if not config.AUTO_SETUP_ON_JOIN:
            return
        try:
            notes = await self.full_setup(guild)
            log.info("Setup automático en %s: %s", guild.name, notes)
            owner = guild.get_member(config.OWNER_ID) or await self.bot.fetch_user(config.OWNER_ID)
            try:
                await owner.send(embed=embed(f"Setup automático — {guild.name}", "\n".join(notes)))
            except discord.HTTPException:
                pass
        except discord.Forbidden:
            log.error("Sin permisos para configurar %s (dale Administrador al bot).", guild.name)

    # ------------------------------------------------------------ commands
    setup_group = app_commands.Group(name="setup", description="Configurar el servidor (solo owner)", guild_only=True)

    @setup_group.command(name="todo", description="Crea entrevistas + toda la estructura del servidor ARK")
    async def setup_all(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        notes = await self.full_setup(interaction.guild)
        await interaction.followup.send(embed=embed("Setup completado", "\n".join(notes)), ephemeral=True)

    @setup_group.command(name="entrevistas", description="Crea solo la categoría y canales de entrevistas")
    async def setup_interviews_cmd(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        notes = await self.setup_interviews(interaction.guild)
        await interaction.followup.send("\n".join(notes), ephemeral=True)

    @setup_group.command(name="servidor", description="Crea solo la estructura de canales ARK")
    async def setup_server_cmd(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        notes = await self.setup_server(interaction.guild)
        await interaction.followup.send("\n".join(notes), ephemeral=True)

    @setup_group.command(name="panel", description="Vuelve a enviar el panel de 'Empezar entrevista'")
    async def setup_panel(self, interaction: discord.Interaction, canal: discord.TextChannel | None = None):
        cfg = guild_config.get(str(interaction.guild_id), {})
        channel = canal or interaction.guild.get_channel(cfg.get("apply_channel", 0))
        if channel is None:
            return await interaction.response.send_message("No hay canal de solicitudes. Usa `/setup entrevistas`.",
                                                           ephemeral=True)
        await self.send_apply_panel(channel)
        await interaction.response.send_message(f"Panel enviado a {channel.mention}.", ephemeral=True)

    @setup_group.command(name="bloquear", description="Oculta TODAS las demás categorías a quien no sea miembro")
    async def setup_lock(self, interaction: discord.Interaction, confirmar: bool):
        if not confirmar:
            return await interaction.response.send_message("Pon `confirmar: True` para ejecutarlo.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        notes = await self.lock_other_channels(interaction.guild)
        await interaction.followup.send("\n".join(notes), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Setup(bot))
