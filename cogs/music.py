"""Música con yt-dlp + FFmpeg. Cola por servidor, loop, volumen, shuffle y controles con botones."""
import asyncio
import logging
import random
from dataclasses import dataclass

import discord
import yt_dlp
from discord import app_commands
from discord.ext import commands

import config
from utils.checks import embed

log = logging.getLogger("ark.music")

YTDL_SEARCH_OPTS = {
    "format": "bestaudio/best",
    "quiet": True,
    "no_warnings": True,
    "default_search": "ytsearch",
    "extract_flat": "in_playlist",
    "noplaylist": False,
    "source_address": "0.0.0.0",
}
YTDL_STREAM_OPTS = {
    "format": "bestaudio/best",
    "quiet": True,
    "no_warnings": True,
    "noplaylist": True,
    "source_address": "0.0.0.0",
}
FFMPEG_OPTS = {
    "before_options": "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -nostdin",
    "options": "-vn",
}


@dataclass
class Track:
    title: str
    url: str
    duration: int | None
    requester: discord.abc.User
    thumbnail: str | None = None

    @property
    def pretty_duration(self) -> str:
        if not self.duration:
            return "🔴 directo"
        m, s = divmod(int(self.duration), 60)
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


async def search_tracks(query: str, requester: discord.abc.User) -> list[Track]:
    """Devuelve una o varias canciones (si es playlist) para una búsqueda o URL."""
    loop = asyncio.get_running_loop()
    if not query.startswith(("http://", "https://")):
        query = f"ytsearch1:{query}"

    def _extract():
        with yt_dlp.YoutubeDL(YTDL_SEARCH_OPTS) as ydl:
            return ydl.extract_info(query, download=False)

    info = await loop.run_in_executor(None, _extract)
    if info is None:
        return []
    entries = info.get("entries") or [info]
    tracks = []
    for e in entries:
        if not e:
            continue
        url = e.get("webpage_url") or e.get("url")
        if url and not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={url}"
        thumb = e.get("thumbnail") or (e.get("thumbnails") or [{}])[-1].get("url")
        tracks.append(Track(e.get("title", "Desconocido"), url, e.get("duration"), requester, thumb))
    return tracks


async def resolve_stream(track: Track) -> str:
    """Obtiene la URL de audio real justo antes de reproducir (caduca a las pocas horas)."""
    loop = asyncio.get_running_loop()

    def _extract():
        with yt_dlp.YoutubeDL(YTDL_STREAM_OPTS) as ydl:
            return ydl.extract_info(track.url, download=False)

    info = await loop.run_in_executor(None, _extract)
    if "entries" in info:
        info = info["entries"][0]
    track.title = info.get("title", track.title)
    track.duration = info.get("duration", track.duration)
    track.thumbnail = info.get("thumbnail", track.thumbnail)
    return info["url"]


