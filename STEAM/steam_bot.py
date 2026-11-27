import asyncio
import threading
import configparser
import os
from pathlib import Path
from pyrogram import Client
import sys
import time

# ✅ FIX PARA PROYECTO UNIFICADO: Forzar la ruta de STEAMCMD para evitar ImportError
STEAMCMD_DIR = Path(__file__).resolve().parent
if str(STEAMCMD_DIR) not in sys.path:
    sys.path.insert(0, str(STEAMCMD_DIR))

# Limpiar módulos mal cargados de otros directorios
for mod in ("database", "steam_commands", "steam_engine", "steam_search"):
    if mod in sys.modules:
        del sys.modules[mod]

from steam_commands import register_handlers, enviar_mensaje_inicio

CONFIG_PATH = Path(__file__).resolve().parent / "steam_config.ini"
cfg = configparser.ConfigParser()
cfg.read(CONFIG_PATH, encoding="utf-8")


def _env_first(env_name: str, section: str, key: str, default, cast=str):
    """Prioriza variables de entorno (GitHub Secrets) y usa el INI como fallback."""
    raw = os.environ.get(env_name)
    if raw is not None and raw.strip() != "":
        try:
            return cast(raw.strip())
        except (ValueError, TypeError):
            return default
    try:
        if cast is int:
            return cfg.getint(section, key, fallback=default)
        if cast is float:
            return cfg.getfloat(section, key, fallback=default)
        return cfg.get(section, key, fallback=default)
    except Exception:
        return default


API_ID = _env_first("API_ID", "Telegram", "api_id", 0, int)
API_HASH = _env_first("API_HASH", "Telegram", "api_hash", "", str)
BOT_TOKEN = _env_first("BOT_TOKEN", "Telegram", "bot_token", "", str)
OWNER_ID = _env_first("OWNER_ID", "Telegram", "owner_id", 0, int)

# En GitHub Actions es preferible no persistir la sesión en disco.
# 1/true/yes/on  -> in_memory = True (no crea archivos .session)
# 0/false/no/off -> in_memory = False (crea archivos .session)
IN_MEMORY = os.environ.get("STEAM_SESSION_IN_MEMORY", "1").lower() in ("1", "true", "yes", "on")

_app_instance = None
_bot_loop = None
_stop_event = None
_bot_ready = threading.Event()


def _crear_app():
    return Client(
        "steam_bot_session",
        api_id=API_ID,
        api_hash=API_HASH,
        bot_token=BOT_TOKEN,
        workers=4,
        in_memory=IN_MEMORY,
    )


def iniciar_steam_bot():
    global _app_instance, _bot_loop, _stop_event
    print(f"[STEAM] Iniciando bot... (in_memory={IN_MEMORY})")

    if API_ID == 0 or not API_HASH or not BOT_TOKEN or OWNER_ID == 0:
        print("[STEAM][ERROR] Faltan credenciales: API_ID / API_HASH / BOT_TOKEN / OWNER_ID")
        print("[STEAM][ERROR] Configúralas como variables de entorno o en steam_config.ini")
        sys.exit(1)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _bot_loop = loop

    try:
        _app_instance = _crear_app()
        register_handlers(_app_instance, OWNER_ID)

        async def _start_and_idle():
            global _stop_event
            await _app_instance.start()
            print(f"[STEAM] Conectado. Admin: {OWNER_ID}")
            _bot_ready.set()
            await enviar_mensaje_inicio(_app_instance, OWNER_ID)
            _stop_event = asyncio.Event()
            await _stop_event.wait()

        loop.run_until_complete(_start_and_idle())

    except Exception as e:
        print(f"[STEAM][ERROR] {e}")
        _bot_ready.set()
        try:
            if _app_instance and _app_instance.is_connected:
                loop.run_until_complete(_app_instance.stop())
        except Exception:
            pass
        try:
            loop.close()
        except Exception:
            pass
        raise


def detener_steam_bot():
    global _app_instance, _bot_loop, _stop_event
    print("[STEAM] Deteniendo bot...")
    if _app_instance is None or _bot_loop is None:
        return
    try:
        fut = asyncio.run_coroutine_threadsafe(_app_instance.stop(), _bot_loop)
        fut.result(timeout=10)
    except Exception as e:
        print(f"[STEAM][ERROR] al detener cliente: {e}")
    try:
        if _stop_event is not None:
            _bot_loop.call_soon_threadsafe(_stop_event.set)
    except Exception:
        pass
    print("[STEAM] Bot detenido.")


if __name__ == "__main__":
    print("[INFO] Ejecutando Bot de Steam de forma independiente...")
    iniciar_steam_bot()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        print("\n[INFO] Deteniendo Bot de Steam...")
        detener_steam_bot()
        sys.exit(0)