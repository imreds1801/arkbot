"""Sistema de entrevistas: cuestionario -> canal privado -> ping al staff -> aceptar/rechazar."""
import asyncio
import json
import logging
import re
import time
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

import config
from utils.checks import NotOwner, embed, is_staff
from utils.storage import applications, guild_config

log = logging.getLogger("ark.applications")

QUESTIONS_FILE = Path(__file__).resolve().parent.parent / "questions.json"
PAGE_SIZE = 5  # Discord permite máx. 5 campos por modal


def load_questions() -> list[dict]:
    return json.loads(QUESTIONS_FILE.read_text(encoding="utf-8"))


def app_key(guild_id: int, user_id: int) -> str:
    return f"{guild_id}:{user_id}"


# Respuestas a medias mientras el usuario rellena varias páginas (en memoria)
_drafts: dict[str, dict[str, str]] = {}


# ===================================================================== modals
class QuestionModal(discord.ui.Modal):
    def __init__(self, page: int, questions: list[dict]):
        total_pages = (len(questions) + PAGE_SIZE - 1) // PAGE_SIZE
        super().__init__(title=f"Entrevista ARK ({page + 1}/{total_pages})", timeout=900)
        self.page = page
        self.questions = questions
        self.total_pages = total_pages
        self.inputs: list[tuple[str, discord.ui.TextInput]] = []
        for q in questions[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
            ti = discord.ui.TextInput(
                label=q["label"][:45],
                placeholder=q.get("placeholder", "")[:100] or None,
                style=discord.TextStyle.paragraph if q.get("style") == "long" else discord.TextStyle.short,
                max_length=q.get("max_length", 400),
                required=q.get("required", True),
            )
            self.add_item(ti)
            self.inputs.append((q["label"], ti))

    async def on_submit(self, interaction: discord.Interaction):
        key = app_key(interaction.guild_id, interaction.user.id)
        draft = _drafts.setdefault(key, {})
        for label, ti in self.inputs:
            draft[label] = ti.value or "—"

        if self.page + 1 < self.total_pages:
            await interaction.response.send_message(
                f"✅ Parte {self.page + 1}/{self.total_pages} guardada. Pulsa para continuar:",
                view=ContinueView(self.page + 1, self.questions),
                ephemeral=True,
            )
            return

        cog: "Applications" = interaction.client.get_cog("Applications")
        await cog.submit_application(interaction, _drafts.pop(key, draft))

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Error en modal", exc_info=error)
        if not interaction.response.is_done():
            await interaction.response.send_message("❌ Ha ocurrido un error. Inténtalo de nuevo.", ephemeral=True)


class ContinueView(discord.ui.View):
    def __init__(self, page: int, questions: list[dict]):
        super().__init__(timeout=900)
        self.page = page
        self.questions = questions

    @discord.ui.button(label="Continuar", style=discord.ButtonStyle.primary, emoji="➡️")
    async def cont(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(QuestionModal(self.page, self.questions))


class RejectReasonModal(discord.ui.Modal, title="Rechazar solicitud"):
    reason = discord.ui.TextInput(label="Motivo (se le enviará al usuario)", style=discord.TextStyle.paragraph,
                                  max_length=500, required=True)

    def __init__(self, user_id: int):
        super().__init__(timeout=600)
        self.user_id = user_id

    async def on_submit(self, interaction: discord.Interaction):
        cog: "Applications" = interaction.client.get_cog("Applications")
        await cog.decide(interaction, self.user_id, accepted=False, reason=self.reason.value)


# ============================================================ persistent UI
class ApplyPanelView(discord.ui.View):
    """Botón fijo del canal de solicitudes. Persistente tras reinicios."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Empezar entrevista", style=discord.ButtonStyle.success, emoji="📝",
                       custom_id="ark:apply:start")
    async def start(self, interaction: discord.Interaction, _: discord.ui.Button):
        cog: "Applications" = interaction.client.get_cog("Applications")
        error = cog.can_apply(interaction.guild, interaction.user)
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        _drafts.pop(app_key(interaction.guild_id, interaction.user.id), None)
        await interaction.response.send_modal(QuestionModal(0, load_questions()))


class DecisionButton(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"ark:app:(?P<action>accept|reject):(?P<uid>\d+)"):
    """Botones Aceptar/Rechazar que siguen funcionando tras reiniciar el bot."""

    def __init__(self, action: str, user_id: int):
        accept = action == "accept"
        super().__init__(discord.ui.Button(
            label="Aceptar" if accept else "Rechazar",
            emoji="✅" if accept else "❌",
            style=discord.ButtonStyle.success if accept else discord.ButtonStyle.danger,
            custom_id=f"ark:app:{action}:{user_id}",
        ))
        self.action = action
        self.user_id = user_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(match["action"], int(match["uid"]))

    async def callback(self, interaction: discord.Interaction):
        if not is_staff(interaction.user):
            return await interaction.response.send_message("Solo el staff puede decidir.", ephemeral=True)
        if self.action == "reject":
            return await interaction.response.send_modal(RejectReasonModal(self.user_id))
        cog: "Applications" = interaction.client.get_cog("Applications")
        await cog.decide(interaction, self.user_id, accepted=True)


def decision_view(user_id: int) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(DecisionButton("accept", user_id))
    v.add_item(DecisionButton("reject", user_id))
    return v


# ======================================================================= cog
class Applications(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ------------------------------------------------------------ helpers
    def can_apply(self, guild: discord.Guild, member: discord.Member) -> str | None:
        if any(r.id == config.MEMBER_ROLE_ID for r in member.roles):
            return "✅ Ya eres miembro del servidor, no necesitas entrevista."
        data = applications.get(app_key(guild.id, member.id))
        if data:
            if data["status"] == "pending":
                ch = guild.get_channel(data.get("channel_id", 0))
                if ch:
                    return f"⏳ Ya tienes una solicitud abierta en {ch.mention}."
            if data["status"] == "rejected":
                wait = data["updated"] + config.REAPPLY_COOLDOWN_HOURS * 3600 - time.time()
                if wait > 0:
                    return f"⛔ Tu última solicitud fue rechazada. Podrás volver a intentarlo <t:{int(time.time() + wait)}:R>."
        return None

    async def staff_log(self, guild: discord.Guild, e: discord.Embed) -> None:
        cfg = guild_config.get(str(guild.id), {})
        ch = guild.get_channel(cfg.get("log_channel", 0))
        if ch:
            try:
                await ch.send(embed=e)
            except discord.HTTPException:
                pass

    # ------------------------------------------------------------ submit
    async def submit_application(self, interaction: discord.Interaction, answers: dict[str, str]):
        guild = interaction.guild
        user = interaction.user
        await interaction.response.defer(ephemeral=True, thinking=True)

        error = self.can_apply(guild, user)
        if error:
            return await interaction.followup.send(error, ephemeral=True)

        cfg = guild_config.get(str(guild.id), {})
        category = guild.get_channel(cfg.get("interview_category", 0))
        staff = guild.get_role(config.STAFF_ROLE_ID)

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True,
                                                  embed_links=True, read_message_history=True),
            user: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True,
                                              read_message_history=True),
        }
        if staff:
            overwrites[staff] = discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                            read_message_history=True)
        applicant_role = guild.get_role(config.APPLICANT_ROLE_ID)
        if applicant_role:
            overwrites[applicant_role] = discord.PermissionOverwrite(view_channel=False)

        safe_name = re.sub(r"[^a-z0-9-]", "", user.name.lower())[:20] or str(user.id)
        try:
            channel = await guild.create_text_channel(
                f"entrevista-{safe_name}",
                category=category if isinstance(category, discord.CategoryChannel) else None,
                overwrites=overwrites,
                topic=f"Entrevista de {user} ({user.id})",
                reason="Nueva solicitud ARK",
            )
        except discord.Forbidden:
            return await interaction.followup.send("❌ El bot no tiene permisos para crear canales. Avisa al staff.",
                                                   ephemeral=True)

        e = embed(f"📝 Solicitud de {user.display_name}", f"**Usuario:** {user.mention} (`{user.id}`)\n"
                  f"**Cuenta creada:** <t:{int(user.created_at.timestamp())}:R>")
        e.set_thumbnail(url=user.display_avatar.url)
        for q, a in answers.items():
            e.add_field(name=q[:256], value=a[:1024] or "—", inline=False)
        e.set_footer(text="Estado: pendiente")

        ping = staff.mention if staff else ""
        msg = await channel.send(
            content=f"{ping} nueva entrevista de {user.mention}",
            embed=e,
            view=decision_view(user.id),
            allowed_mentions=discord.AllowedMentions(roles=True, users=True),
        )
        await channel.send(f"{user.mention}, el staff revisará tu solicitud aquí. Puede que te hagan alguna "
                           f"pregunta más en este canal, estate atento/a. 👀")

        await applications.set(app_key(guild.id, user.id), {
            "status": "pending",
            "channel_id": channel.id,
            "message_id": msg.id,
            "answers": answers,
            "updated": time.time(),
        })

        log_e = embed("📥 Nueva solicitud", f"{user.mention} → {channel.mention}")
        await self.staff_log(guild, log_e)
        await interaction.followup.send(f"✅ ¡Solicitud enviada! Sigue el proceso en {channel.mention}.", ephemeral=True)

    # ------------------------------------------------------------ decide
    async def decide(self, interaction: discord.Interaction, user_id: int, accepted: bool, reason: str = ""):
        guild = interaction.guild
        key = app_key(guild.id, user_id)
        data = applications.get(key)
        if not data or data["status"] != "pending":
            return await interaction.response.send_message("Esta solicitud ya fue resuelta.", ephemeral=True)

        await interaction.response.defer()
        member = guild.get_member(user_id)
        if member is None:
            try:
                member = await guild.fetch_member(user_id)
            except discord.NotFound:
                member = None

        role_error = ""
        if accepted and member:
            member_role = guild.get_role(config.MEMBER_ROLE_ID)
            applicant_role = guild.get_role(config.APPLICANT_ROLE_ID)
            try:
                if member_role:
                    await member.add_roles(member_role, reason=f"Aceptado por {interaction.user}")
                if applicant_role and applicant_role in member.roles:
                    await member.remove_roles(applicant_role, reason="Entrevista aceptada")
            except discord.Forbidden:
                role_error = ("\n⚠️ No pude dar el rol: el rol del bot debe estar **por encima** "
                              "del rol de miembro en Ajustes → Roles.")

        data.update({"status": "accepted" if accepted else "rejected", "updated": time.time(),
                     "reviewer": interaction.user.id, "reason": reason})
        await applications.set(key, data)

        # Actualizar el embed original y quitar botones
        try:
            msg = await interaction.channel.fetch_message(data["message_id"])
            e = msg.embeds[0]
            e.color = discord.Color.green() if accepted else discord.Color.red()
            e.set_footer(text=f"{'ACEPTADA' if accepted else 'RECHAZADA'} por {interaction.user}")
            if reason:
                e.add_field(name="Motivo del rechazo", value=reason[:1024], inline=False)
            await msg.edit(embed=e, view=None)
        except (discord.HTTPException, IndexError, KeyError):
            pass

        # DM al usuario
        if member:
            try:
                if accepted:
                    await member.send(embed=embed("✅ ¡Has sido aceptado/a!",
                                                  f"Ya tienes acceso completo a **{guild.name}**. ¡Bienvenido/a! 🦖",
                                                  discord.Color.green().value))
                else:
                    await member.send(embed=embed("❌ Solicitud rechazada",
                                                  f"Tu solicitud en **{guild.name}** fue rechazada.\n\n"
                                                  f"**Motivo:** {reason}\n\nPodrás volver a intentarlo en "
                                                  f"{config.REAPPLY_COOLDOWN_HOURS}h.",
                                                  discord.Color.red().value))
            except discord.HTTPException:
                pass

        verdict = "✅ **ACEPTADA**" if accepted else "❌ **RECHAZADA**"
        await interaction.followup.send(f"{verdict} por {interaction.user.mention}.{role_error}\n"
                                        f"Este canal se borrará en 30 segundos.")

        await self.staff_log(guild, embed(
            "Solicitud " + ("aceptada" if accepted else "rechazada"),
            f"<@{user_id}> — revisada por {interaction.user.mention}" + (f"\n**Motivo:** {reason}" if reason else ""),
            (discord.Color.green() if accepted else discord.Color.red()).value,
        ))

        await asyncio.sleep(30)
        try:
            await interaction.channel.delete(reason="Entrevista resuelta")
        except discord.HTTPException:
            pass

    # ------------------------------------------------------------ events
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if not config.AUTO_APPLICANT_ROLE or member.bot:
            return
        role = member.guild.get_role(config.APPLICANT_ROLE_ID)
        if role:
            try:
                await member.add_roles(role, reason="Nuevo miembro: pendiente de entrevista")
            except discord.Forbidden:
                log.warning("No puedo dar el rol de aspirante (jerarquía de roles).")

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        """Si alguien se va con una entrevista abierta, cerrarla."""
        key = app_key(member.guild.id, member.id)
        data = applications.get(key)
        if data and data["status"] == "pending":
            ch = member.guild.get_channel(data.get("channel_id", 0))
            if ch:
                try:
                    await ch.delete(reason="El aspirante abandonó el servidor")
                except discord.HTTPException:
                    pass
            await applications.delete(key)

    # ------------------------------------------------------------ commands (owner)
    solicitud = app_commands.Group(name="solicitud", description="Gestionar solicitudes (solo owner)",
                                   guild_only=True)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:  # type: ignore[override]
        if config.is_admin_id(interaction.user.id):
            return True
        raise NotOwner("No tienes permiso para usar este comando.")

    @solicitud.command(name="reset", description="Borra el historial/cooldown de un usuario para que pueda volver a solicitar")
    async def reset(self, interaction: discord.Interaction, usuario: discord.Member):
        await applications.delete(app_key(interaction.guild_id, usuario.id))
        await interaction.response.send_message(f"Historial de {usuario.mention} borrado.", ephemeral=True)

    @solicitud.command(name="ver", description="Ver el estado de la solicitud de un usuario")
    async def view(self, interaction: discord.Interaction, usuario: discord.Member):
        data = applications.get(app_key(interaction.guild_id, usuario.id))
        if not data:
            return await interaction.response.send_message("Sin solicitudes.", ephemeral=True)
        e = embed(f"Solicitud de {usuario.display_name}", f"**Estado:** {data['status']}\n"
                  f"**Última actualización:** <t:{int(data['updated'])}:R>")
        for q, a in data.get("answers", {}).items():
            e.add_field(name=q[:256], value=a[:1024], inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)

    @solicitud.command(name="aceptar", description="Aceptar directamente a un usuario (sin entrevista)")
    async def force_accept(self, interaction: discord.Interaction, usuario: discord.Member):
        role = interaction.guild.get_role(config.MEMBER_ROLE_ID)
        applicant = interaction.guild.get_role(config.APPLICANT_ROLE_ID)
        if role is None:
            return await interaction.response.send_message("No encuentro el rol de miembro.", ephemeral=True)
        await usuario.add_roles(role, reason=f"Aceptado manualmente por {interaction.user}")
        if applicant and applicant in usuario.roles:
            await usuario.remove_roles(applicant)
        await interaction.response.send_message(f"✅ {usuario.mention} aceptado.", ephemeral=True)


async def setup(bot: commands.Bot):
    bot.add_dynamic_items(DecisionButton)
    bot.add_view(ApplyPanelView())
    await bot.add_cog(Applications(bot))
