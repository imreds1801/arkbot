"""Configuración central del bot. Todo se lee del archivo .env."""
import os

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int = 0) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value.isdigit() else default


def _int_list(name: str) -> list[int]:
    raw = os.getenv(name, "")
    return [int(x) for x in raw.replace(" ", "").split(",") if x.isdigit()]


TOKEN: str = os.getenv("DISCORD_TOKEN", "")

# Servidor donde se sincronizan los comandos al instante (opcional, recomendado)
GUILD_ID: int = _int("GUILD_ID")

# Único usuario que puede usar los comandos importantes (+ extras opcionales)
OWNER_ID: int = _int("OWNER_ID", 1194303340851515434)
EXTRA_ADMIN_IDS: list[int] = _int_list("EXTRA_ADMIN_IDS")

# Roles del sistema de entrevistas
APPLICANT_ROLE_ID: int = _int("APPLICANT_ROLE_ID", 1577707820801982636)  # ven los canales de entrevista
STAFF_ROLE_ID: int = _int("STAFF_ROLE_ID", 1577699472719347793)          # se les hace ping y revisan
MEMBER_ROLE_ID: int = _int("MEMBER_ROLE_ID", 1577707909771698288)        # acceso a todo el servidor

# Dar automáticamente el rol de aspirante al entrar al servidor
AUTO_APPLICANT_ROLE: bool = os.getenv("AUTO_APPLICANT_ROLE", "true").lower() == "true"

# Ejecutar el /setup automáticamente cuando el bot entra a un servidor
AUTO_SETUP_ON_JOIN: bool = os.getenv("AUTO_SETUP_ON_JOIN", "true").lower() == "true"

# Horas de espera tras un rechazo antes de poder volver a solicitar
REAPPLY_COOLDOWN_HOURS: int = _int("REAPPLY_COOLDOWN_HOURS", 24)

# Música
DEFAULT_VOLUME: int = _int("DEFAULT_VOLUME", 50)
MAX_QUEUE: int = _int("MAX_QUEUE", 100)
IDLE_DISCONNECT_SECONDS: int = _int("IDLE_DISCONNECT_SECONDS", 300)

EMBED_COLOR = 0xE67E22  # naranja ARK


def is_admin_id(user_id: int) -> bool:
    return user_id == OWNER_ID or user_id in EXTRA_ADMIN_IDS
