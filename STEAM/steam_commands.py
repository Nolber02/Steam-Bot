import os
import re
import asyncio
import time
import urllib.request
import sqlite3
from pyrogram import Client, filters
from pyrogram.types import (
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    InlineQueryResultArticle,
    InputTextMessageContent,
    LinkPreviewOptions,
)
from pyrogram import enums

from database import (
    guardar_cuenta, obtener_cuenta, eliminar_cuenta,
    agregar_cuenta_pool, eliminar_cuenta_pool, listar_cuentas_pool,
    marcar_cuenta_usada, desactivar_cuenta_pool, activar_cuenta_pool, DB_PATH
)
from steam_engine import (
    procesar_juego, procesar_mod, limpiar_todo,
    obtener_espacio_libre_gb, MAX_GAME_SIZE_GB, ZIP_PART_MB, TEMP_DIR,
    _obtener_info_mod, _obtener_detalles_varios_mods
)
from steam_search import (
    buscar_juegos_steam, obtener_detalles_juego_cached,
    buscar_mods_workshop, resolver_appid, obtener_dlcs_juego
)

_pending_2fa_future = None
_last_progress_edit_time = 0
_last_progress_percent = -1
_last_progress_text = ""
_active_downloads = {}


def _tamaño_temp_gb() -> float:
    if not TEMP_DIR.exists():
        return 0.0
    return sum(
        f.stat().st_size
        for f in TEMP_DIR.rglob("*")
        if f.is_file()
    ) / (1024 ** 3)


def _borrar_zip(path: str):
    try:
        os.remove(path)
    except Exception:
        pass


def _make_progress_bar(percent: float, length: int = 12) -> str:
    percent = max(0.0, min(100.0, percent))
    filled = int(length * percent / 100)
    return "▰" * filled + "▱" * (length - filled)


def _format_size(bytes_size):
    if bytes_size < 1024:
        return f"{bytes_size} B"
    elif bytes_size < 1024 ** 2:
        return f"{bytes_size / 1024:.1f} KB"
    else:
        return f"{bytes_size / (1024 ** 2):.1f} MB"


def _formatear_error_cuentas(msg: str) -> str:
    if "contraseña incorrecta" in msg.lower():
        cuentas_con_error = re.findall(
            r"• `([^`]+)`:[^\n]*contraseña incorrecta",
            msg,
            re.IGNORECASE,
        )

        if cuentas_con_error:
            comandos = "\n".join(
                f"`/delcuenta {nombre}`"
                for nombre in dict.fromkeys(cuentas_con_error)
            )
            return (
                msg
                + "\n\n🔑 Contraseña incorrecta. "
                "Puedes eliminar la cuenta del pool con:\n"
                + comandos
            )

        return (
            msg
            + "\n\n🔑 Contraseña incorrecta. "
            "Usa `/delcuenta <nombre de cuenta>` "
            "para eliminarla del pool."
        )

    palabras_clave = [
        "Steam Guard",
        "licencia",
        "acceso disponible",
        "Tiempo de espera",
        "Todas las cuentas fallaron",
        "Error de cuenta",
        "Error de Steam",
        "Error:",
    ]

    if any(palabra.lower() in msg.lower() for palabra in palabras_clave):
        nombre_cuenta = ""
        match = re.search(r"• `([^`]+)`:", msg)

        if match:
            nombre_cuenta = match.group(1)

        tip = "\n\n💡 **Tip:** Revisa el estado con `/cuentas`."
        if nombre_cuenta:
            tip += (
                f" Si `{nombre_cuenta}` está rota, usa "
                f"`/delcuenta {nombre_cuenta}` o "
                f"`/offcuenta {nombre_cuenta}`."
            )
        else:
            tip += (
                " Si una cuenta está rota, usa "
                "`/delcuenta <usuario>` para eliminarla."
            )

        return msg + tip

    return msg


def _obtener_app_id_de_mod(workshop_id: str) -> str:
    url = (
        "https://steamcommunity.com/sharedfiles/"
        f"filedetails/?id={workshop_id}"
    )
    try:
        time.sleep(1.5)
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
            },
        )
        with urllib.request.urlopen(req, timeout=15) as response:
            html = response.read().decode("utf-8")

            match = re.search(r"steamcommunity\.com/app/(\d+)", html)
            if match:
                return match.group(1)

            match_breadcrumb = re.search(
                r'<div class="breadcrumbs">.*?'
                r'href="https://store\.steampowered\.com/app/(\d+)/',
                html,
                re.DOTALL,
            )
            if match_breadcrumb:
                return match_breadcrumb.group(1)

    except Exception as e:
        print(
            f"[SCRAPING] Error obteniendo AppID del mod "
            f"{workshop_id}: {e}"
        )
    return None