class GuildPlayer:
    def __init__(self, bot: commands.Bot, guild: discord.Guild):
        self.bot = bot
        self.guild = guild
        self.queue: list[Track] = []
        self.current: Track | None = None
        self.volume = config.DEFAULT_VOLUME / 100
        self.loop_mode = "off"  # off | cancion | cola
        self.text_channel: discord.abc.Messageable | None = None
        self._skip = False
        self._idle_task: asyncio.Task | None = None

    @property
    def vc(self) -> discord.VoiceClient | None:
        return self.guild.voice_client  # type: ignore[return-value]

    async def play_next(self) -> None:
        vc = self.vc
        if vc is None or not vc.is_connected():
            return

        if self.current:
            if self.loop_mode == "cancion" and not self._skip:
                self.queue.insert(0, self.current)
            elif self.loop_mode == "cola":
                self.queue.append(self.current)
        self._skip = False

        if not self.queue:
            self.current = None
            self._start_idle_timer()
            return

        self._cancel_idle_timer()
        track = self.queue.pop(0)
        self.current = track
        try:
            stream = await resolve_stream(track)
        except Exception as exc:  # noqa: BLE001
            log.warning("No se pudo reproducir %s: %s", track.url, exc)
            if self.text_channel:
                await self.text_channel.send(f"⚠️ No pude reproducir **{track.title}**, salto a la siguiente.")
            self.current = None
            return await self.play_next()

        source = discord.PCMVolumeTransformer(discord.FFmpegPCMAudio(stream, **FFMPEG_OPTS), volume=self.volume)

        def _after(err: Exception | None):
            if err:
                log.error("Error de reproducción: %s", err)
            asyncio.run_coroutine_threadsafe(self.play_next(), self.bot.loop)

        vc.play(source, after=_after)
        if self.text_channel:
            await self.text_channel.send(embed=self.now_playing_embed(), view=PlayerControls(self))

    def now_playing_embed(self) -> discord.Embed:
        t = self.current
        if t is None:
            return embed("🎵 Nada sonando")
        e = embed("🎶 Reproduciendo", f"**[{t.title}]({t.url})**")
        e.add_field(name="Duración", value=t.pretty_duration)
        e.add_field(name="Pedida por", value=t.requester.mention)
        e.add_field(name="Loop", value=self.loop_mode)
        e.add_field(name="Volumen", value=f"{int(self.volume * 100)}%")
        e.add_field(name="En cola", value=str(len(self.queue)))
        if t.thumbnail:
            e.set_thumbnail(url=t.thumbnail)
        return e

    def skip(self) -> None:
        self._skip = True
        if self.vc:
            self.vc.stop()

    async def stop(self) -> None:
        self.queue.clear()
        self.current = None
        self.loop_mode = "off"
        if self.vc:
            self.vc.stop()

    def set_volume(self, vol: int) -> None:
        self.volume = max(0, min(vol, 150)) / 100
        if self.vc and isinstance(self.vc.source, discord.PCMVolumeTransformer):
            self.vc.source.volume = self.volume

    def _start_idle_timer(self) -> None:
        self._cancel_idle_timer()
        self._idle_task = self.bot.loop.create_task(self._idle_disconnect())

    def _cancel_idle_timer(self) -> None:
        if self._idle_task and not self._idle_task.done():
            self._idle_task.cancel()

    async def _idle_disconnect(self) -> None:
        await asyncio.sleep(config.IDLE_DISCONNECT_SECONDS)
        if self.vc and not self.vc.is_playing() and not self.vc.is_paused():
            await self.vc.disconnect()
            if self.text_channel:
                await self.text_channel.send("👋 Me desconecto por inactividad.")


class PlayerControls(discord.ui.View):
    def __init__(self, player: GuildPlayer):
        super().__init__(timeout=3600)
        self.player = player

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        vc = self.player.vc
        if not vc or not isinstance(interaction.user, discord.Member) or interaction.user.voice is None \
                or interaction.user.voice.channel != vc.channel:
            await interaction.response.send_message("Tienes que estar en mi canal de voz.", ephemeral=True)
            return False
        return True

    @discord.ui.button(emoji="⏯️", style=discord.ButtonStyle.secondary)
    async def pause_resume(self, interaction: discord.Interaction, _):
        vc = self.player.vc
        if vc.is_paused():
            vc.resume()
            await interaction.response.send_message("▶️ Reanudado", ephemeral=True)
        else:
            vc.pause()
            await interaction.response.send_message("⏸️ Pausado", ephemeral=True)

    @discord.ui.button(emoji="⏭️", style=discord.ButtonStyle.primary)
    async def skip(self, interaction: discord.Interaction, _):
        self.player.skip()
        await interaction.response.send_message(f"⏭️ Saltada por {interaction.user.mention}")

    @discord.ui.button(emoji="🔁", style=discord.ButtonStyle.secondary)
    async def loop(self, interaction: discord.Interaction, _):
        order = ["off", "cancion", "cola"]
        self.player.loop_mode = order[(order.index(self.player.loop_mode) + 1) % 3]
        await interaction.response.send_message(f"🔁 Loop: **{self.player.loop_mode}**", ephemeral=True)

    @discord.ui.button(emoji="⏹️", style=discord.ButtonStyle.danger)
    async def stop(self, interaction: discord.Interaction, _):
        await self.player.stop()
        await interaction.response.send_message(f"⏹️ Música parada por {interaction.user.mention}")


