# 🦖 ARK Discord Bot

Bot de Discord en Python (discord.py 2.7) para un servidor de **ARK: Survival**:

- 📝 **Entrevistas de acceso**: cuestionario en 2 formularios → canal privado por aspirante → ping al staff → botones **Aceptar / Rechazar** → rol de miembro automático.
- ⚙️ **Setup automático**: al entrar al servidor crea la categoría de entrevistas y toda la estructura de canales ARK con permisos.
- 🎵 **Música**: YouTube/SoundCloud/búsqueda, cola, playlists, loop, volumen, shuffle y botones de control.
- 🔨 **Administración** (solo el owner): ban, kick, timeout, clear, lock, crear/borrar/editar canales, categorías y roles, anuncios.

## Roles

| Variable | ID por defecto | Función |
|---|---|---|
| `APPLICANT_ROLE_ID` | `1577707820801982636` | Aspirantes: solo ven el canal de solicitudes. Se da al entrar al servidor. |
| `STAFF_ROLE_ID` | `1577699472719347793` | Staff: recibe el ping y acepta/rechaza. |
| `MEMBER_ROLE_ID` | `1577707909771698288` | Aceptados: acceso a todos los canales. |
| `OWNER_ID` | `1194303340851515434` | Único usuario con comandos de setup/moderación. |

## Instalación

1. **Crear el bot** en <https://discord.com/developers/applications> → *Bot* → copia el token.
   - Activa **Server Members Intent** (Privileged Gateway Intents).
2. **Invitarlo** desde *OAuth2 → URL Generator* con scopes `bot` + `applications.commands` y permiso **Administrator**.
3. En Discord, **arrastra el rol del bot por encima** de los roles de aspirante y miembro (Ajustes → Roles). Si no, no podrá darlos.
4. Requisitos: Python 3.10+ y **FFmpeg** en el PATH (Windows: `winget install ffmpeg`).
5. Configuración:
   ```bash
   cp .env.example .env      # en Windows: copy .env.example .env
   # edita .env y pon DISCORD_TOKEN y GUILD_ID
   pip install -r requirements.txt
   python bot.py
   ```
   En Windows puedes usar `start.bat`, que crea el entorno virtual solo.

Con Docker:
```bash
docker build -t ark-bot .
docker run -d --env-file .env -v $(pwd)/data:/app/data --name ark-bot ark-bot
```

## Primer arranque

Si el bot ya estaba en el servidor, ejecuta **`/setup todo`**. Crea:

- `📋 ENTREVISTAS` → `#📝-solicitar-acceso` (panel con botón) y `#📥-solicitudes-staff` (logs)
- `📢 INFORMACIÓN`, `💬 COMUNIDAD`, `🦖 ARK`, `🎵 MÚSICA`, `🔊 VOZ` (solo para miembros)
- `🛡️ STAFF` (solo staff)

Es idempotente: si lo repites, reutiliza los canales que ya existen y corrige permisos.
`/setup bloquear confirmar:True` oculta además **todas** las categorías que ya tuvieras a quien no sea miembro.

## Flujo de la entrevista

1. El usuario entra → recibe el rol de aspirante → solo ve `#📝-solicitar-acceso`.
2. Pulsa **Empezar entrevista** → rellena 2 formularios (preguntas en `questions.json`).
3. El bot crea `#entrevista-usuario` (solo lo ven él y el staff) y **hace ping al rol de staff**.
4. El staff puede preguntar más cosas en ese canal y pulsa:
   - ✅ **Aceptar** → se le da el rol de miembro, se quita el de aspirante, MD de bienvenida.
   - ❌ **Rechazar** → se pide un motivo, se le envía por MD y tiene cooldown (24h por defecto).
5. El canal se borra a los 30 s y queda registro en `#📥-solicitudes-staff`.

Los botones siguen funcionando aunque reinicies el bot.

### Cambiar las preguntas
Edita `questions.json` (máx. 45 caracteres por pregunta; de 5 en 5 se crea un formulario nuevo). No hace falta tocar código.

## Restringir la visibilidad de los comandos
Los comandos de admin ya rechazan a cualquiera que no sea el owner. Si además quieres que **ni siquiera los vean**, ve a
*Ajustes del servidor → Integraciones → (tu bot)* y limita cada comando a tu usuario.

## Estructura

```
bot.py               arranque, errores, /ayuda
config.py            lectura del .env
questions.json       preguntas de la entrevista
cogs/setup.py        creación de canales y permisos
cogs/applications.py entrevistas
cogs/music.py        música
cogs/admin.py        moderación y gestión
utils/               permisos y guardado JSON
data/                datos guardados (no se sube a git)
```

## Notas sobre la música
YouTube cambia su sistema a menudo. Si deja de sonar, actualiza yt-dlp: `pip install -U yt-dlp`.