def _obtener_cuentas_para_intentar(owner_id: int) -> list[tuple]:
    cuentas = []
    user, pwd = obtener_cuenta(owner_id)
    if user and pwd:
        cuentas.append((user, pwd))

    for u, p, _nota in listar_cuentas_pool(solo_activas=True):
        if (u, p) not in cuentas:
            cuentas.append((u, p))

    if not cuentas:
        cuentas = [(None, None)]
    return cuentas


async def _progress_callback(
    status_msg: Message,
    percent: float,
    estado: str,
    detalle: str,
):
    global _last_progress_edit_time
    global _last_progress_percent
    global _last_progress_text

    bar = _make_progress_bar(percent)
    texto_actual = (
        f"⚙️ **{estado}**\n"
        f"`{bar}` {percent:.1f}%\n"
        f"📝 {detalle}"
    )

    if texto_actual == _last_progress_text:
        return

    if (time.time() - _last_progress_edit_time > 3.0
    or percent < _last_progress_percent
    or percent >= _last_progress_percent + 10
    or percent >= 100):
        _last_progress_edit_time = time.time()
        _last_progress_percent = percent
        _last_progress_text = texto_actual

        try:
            kb = InlineKeyboardMarkup(
                [[
                    InlineKeyboardButton(
                        "🛑 Cancelar descarga",
                        callback_data="cancel_download",
                    )
                ]]
            )
            await status_msg.edit_text(
                texto_actual,
                reply_markup=kb,
            )
        except Exception:
            pass


async def _enviar_info_juego(message: Message, info: dict):
    caption = f"🎮 **{info.get('nombre')}**\n"

    if info.get("juego_base"):
        caption += f"🧩 Juego base: {info['juego_base']}\n"

    generos = info.get("generos")
    if generos:
        caption += f"🏷️ **Géneros:** {generos}\n"

    caption += "\n"

    desc = info.get("descripcion", "") or "Sin descripción."
    caption += (
        f"📝 **Descripción:**\n"
        f"{desc[:800]}{'...' if len(desc) > 800 else ''}\n\n"
    )

    deps = info.get("dependencias") or []
    if deps:
        caption += "🔗 **Dependencias:**\n"
        for dep in deps:
            caption += f"• {dep}\n"
        caption += "\n"

    reqs = info.get("requisitos", "")
    if reqs and reqs != "No especificados.":
        caption += f"💻 **Requisitos:**\n{reqs[:800]}\n"

    cuenta = info.get("cuenta_usada")
    if cuenta:
        caption += f"\n👤 **Descargado con:** `{cuenta}`"

    try:
        if info.get("poster"):
            await message.reply_photo(
                photo=info["poster"],
                caption=caption,
            )
        else:
            await message.reply(caption)
    except Exception:
        await message.reply(caption)


async def _enviar_zips_con_progreso(
    message: Message,
    zips: list,
    titulo: str,
):
    total = len(zips)
    if total == 0:
        return await message.reply(
            "⚠️ No se generó ningún archivo ZIP."
        )

    for i, zip_path in enumerate(zips, 1):
        file_size = os.path.getsize(zip_path)
        start_time = time.time()
        status_msg = await message.reply(
            f"⬆️ **Subiendo {titulo}...**\n"
            f"📦 Parte {i}/{total} ({_format_size(file_size)})\n\n"
            f"`{_make_progress_bar(0)}` 0.0%"
        )

        last_update_time = time.time()
        last_percent = -1

        async def upload_progress(current, total_bytes):
            nonlocal last_update_time, last_percent

            now_pct = (
                current * 100 / total_bytes
                if total_bytes
                else 0
            )

            if (
                time.time() - last_update_time > 3.5
                or now_pct - last_percent >= 10.0
            ):
                if int(now_pct) == int(last_percent):
                    return

                last_update_time = time.time()
                last_percent = now_pct

                elapsed = time.time() - start_time
                speed = current / elapsed if elapsed > 0 else 0
                eta = (
                    (total_bytes - current) / speed
                    if speed > 0
                    else 0
                )

                try:
                    await status_msg.edit_text(
                        f"⬆️ **Subiendo {titulo}...**\n"
                        f"📦 Parte {i}/{total} | {now_pct:.1f}%\n"
                        f"`{_make_progress_bar(now_pct)}`\n"
                        f"🚀 {_format_size(speed)}/s | "
                        f"ETA: {int(eta)}s\n"
                        f"📁 {_format_size(current)} / "
                        f"{_format_size(total_bytes)}"
                    )
                except Exception:
                    pass

        try:
            await message.reply_document(
                document=zip_path,
                caption="",
                progress=upload_progress,
            )
            try:
                await status_msg.delete()
            except Exception:
                pass
        except Exception as e:
            try:
                await status_msg.edit_text(f"❌ Error al subir: {e}")
            except Exception:
                pass
        finally:
            _borrar_zip(zip_path)