class Music(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.players: dict[int, GuildPlayer] = {}

    def get_player(self, guild: discord.Guild) -> GuildPlayer:
        if guild.id not in self.players:
            self.players[guild.id] = GuildPlayer(self.bot, guild)
        return self.players[guild.id]

    async def ensure_voice(self, interaction: discord.Interaction, connect: bool = False) -> discord.VoiceClient | None:
        user = interaction.user
        if not isinstance(user, discord.Member) or user.voice is None or user.voice.channel is None:
            await interaction.followup.send("❌ Entra primero a un canal de voz.", ephemeral=True)
            return None
        vc = interaction.guild.voice_client
        if vc is None:
            if not connect:
                await interaction.followup.send("❌ No estoy en ningún canal de voz.", ephemeral=True)
                return None
            return await user.voice.channel.connect(self_deaf=True)
        if vc.channel != user.voice.channel:
            if vc.is_playing() and connect:
                await interaction.followup.send("❌ Ya estoy poniendo música en otro canal.", ephemeral=True)
                return None
            if not connect:
                await interaction.followup.send("❌ Tienes que estar en mi canal de voz.", ephemeral=True)
                return None
            await vc.move_to(user.voice.channel)
        return vc  # type: ignore[return-value]

    # ------------------------------------------------------------------ cmds
    @app_commands.command(name="play", description="Reproduce una canción o playlist (YouTube, SoundCloud, URL o búsqueda)")
    @app_commands.describe(busqueda="Nombre de la canción o enlace")
    @app_commands.guild_only()
    async def play(self, interaction: discord.Interaction, busqueda: str):
        await interaction.response.defer(thinking=True)
        vc = await self.ensure_voice(interaction, connect=True)
        if vc is None:
            return
        player = self.get_player(interaction.guild)
        player.text_channel = interaction.channel

        try:
            tracks = await search_tracks(busqueda, interaction.user)
        except Exception as exc:  # noqa: BLE001
            log.warning("Búsqueda fallida: %s", exc)
            return await interaction.followup.send("❌ No encontré nada con esa búsqueda.")
        if not tracks:
            return await interaction.followup.send("❌ No encontré nada con esa búsqueda.")

        space = config.MAX_QUEUE - len(player.queue)
        tracks = tracks[:max(space, 0)]
        if not tracks:
            return await interaction.followup.send(f"❌ La cola está llena ({config.MAX_QUEUE}).")
        player.queue.extend(tracks)

        if len(tracks) == 1:
            await interaction.followup.send(embed=embed("➕ Añadida a la cola",
                                                        f"**[{tracks[0].title}]({tracks[0].url})** "
                                                        f"`{tracks[0].pretty_duration}`"))
        else:
            await interaction.followup.send(embed=embed("➕ Playlist añadida", f"**{len(tracks)}** canciones."))

        if not vc.is_playing() and not vc.is_paused() and player.current is None:
            await player.play_next()

    @app_commands.command(name="skip", description="Salta la canción actual")
    @app_commands.guild_only()
    async def skip(self, interaction: discord.Interaction):
        await interaction.response.defer()
        if await self.ensure_voice(interaction) is None:
            return
        self.get_player(interaction.guild).skip()
        await interaction.followup.send("⏭️ Saltada.")

    @app_commands.command(name="pause", description="Pausa la música")
    @app_commands.guild_only()
    async def pause(self, interaction: discord.Interaction):
        await interaction.response.defer()
        vc = await self.ensure_voice(interaction)
        if vc and vc.is_playing():
            vc.pause()
            await interaction.followup.send("⏸️ Pausado.")
        elif vc:
            await interaction.followup.send("No hay nada sonando.")

    @app_commands.command(name="resume", description="Reanuda la música")
    @app_commands.guild_only()
    async def resume(self, interaction: discord.Interaction):
        await interaction.response.defer()
        vc = await self.ensure_voice(interaction)
        if vc and vc.is_paused():
            vc.resume()
            await interaction.followup.send("▶️ Reanudado.")
        elif vc:
            await interaction.followup.send("No está pausado.")

    @app_commands.command(name="stop", description="Para la música y vacía la cola")
    @app_commands.guild_only()
    async def stop(self, interaction: discord.Interaction):
        await interaction.response.defer()
        if await self.ensure_voice(interaction) is None:
            return
        await self.get_player(interaction.guild).stop()
        await interaction.followup.send("⏹️ Música parada y cola vaciada.")

    @app_commands.command(name="leave", description="Desconecta el bot del canal de voz")
    @app_commands.guild_only()
    async def leave(self, interaction: discord.Interaction):
        await interaction.response.defer()
        vc = await self.ensure_voice(interaction)
        if vc is None:
            return
        await self.get_player(interaction.guild).stop()
        await vc.disconnect()
        self.players.pop(interaction.guild_id, None)
        await interaction.followup.send("👋 Desconectado.")

    @app_commands.command(name="queue", description="Muestra la cola de reproducción")
    @app_commands.guild_only()
    async def queue(self, interaction: discord.Interaction, pagina: app_commands.Range[int, 1, 50] = 1):
        player = self.get_player(interaction.guild)
        if not player.current and not player.queue:
            return await interaction.response.send_message("📭 La cola está vacía.", ephemeral=True)
        per_page = 10
        start = (pagina - 1) * per_page
        lines = [f"`{i + 1}.` [{t.title[:60]}]({t.url}) `{t.pretty_duration}`"
                 for i, t in enumerate(player.queue[start:start + per_page], start=start)]
        desc = ""
        if player.current:
            desc += f"**Sonando:** [{player.current.title}]({player.current.url})\n\n"
        desc += "\n".join(lines) or "*Nada más en cola.*"
        total_pages = max(1, (len(player.queue) + per_page - 1) // per_page)
        e = embed("📜 Cola", desc)
        e.set_footer(text=f"Página {pagina}/{total_pages} · {len(player.queue)} canciones · loop: {player.loop_mode}")
        await interaction.response.send_message(embed=e)

    @app_commands.command(name="nowplaying", description="Muestra la canción que está sonando")
    @app_commands.guild_only()
    async def nowplaying(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        await interaction.response.send_message(embed=player.now_playing_embed(),
                                                view=PlayerControls(player) if player.current else discord.utils.MISSING)

    @app_commands.command(name="volume", description="Cambia el volumen (0-150)")
    @app_commands.guild_only()
    async def volume(self, interaction: discord.Interaction, volumen: app_commands.Range[int, 0, 150]):
        await interaction.response.defer()
        if await self.ensure_voice(interaction) is None:
            return
        self.get_player(interaction.guild).set_volume(volumen)
        await interaction.followup.send(f"🔊 Volumen: **{volumen}%**")

    @app_commands.command(name="loop", description="Modo de repetición")
    @app_commands.choices(modo=[
        app_commands.Choice(name="Desactivado", value="off"),
        app_commands.Choice(name="Canción actual", value="cancion"),
        app_commands.Choice(name="Toda la cola", value="cola"),
    ])
    @app_commands.guild_only()
    async def loop(self, interaction: discord.Interaction, modo: app_commands.Choice[str]):
        self.get_player(interaction.guild).loop_mode = modo.value
        await interaction.response.send_message(f"🔁 Loop: **{modo.name}**")

    @app_commands.command(name="shuffle", description="Mezcla la cola")
    @app_commands.guild_only()
    async def shuffle(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        random.shuffle(player.queue)
        await interaction.response.send_message("🔀 Cola mezclada.")

    @app_commands.command(name="remove", description="Quita una canción de la cola por su posición")
    @app_commands.guild_only()
    async def remove(self, interaction: discord.Interaction, posicion: app_commands.Range[int, 1, 500]):
        player = self.get_player(interaction.guild)
        if posicion > len(player.queue):
            return await interaction.response.send_message("Posición inválida.", ephemeral=True)
        t = player.queue.pop(posicion - 1)
        await interaction.response.send_message(f"🗑️ Quitada: **{t.title}**")

    @app_commands.command(name="clearqueue", description="Vacía la cola sin parar la canción actual")
    @app_commands.guild_only()
    async def clearqueue(self, interaction: discord.Interaction):
        self.get_player(interaction.guild).queue.clear()
        await interaction.response.send_message("🧹 Cola vaciada.")

    # ------------------------------------------------------------------ events
    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after):
        vc = member.guild.voice_client
        if vc is None:
            return
        # Si el bot se queda solo en el canal, se va a los 60 s
        if before.channel == vc.channel and len([m for m in vc.channel.members if not m.bot]) == 0:
            await asyncio.sleep(60)
            if vc.is_connected() and len([m for m in vc.channel.members if not m.bot]) == 0:
                player = self.players.pop(member.guild.id, None)
                if player:
                    await player.stop()
                await vc.disconnect()


async def setup(bot: commands.Bot):
    await bot.add_cog(Music(bot))