async def enviar_mensaje_inicio(app: Client, owner_id: int):
    try:
        await app.send_message(
            owner_id,
            f"✅ **Bot de Steam iniciado**\n\n"
            f"Límite: **{MAX_GAME_SIZE_GB} GB**\n"
            f"Partes ZIP: **{ZIP_PART_MB} MB**\n"
            f"• **Libre:** {obtener_espacio_libre_gb():.2f} GB",
        )
    except Exception:
        pass


def register_handlers(app: Client, owner_id: int):

    @app.on_message(filters.command("start"))
    async def cmd_start(client, message: Message):
        if message.from_user and message.from_user.id == owner_id:
            kb = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "📖 Ayuda",
                        callback_data="help_btn",
                    )
                ],
                [
                    InlineKeyboardButton(
                        "🧹 Limpiar Temporales",
                        callback_data="clean_temp",
                    )
                ],
            ])
            await message.reply(
                "👋 **Hola, Administrador**\n"
                "Envíame un enlace de Steam (juego o mod).",
                reply_markup=kb,
            )
        else:
            await message.reply("🤖 **Bot Privado**")

    @app.on_message(filters.command("help") & filters.user(owner_id))
    async def cmd_help(client, message: Message):
        await message.reply(
            "🛠️ **Comandos**\n\n"
            "**Cuenta personal:**\n"
            "• `/cuenta <user> <pass>`\n"
            "• `/cuenta anonimo`\n\n"
            "**Pool de cuentas:**\n"
            "• `/addcuenta <user> <pass>`\n"
            "• `/delcuenta <user>`\n"
            "• `/cuentas`\n"
            "• `/oncuenta <user>`\n"
            "• `/offcuenta <user>`\n\n"
            "**Sistema:**\n"
            "• `/status` — Espacio libre y límites.\n"
            "• `/limpiar` — Borra temporales.\n\n"
            "**Descargas:**\n"
            "• Envía un enlace de juego o de mod del Workshop.\n\n"
            "**Búsqueda Inline:**\n"
            "• `@TuBot juego` — Buscar juego.\n"
            "• `@TuBot mods <juego/id>` — Listar mods populares.\n"
            "• `@TuBot mods <juego/id> | <mod>` — "
            "Buscar mod específico.\n"
            "• `@TuBot dlc <juego>` — Listar los DLCs de un juego."
        )

    @app.on_message(filters.command("cuenta") & filters.user(owner_id))
    async def cmd_cuenta(client, message: Message):
        args = message.command[1:]
        if not args:
            user, _ = obtener_cuenta(owner_id)
            estado = f"`{user}`" if user else "Anónimo"
            return await message.reply(
                f"👤 **Cuenta personal:** {estado}\n\n"
                "Usa `/cuenta <usuario> <contraseña>`."
            )

        if args[0].lower() in ("remove", "anonimo"):
            eliminar_cuenta(owner_id)
            return await message.reply(
                "✅ Cuenta personal eliminada. "
                "Modo Anónimo activado."
            )

        if len(args) != 2:
            return await message.reply(
                "❌ Uso: `/cuenta <usuario> <contraseña>`"
            )

        guardar_cuenta(owner_id, args[0], args[1])
        try:
            await message.delete()
        except Exception:
            pass
        await message.reply("✅ Cuenta personal guardada.")

    @app.on_message(filters.command("addcuenta") & filters.user(owner_id))
    async def cmd_addcuenta(client, message: Message):
        args = message.command[1:]
        if len(args) < 2:
            return await message.reply(
                "❌ Uso: `/addcuenta <usuario> <contraseña> [nota]`"
            )

        username, password = args[0], args[1]
        nota = " ".join(args[2:]) if len(args) > 2 else ""
        ok, msg = agregar_cuenta_pool(username, password, nota)

        try:
            await message.delete()
        except Exception:
            pass
        await message.reply(msg)

    @app.on_message(filters.command("delcuenta") & filters.user(owner_id))
    async def cmd_delcuenta(client, message: Message):
        args = message.command[1:]
        if len(args) != 1:
            return await message.reply(
                "❌ Uso: `/delcuenta <usuario>`"
            )

        if eliminar_cuenta_pool(args[0]):
            await message.reply(
                f"✅ Cuenta `{args[0]}` eliminada del pool."
            )
        else:
            await message.reply(
                f"❌ No existe `{args[0]}` en el pool."
            )

    @app.on_message(filters.command("cuentas") & filters.user(owner_id))
    async def cmd_cuentas(client, message: Message):
        rows = listar_cuentas_pool(solo_activas=False)
        if not rows:
            return await message.reply(
                "📭 No hay cuentas en el pool.\n"
                "Usa `/addcuenta <user> <pass>`."
            )

        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute(
            "SELECT username, nota, activa, ultima_vez "
            "FROM steam_accounts_pool ORDER BY id ASC"
        )
        full = cur.fetchall()
        conn.close()

        texto = f"👥 **Pool de cuentas ({len(full)})**\n\n"
        for i, (u, nota, activa, ultima) in enumerate(full, 1):
            estado = "🟢" if activa else "🔴"
            linea = f"{i}. {estado} `{u}`"
            if nota:
                linea += f" — {nota}"
            if ultima:
                linea += f" (usada: {ultima[:10]})"
            texto += linea + "\n"

        texto += "\n🔒 Contraseñas ocultas."
        await message.reply(texto)

    @app.on_message(filters.command("offcuenta") & filters.user(owner_id))
    async def cmd_offcuenta(client, message: Message):
        args = message.command[1:]
        if len(args) != 1:
            return await message.reply(
                "❌ Uso: `/offcuenta <usuario>`"
            )

        if desactivar_cuenta_pool(args[0]):
            await message.reply(
                f"🔴 Cuenta `{args[0]}` desactivada."
            )
        else:
            await message.reply(f"❌ No existe `{args[0]}`.")

    @app.on_message(filters.command("oncuenta") & filters.user(owner_id))
    async def cmd_oncuenta(client, message: Message):
        args = message.command[1:]
        if len(args) != 1:
            return await message.reply(
                "❌ Uso: `/oncuenta <usuario>`"
            )

        if activar_cuenta_pool(args[0]):
            await message.reply(
                f"🟢 Cuenta `{args[0]}` activada."
            )
        else:
            await message.reply(f"❌ No existe `{args[0]}`.")

    @app.on_message(filters.command("status") & filters.user(owner_id))
    async def cmd_status(client, message: Message):
        user, _ = obtener_cuenta(owner_id)
        cuenta = f"`{user}`" if user else "Anónimo"
        pool_count = len(listar_cuentas_pool(solo_activas=True))
        await message.reply(
            "💾 **Estado**\n\n"
            f"• **Libre:** {obtener_espacio_libre_gb():.2f} GB\n"
            f"• **Temporales:** {_tamaño_temp_gb():.2f} GB\n"
            f"• **Límite juego:** {MAX_GAME_SIZE_GB} GB\n"
            f"• **Parte ZIP:** {ZIP_PART_MB} MB\n"
            f"• **Cuenta personal:** {cuenta}\n"
            f"• **Pool activo:** {pool_count} cuenta(s)"
        )

    @app.on_message(filters.command("limpiar") & filters.user(owner_id))
    async def cmd_limpiar(client, message: Message):
        await message.reply("🧹 Limpiando temporales...")
        try:
            limpiar_todo()
            await message.reply("✅ Espacio liberado.")
        except Exception as e:
            await message.reply(f"❌ Error: {e}")

    @app.on_message(
        filters.text
        & filters.user(owner_id)
        & ~filters.command([
            "start", "help", "cuenta", "status", "mod", "limpiar",
            "addcuenta", "delcuenta", "cuentas", "oncuenta",
            "offcuenta",
        ])
    )
    async def manejar_enlace(client, message: Message):
        texto = message.text.strip()
        match_juego = re.search(
            r"store\.steampowered\.com/app/(\d+)",
            texto,
        )
        match_workshop = re.search(
            r"steamcommunity\.com/"
            r"(?:sharedfiles/filedetails/\?id=|"
            r"workshop/filedetails/\?id=)(\d+)",
            texto,
        )

        if not match_juego and not match_workshop:
            return await message.reply(
                "❌ Enlace no reconocido. Envía un enlace de "
                "la tienda de Steam o del Workshop."
            )

        cuentas = _obtener_cuentas_para_intentar(owner_id)

        cancel_event = asyncio.Event()
        _active_downloads[message.chat.id] = cancel_event

        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "🛑 Cancelar descarga",
                    callback_data="cancel_download",
                )
            ]
        ])

        if match_juego:
            app_id = match_juego.group(1)
            status_msg = await message.reply(
                f"🎮 **Preparando descarga del AppID {app_id}...**",
                reply_markup=kb,
            )

            async def progress_cb(pct, est, det):
                await _progress_callback(status_msg, pct, est, det)

            async def pedir_codigo_2fa():
                global _pending_2fa_future
                try:
                    await status_msg.edit_text(
                        "🔐 **Steam Guard detectado.**\n"
                        "Por favor, envía el código de verificación (2FA):"
                    )
                except Exception:
                    pass

                _pending_2fa_future = (
                    asyncio.get_running_loop().create_future()
                )
                try:
                    return await asyncio.wait_for(
                        _pending_2fa_future,
                        timeout=300,
                    )
                except asyncio.TimeoutError:
                    return None

            exito, msg, zips, info_juego = await procesar_juego(
                app_id,
                cuentas,
                progress_cb,
                code_callback=pedir_codigo_2fa,
                cancel_event=cancel_event,
            )

            _active_downloads.pop(message.chat.id, None)

            if not exito:
                try:
                    return await status_msg.edit_text(
                        _formatear_error_cuentas(msg),
                        reply_markup=None,
                    )
                except Exception:
                    return

            usada = info_juego.get("cuenta_usada")
            if usada and usada != "anónimo":
                marcar_cuenta_usada(usada)

            try:
                await status_msg.delete()
            except Exception:
                pass

            await _enviar_info_juego(message, info_juego)
            await _enviar_zips_con_progreso(
                message,
                zips,
                info_juego["nombre"],
            )

        elif match_workshop:
            workshop_id = match_workshop.group(1)
            status_msg = await message.reply(
                f"🛠️ **Analizando mod ID:** `{workshop_id}`...",
                reply_markup=kb,
            )

            app_id = _obtener_app_id_de_mod(workshop_id)

            if not app_id:
                _active_downloads.pop(message.chat.id, None)
                try:
                    return await status_msg.edit_text(
                        f"❌ No se pudo detectar el juego base "
                        f"de este mod.\n\n"
                        f"Usa el comando manual:\n"
                        f"<code>/mod 108600 {workshop_id}</code>",
                        reply_markup=None,
                    )
                except Exception:
                    return

            try:
                await status_msg.edit_text(
                    f"🎮 Juego base detectado (AppID: {app_id}).\n"
                    "Preparando descarga del mod...",
                    reply_markup=kb,
                )
            except Exception:
                pass

            async def progress_cb_mod(pct, est, det):
                await _progress_callback(status_msg, pct, est, det)

            async def pedir_codigo_2fa_mod():
                global _pending_2fa_future
                try:
                    await status_msg.edit_text(
                        "🔐 **Steam Guard detectado.**\n"
                        "Por favor, envía el código de verificación (2FA):"
                    )
                except Exception:
                    pass

                _pending_2fa_future = (
                    asyncio.get_running_loop().create_future()
                )
                try:
                    return await asyncio.wait_for(
                        _pending_2fa_future,
                        timeout=300,
                    )
                except asyncio.TimeoutError:
                    return None

            exito, msg, zips, info_juego = await procesar_mod(
                app_id,
                workshop_id,
                cuentas,
                progress_cb_mod,
                code_callback=pedir_codigo_2fa_mod,
                cancel_event=cancel_event,
            )

            _active_downloads.pop(message.chat.id, None)

            if not exito:
                try:
                    return await status_msg.edit_text(
                        _formatear_error_cuentas(msg),
                        reply_markup=None,
                    )
                except Exception:
                    return

            usada = info_juego.get("cuenta_usada")
            if usada and usada != "anónimo":
                marcar_cuenta_usada(usada)

            try:
                await status_msg.delete()
            except Exception:
                pass

            await _enviar_info_juego(message, info_juego)
            await _enviar_zips_con_progreso(
                message,
                zips,
                info_juego["nombre"],
            )

    @app.on_message(filters.command("mod") & filters.user(owner_id))
    async def cmd_mod(client, message: Message):
        args = message.command[1:]
        if len(args) != 2:
            return await message.reply(
                "Uso manual: <code>/mod APP_ID WORKSHOP_ID</code>"
            )

        app_id, workshop_id = args
        cuentas = _obtener_cuentas_para_intentar(owner_id)

        cancel_event = asyncio.Event()
        _active_downloads[message.chat.id] = cancel_event
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "🛑 Cancelar descarga",
                    callback_data="cancel_download",
                )
            ]
        ])

        status_msg = await message.reply(
            f"🛠️ **Preparando descarga del mod {workshop_id}...**",
            reply_markup=kb,
        )

        async def progress_cb(pct, est, det):
            await _progress_callback(status_msg, pct, est, det)

        async def pedir_codigo_2fa():
            global _pending_2fa_future
            try:
                await status_msg.edit_text(
                    "🔐 **Steam Guard detectado.**\n"
                    "Por favor, envía el código de verificación (2FA):"
                )
            except Exception:
                pass

            _pending_2fa_future = (
                asyncio.get_running_loop().create_future()
            )
            try:
                return await asyncio.wait_for(
                    _pending_2fa_future,
                    timeout=300,
                )
            except asyncio.TimeoutError:
                return None

        exito, msg, zips, info_juego = await procesar_mod(
            app_id,
            workshop_id,
            cuentas,
            progress_cb,
            code_callback=pedir_codigo_2fa,
            cancel_event=cancel_event,
        )

        _active_downloads.pop(message.chat.id, None)

        if not exito:
            try:
                return await status_msg.edit_text(
                    _formatear_error_cuentas(msg),
                    reply_markup=None,
                )
            except Exception:
                return

        usada = info_juego.get("cuenta_usada")
        if usada and usada != "anónimo":
            marcar_cuenta_usada(usada)

        try:
            await status_msg.delete()
        except Exception:
            pass

        await _enviar_zips_con_progreso(
            message,
            zips,
            info_juego["nombre"],
        )

    @app.on_message(filters.text & filters.user(owner_id))
    async def recibir_codigo_2fa(client, message: Message):
        global _pending_2fa_future
        if (
            _pending_2fa_future
            and not _pending_2fa_future.done()
            and "http" not in message.text
        ):
            codigo = message.text.strip()
            _pending_2fa_future.set_result(codigo)
            _pending_2fa_future = None
            await message.reply(
                "✅ Código recibido. Continuando descarga..."
            )

    @app.on_callback_query(filters.user(owner_id))
    async def handle_callbacks(client, callback):
        if callback.data == "help_btn":
            await callback.answer()
            await callback.message.reply(
                "🛠️ Usa `/cuenta user pass` o "
                "`/addcuenta user pass`.\n"
                "Envía un enlace para descargar."
            )

        elif callback.data == "cancel_download":
            chat_id = callback.message.chat.id
            if chat_id in _active_downloads:
                _active_downloads[chat_id].set()
                await callback.answer(
                    "🛑 Cancelando descarga, por favor espera...",
                    show_alert=True,
                )
            else:
                await callback.answer(
                    "No hay descargas activas en este chat.",
                    show_alert=True,
                )

        elif callback.data == "clean_temp":
            await callback.answer(
                "🧹 Limpiando archivos temporales...",
                show_alert=True,
            )
            try:
                limpiar_todo()
                await callback.message.reply(
                    "✅ Espacio temporal liberado."
                )
            except Exception as e:
                await callback.message.reply(f"❌ Error al limpiar: {e}")

    @app.on_inline_query()
    async def inline_buscar_steam(client, inline_query):
        termino = (inline_query.query or "").strip()

        if not termino:
            await inline_query.answer(
                results=[
                    InlineQueryResultArticle(
                        title="🔍 Buscar Juego",
                        description="Escribe el nombre de un juego...",
                        input_message_content=InputTextMessageContent(
                            "🔍 Usa el bot en modo inline "
                            "para buscar juegos de Steam."
                        ),
                    ),
                    InlineQueryResultArticle(
                        title="🧩 Buscar Mods (Workshop)",
                        description="Escribe: mods <juego o id>",
                        input_message_content=InputTextMessageContent(
                            "🧩 Escribe `mods <juego o id>` "
                            "para listar mods."
                        ),
                    ),
                    InlineQueryResultArticle(
                        title="🧩 Buscar Mod Específico",
                        description=(
                            "Escribe: mods <juego o id> | <nombre mod>"
                        ),
                        input_message_content=InputTextMessageContent(
                            "🧩 Escribe `mods <juego o id> | <mod>` "
                            "para buscar uno en específico."
                        ),
                    ),
                    InlineQueryResultArticle(
                        title="📦 Listar DLCs de un Juego",
                        description="Escribe: dlc <nombre del juego>",
                        input_message_content=InputTextMessageContent(
                            "📦 Escribe `dlc <juego>` "
                            "para ver sus DLCs."
                        ),
                    ),
                ],
                cache_time=5,
                is_personal=True,
            )
            return

        es_busqueda_mods = False
        es_busqueda_dlc = False
        termino_busqueda = termino
        appid_mod = ""
        search_text = ""
        appid_dlc = ""

        if termino.lower().startswith("mods "):
            es_busqueda_mods = True
            resto = termino[5:].strip()

            if not resto:
                await inline_query.answer([], cache_time=0)
                return

            palabras = resto.split()
            if palabras[0].isdigit():
                appid_mod = palabras[0]
                search_text = " ".join(palabras[1:])
            elif "|" in resto:
                partes = resto.split("|", 1)
                appid_mod = resolver_appid(partes[0].strip())
                search_text = partes[1].strip()
            else:
                appid_mod = resolver_appid(resto)

            if not appid_mod:
                await inline_query.answer(
                    results=[
                        InlineQueryResultArticle(
                            title="❌ Juego no encontrado",
                            description=(
                                f"No se pudo identificar el juego: {resto}"
                            ),
                            input_message_content=InputTextMessageContent(
                                f"No encontré el juego **{resto}**."
                            ),
                        )
                    ],
                    cache_time=10,
                    is_personal=True,
                )
                return

        elif termino.lower().startswith("dlc "):
            es_busqueda_dlc = True
            resto = termino[4:].strip()
            if not resto:
                await inline_query.answer([], cache_time=0)
                return

            appid_dlc = resolver_appid(resto)
            if not appid_dlc:
                await inline_query.answer(
                    results=[
                        InlineQueryResultArticle(
                            title="❌ Juego no encontrado",
                            description=(
                                f"No se pudo identificar el juego: {resto}"
                            ),
                            input_message_content=InputTextMessageContent(
                                f"No encontré el juego **{resto}**."
                            ),
                        )
                    ],
                    cache_time=10,
                    is_personal=True,
                )
                return

        results = []

        if es_busqueda_dlc:
            dlcs = obtener_dlcs_juego(appid_dlc)

            if not dlcs:
                await inline_query.answer(
                    results=[
                        InlineQueryResultArticle(
                            title="❌ Sin DLCs",
                            description=(
                                "El juego no tiene DLCs o no se "
                                "pudieron cargar."
                            ),
                            input_message_content=InputTextMessageContent(
                                "Este juego no tiene DLCs "
                                "registrados en Steam."
                            ),
                        )
                    ],
                    cache_time=10,
                    is_personal=True,
                )
                return

            for dlc in dlcs:
                url = dlc["url"]
                texto_mensaje = f"📦 **{dlc['name']}**\n\n{url}"

                results.append(
                    InlineQueryResultArticle(
                        title=dlc["name"],
                        description=f"📦 DLC | {url}",
                        thumb_url=dlc["tiny_image"],
                        input_message_content=InputTextMessageContent(
                            texto_mensaje,
                            parse_mode=enums.ParseMode.MARKDOWN,
                            link_preview_options=LinkPreviewOptions(
                                is_disabled=False
                            ),
                        ),
                        reply_markup=InlineKeyboardMarkup([
                            [
                                InlineKeyboardButton(
                                    "🛒 Ver en Steam",
                                    url=url,
                                )
                            ]
                        ]),
                    )
                )

        elif es_busqueda_mods:
            mods = buscar_mods_workshop(
                appid_mod,
                search_text,
                max_resultados=30,
            )

            if not mods:
                await inline_query.answer(
                    results=[
                        InlineQueryResultArticle(
                            title="❌ Sin resultados",
                            description=(
                                "No se encontraron mods en el Workshop."
                            ),
                            input_message_content=InputTextMessageContent(
                                "No encontré mods en el Workshop "
                                "para esa búsqueda."
                            ),
                        )
                    ],
                    cache_time=10,
                    is_personal=True,
                )
                return

            ids_a_consultar = [mod["id"] for mod in mods[:20]]
            detalles_lote = _obtener_detalles_varios_mods(
                ids_a_consultar
            )

            for mod in mods:
                mod_id = mod["id"]
                url = mod["url"]
                info = detalles_lote.get(mod_id, {})

                descripcion = info.get(
                    "descripcion",
                    "Sin descripción.",
                )
                deps = info.get("dependencias", [])

                texto_mensaje = f"🧩 **{mod['name']}**\n\n"
                if deps:
                    texto_mensaje += "🔗 **Dependencias requeridas:**\n"
                    for dep in deps:
                        texto_mensaje += f"• {dep}\n"
                    texto_mensaje += "\n"

                desc_corta = (
                    descripcion[:300] + "..."
                    if len(descripcion) > 300
                    else descripcion
                )
                texto_mensaje += f"📝 {desc_corta}\n\n{url}"

                results.append(
                    InlineQueryResultArticle(
                        title=mod["name"],
                        description=f"🧩 Mod Workshop | {url}",
                        thumb_url=mod["tiny_image"],
                        input_message_content=InputTextMessageContent(
                            texto_mensaje,
                            parse_mode=enums.ParseMode.MARKDOWN,
                            link_preview_options=LinkPreviewOptions(
                                is_disabled=False
                            ),
                        ),
                        reply_markup=InlineKeyboardMarkup([
                            [
                                InlineKeyboardButton(
                                    "🛒 Ver en Workshop",
                                    url=url,
                                )
                            ]
                        ]),
                    )
                )

        else:
            juegos = buscar_juegos_steam(
                termino_busqueda,
                max_resultados=30,
            )
            if not juegos:
                await inline_query.answer(
                    results=[
                        InlineQueryResultArticle(
                            title="❌ Sin resultados",
                            description=(
                                f"No se encontró nada para: "
                                f"{termino_busqueda}"
                            ),
                            input_message_content=InputTextMessageContent(
                                "No encontré juegos para "
                                f"**{termino_busqueda}** en Steam."
                            ),
                        )
                    ],
                    cache_time=10,
                    is_personal=True,
                )
                return

            for i, juego in enumerate(juegos):
                url = juego["url"]

                if i < 15:
                    detalles = obtener_detalles_juego_cached(
                        juego["id"]
                    )
                    espacio = detalles["espacio"]
                    generos = detalles["generos"]
                    descripcion = detalles["descripcion"]
                else:
                    espacio = "Ver en Steam"
                    generos = "Juego"
                    descripcion = ""

                texto_mensaje = f"🎮 **{juego['name']}**\n"
                texto_mensaje += f"💾 Espacio mínimo: {espacio}\n"
                texto_mensaje += f"{url}\n"

                if generos:
                    texto_mensaje += f"🏷️ **Géneros:** {generos}\n"
                if descripcion:
                    texto_mensaje += f"\n📝 {descripcion}"

                results.append(
                    InlineQueryResultArticle(
                        title=juego["name"],
                        description=(
                            f"💾 {espacio}  ·  "
                            f"🏷️ {generos or 'N/A'}  ·  {url}"
                        ),
                        thumb_url=juego["tiny_image"],
                        input_message_content=InputTextMessageContent(
                            texto_mensaje,
                            parse_mode=enums.ParseMode.MARKDOWN,
                            link_preview_options=LinkPreviewOptions(
                                is_disabled=False
                            ),
                        ),
                        reply_markup=InlineKeyboardMarkup([
                            [
                                InlineKeyboardButton(
                                    "🛒 Ver en Steam",
                                    url=url,
                                )
                            ]
                        ]),
                    )
                )

        await inline_query.answer(
            results=results,
            cache_time=60,
            is_personal=True,
        )
