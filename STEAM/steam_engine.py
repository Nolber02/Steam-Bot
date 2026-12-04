import os
import stat
import subprocess
import configparser
import time
import json
import urllib.request
import urllib.parse
import re
import asyncio
import shutil
import random
import platform
from pathlib import Path
from typing import Callable, Awaitable, Optional

BASE_DIR = Path(__file__).resolve().parent
CFG_PATH = BASE_DIR / "steam_config.ini"

cfg = configparser.ConfigParser()
cfg.read(CFG_PATH, encoding="utf-8")

STEAMCMD_DIR = BASE_DIR
TEMP_DIR = STEAMCMD_DIR / "temp_steam_dir"
DEPOT_DIR = STEAMCMD_DIR / "depotdownloader"
SEVENZIP_DIR = STEAMCMD_DIR / "7zip_bin"

TEMP_DIR.mkdir(parents=True, exist_ok=True)
DEPOT_DIR.mkdir(parents=True, exist_ok=True)
SEVENZIP_DIR.mkdir(parents=True, exist_ok=True)

MAX_GAME_SIZE_GB = cfg.getfloat("Steam", "max_game_size_gb", fallback=7.0)
ZIP_PART_MB = cfg.getint("Steam", "zip_part_size_mb", fallback=1024)
ESPACIO_MINIMO_GB = 2.0

ProgressCallback = Callable[[float, str, str], Awaitable[None]]
CodeCallback = Callable[[], Awaitable[str]]


def _rmtree(path) -> None:
    path = Path(path)
    if not path.exists():
        return

    for root, dirs, files in os.walk(path, topdown=False):
        for name in files:
            file_path = os.path.join(root, name)
            try:
                os.chmod(file_path, stat.S_IWRITE)
                os.remove(file_path)
            except Exception:
                pass

        for name in dirs:
            try:
                os.rmdir(os.path.join(root, name))
            except Exception:
                pass

    try:
        os.rmdir(path)
    except Exception:
        pass


def obtener_espacio_libre_gb() -> float:
    try:
        st = os.statvfs(str(BASE_DIR))
        return (st.f_bavail * st.f_frsize) / (1024 ** 3)
    except Exception:
        return 0.0


def _fmt_size(bytes_size) -> str:
    if bytes_size < 1024:
        return f"{bytes_size} B"
    elif bytes_size < 1024 ** 2:
        return f"{bytes_size / 1024:.1f} KB"
    elif bytes_size < 1024 ** 3:
        return f"{bytes_size / (1024 ** 2):.1f} MB"
    else:
        return f"{bytes_size / (1024 ** 3):.2f} GB"


def _tamano_carpeta(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(
        f.stat().st_size
        for f in path.rglob("*")
        if f.is_file()
    )


def _limpiar_salida_proceso(texto: str) -> str:
    """Limpia secuencias ANSI y caracteres de control de la salida."""
    texto = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", texto)
    return "".join(
        caracter
        for caracter in texto
        if caracter in "\t\r\n" or ord(caracter) >= 32
    ).strip()


def _extraer_porcentaje(texto: str) -> Optional[float]:
    """Extrae un porcentaje reportado literalmente por el proceso."""
    coincidencias = re.findall(
        r"(?<![\d.])(\d{1,3}(?:[.,]\d+)?)\s*%",
        texto,
    )
    if not coincidencias:
        return None

    try:
        porcentaje = float(coincidencias[-1].replace(",", "."))
        return max(0.0, min(100.0, porcentaje))
    except ValueError:
        return None


def _estado_depot(linea: str) -> str:
    texto = linea.lower()

    if any(palabra in texto for palabra in ("login", "logging in", "authenticat")):
        return "Conectando y autenticando con Steam..."
    if any(palabra in texto for palabra in ("steam guard", "two-factor", "auth code")):
        return "Esperando verificación de Steam Guard..."
    if any(palabra in texto for palabra in ("manifest", "depot")):
        return "Consultando manifest y depots..."
    if any(palabra in texto for palabra in ("download", "downloading")):
        return "Descargando archivos con DepotDownloader..."
    if any(palabra in texto for palabra in ("verify", "validat", "checksum")):
        return "Verificando archivos descargados..."
    if any(palabra in texto for palabra in ("error", "failed", "exception")):
        return "DepotDownloader reportó un error..."

    return "DepotDownloader está trabajando..."


def _detectar_sistema() -> tuple[str, str]:
    sistema = platform.system().lower()
    maquina = (
        os.environ.get("PROCESSOR_ARCHITECTURE")
        or platform.machine()
        or ""
    ).lower()

    if maquina in ("x86_64", "amd64", "x64"):
        arquitectura = "x64"
    elif maquina in ("arm64", "aarch64", "armv8"):
        arquitectura = "arm64"
    elif maquina in ("i386", "i686", "x86"):
        arquitectura = "x86"
    else:
        arquitectura = maquina or "desconocida"

    if sistema.startswith("linux"):
        sistema = "linux"
    elif sistema.startswith("windows"):
        sistema = "windows"
    elif sistema.startswith("darwin"):
        sistema = "macos"
    else:
        sistema = "desconocido"

    return sistema, arquitectura


def _ejecutar_descarga(url: str, destino: Path, timeout: int = 120) -> None:
    subprocess.run(
        ["curl", "-fL", "--retry", "3", "-o", str(destino), url],
        check=True,
        timeout=timeout,
    )


def _buscar_archivo(directorio: Path, nombre: str) -> Optional[Path]:
    for root, dirs, files in os.walk(directorio):
        for archivo in files:
            if archivo == nombre:
                ruta = Path(root) / archivo
                return ruta
    return None


def _preparar_7zip() -> Optional[str]:
    sistema, arquitectura = _detectar_sistema()

    nombres_binarios = {
        "linux": "7zz",
        "windows": "7zz.exe",
        "macos": "7zz",
    }

    nombre = nombres_binarios.get(sistema)
    if not nombre:
        print(f"[7ZIP] Sistema operativo no compatible: {sistema}")
        return None

    sevenzz = SEVENZIP_DIR / nombre
    if sevenzz.exists():
        os.chmod(sevenzz, 0o755)
        return str(sevenzz)

    print(f"[7ZIP] Descargando 7-Zip para {sistema} {arquitectura}...")

    url = None
    archivo_descarga = None
    extension = None

    if sistema == "linux":
        if arquitectura == "arm64":
            url = (
                "https://github.com/ip7z/7zip/releases/download/"
                "26.05/7z2605-linux-arm64.tar.xz"
            )
            archivo_descarga = SEVENZIP_DIR / "7z.tar.xz"
            extension = "tar"
        elif arquitectura == "x64":
            url = (
                "https://github.com/ip7z/7zip/releases/download/"
                "26.05/7z2605-linux-x64.tar.xz"
            )
            archivo_descarga = SEVENZIP_DIR / "7z.tar.xz"
            extension = "tar"
        else:
            print(
                f"[7ZIP] Arquitectura Linux no compatible: "
                f"{arquitectura}"
            )
            return None

    elif sistema == "windows":
        if arquitectura not in ("x64", "x86"):
            print(
                f"[7ZIP] Arquitectura Windows no compatible: "
                f"{arquitectura}"
            )
            return None

        if arquitectura == "x64":
            url = (
                "https://github.com/ip7z/7zip/releases/download/"
                "26.05/7z2605-x64.zip"
            )
        else:
            url = (
                "https://github.com/ip7z/7zip/releases/download/"
                "26.05/7z2605.exe"
            )

        archivo_descarga = SEVENZIP_DIR / "7z.zip"
        extension = "zip"

    elif sistema == "macos":
        if arquitectura not in ("x64", "arm64"):
            print(
                f"[7ZIP] Arquitectura macOS no compatible: "
                f"{arquitectura}"
            )
            return None

        url = (
            "https://github.com/ip7z/7zip/releases/download/"
            "26.05/7z2605-mac.tar.xz"
        )
        archivo_descarga = SEVENZIP_DIR / "7z.tar.xz"
        extension = "tar"

    if not url or not archivo_descarga:
        print("[7ZIP] No existe una descarga disponible para este sistema.")
        return None

    try:
        _ejecutar_descarga(url, archivo_descarga)

        if extension == "tar":
            subprocess.run(
                ["tar", "-xf", str(archivo_descarga),
                 "-C", str(SEVENZIP_DIR)],
                check=True,
                timeout=60,
            )
        elif extension == "zip":
            sevenzip_exe = shutil.which("unzip")
            if not sevenzip_exe:
                print("[7ZIP] Falta la herramienta unzip.")
                return None
            subprocess.run(
                [sevenzip_exe, "-o", str(archivo_descarga),
                 "-d", str(SEVENZIP_DIR)],
                check=True,
                timeout=60,
            )

        archivo_descarga.unlink(missing_ok=True)

        encontrado = _buscar_archivo(SEVENZIP_DIR, nombre)
        if encontrado:
            if encontrado != sevenzz:
                shutil.move(str(encontrado), str(sevenzz))

            os.chmod(sevenzz, 0o755)
            print(f"[7ZIP] Listo: {sevenzz}")
            return str(sevenzz)

        print("[7ZIP] No se encontró el binario 7zz")
        return None

    except subprocess.TimeoutExpired:
        print("[7ZIP] Tiempo de descarga o extracción agotado")
        return None
    except Exception as e:
        print(f"[7ZIP] Error: {e}")
        return None


def _preparar_depotdownloader(
    progress: ProgressCallback = None
) -> Optional[str]:
    sistema, arquitectura = _detectar_sistema()

    nombre = "DepotDownloader.exe" if sistema == "windows" else "DepotDownloader"
    dd_exe = DEPOT_DIR / nombre

    if dd_exe.exists():
        try:
            os.chmod(dd_exe, 0o755)
        except Exception:
            pass
        return str(dd_exe)

    print(
        f"[DEPOT] Descargando DepotDownloader "
        f"para {sistema} {arquitectura}..."
    )

    url = None
    archivo_zip = DEPOT_DIR / "depot.zip"

    if sistema == "linux":
        if arquitectura == "arm64":
            url = (
                "https://github.com/SteamRE/DepotDownloader/releases/"
                "download/DepotDownloader_3.4.0/"
                "DepotDownloader-linux-arm64.zip"
            )
        elif arquitectura == "x64":
            url = (
                "https://github.com/SteamRE/DepotDownloader/releases/"
                "download/DepotDownloader_3.4.0/"
                "DepotDownloader-linux-x64.zip"
            )
        else:
            print(
                f"[DEPOT] Arquitectura Linux no compatible: "
                f"{arquitectura}"
            )
            return None

    elif sistema == "windows":
        if arquitectura == "x64":
            url = (
                "https://github.com/SteamRE/DepotDownloader/releases/"
                "download/DepotDownloader_3.4.0/"
                "DepotDownloader-windows-x64.zip"
            )
        elif arquitectura == "x86":
            url = (
                "https://github.com/SteamRE/DepotDownloader/releases/"
                "download/DepotDownloader_3.4.0/"
                "DepotDownloader-windows-x86.zip"
            )
        else:
            print(
                f"[DEPOT] Arquitectura Windows no compatible: "
                f"{arquitectura}"
            )
            return None

    elif sistema == "macos":
        if arquitectura == "arm64":
            url = (
                "https://github.com/SteamRE/DepotDownloader/releases/"
                "download/DepotDownloader_3.4.0/"
                "DepotDownloader-macos-arm64.zip"
            )
        elif arquitectura == "x64":
            url = (
                "https://github.com/SteamRE/DepotDownloader/releases/"
                "download/DepotDownloader_3.4.0/"
                "DepotDownloader-macos-x64.zip"
            )
        else:
            print(
                f"[DEPOT] Arquitectura macOS no compatible: "
                f"{arquitectura}"
            )
            return None

    if not url:
        print(
            "[DEPOT] No existe una descarga disponible "
            "para este sistema."
        )
        return None

    try:
        _ejecutar_descarga(url, archivo_zip)

        sevenzz = _preparar_7zip()
        if sevenzz:
            subprocess.run(
                [sevenzz, "x", str(archivo_zip),
                 f"-o{DEPOT_DIR}", "-y"],
                check=True,
                timeout=60,
            )
        else:
            unzip = shutil.which("unzip")
            if not unzip:
                print("[DEPOT] Falta unzip y 7-Zip no está disponible.")
                return None

            subprocess.run(
                [unzip, "-o", str(archivo_zip),
                 "-d", str(DEPOT_DIR)],
                check=True,
                timeout=60,
            )

        archivo_zip.unlink(missing_ok=True)

        encontrado = _buscar_archivo(DEPOT_DIR, nombre)
        if encontrado:
            if encontrado != dd_exe:
                shutil.move(str(encontrado), str(dd_exe))

            os.chmod(dd_exe, 0o755)
            print(f"[DEPOT] Listo: {dd_exe}")
            return str(dd_exe)

        print("[DEPOT] No se encontró el ejecutable DepotDownloader")
        return None

    except Exception as e:
        print(f"[DEPOT] Error: {e}")
        return None


def _obtener_info_juego(app_id: str) -> dict:
    url = (
        "https://store.steampowered.com/api/appdetails"
        f"?appids={app_id}&l=spanish"
    )

    info = {
        "nombre": f"Juego_{app_id}",
        "poster": None,
        "descripcion": "Sin descripción.",
        "requisitos": "No especificados.",
        "generos": "",
    }

    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0"},
        )

        with urllib.request.urlopen(req, timeout=10) as response:
            data = json.loads(response.read().decode())

        if (
            data
            and str(app_id) in data
            and data[str(app_id)]["success"]
        ):
            game_data = data[str(app_id)]["data"]

            info["nombre"] = re.sub(
                r'[\\/*?:"<>|]',
                "",
                game_data.get("name", f"Juego_{app_id}")
            ).strip()

            info["poster"] = game_data.get("header_image")

            generos_lista = game_data.get("genres", [])
            if generos_lista:
                info["generos"] = ", ".join(
                    g["description"] for g in generos_lista
                )

            desc = game_data.get(
                "short_description",
                "Sin descripción.",
            )
            info["descripcion"] = re.sub(r"<[^>]+>", "", desc)

            reqs = game_data.get("pc_requirements", {})
            if isinstance(reqs, dict) and "minimum" in reqs:
                reqs_text = re.sub(
                    r"<[^>]+>",
                    "\n",
                    reqs["minimum"],
                )
                info["requisitos"] = re.sub(
                    r"\n+",
                    "\n",
                    reqs_text,
                ).strip()

    except Exception as e:
        print(f"[STEAM API] Error: {e}")

    return info


def _limpiar_bbcode(texto: str) -> str:
    texto = re.sub(
        r"\[\/?[a-zA-Z0-9*=\-]+(?:[^\]]*)\]",
        "",
        texto,
    )
    texto = re.sub(r"\n{3,}", "\n\n", texto)
    return texto.strip()


def _obtener_info_mod(workshop_id: str) -> dict:
    url = (
        "https://api.steampowered.com/"
        "ISteamRemoteStorage/GetPublishedFileDetails/v1/"
    )

    data = urllib.parse.urlencode({
        "itemcount": 1,
        "publishedfileids[0]": str(workshop_id),
        "includechildren": "true",
    }).encode()

    fallback = {
        "nombre": f"Mod_{workshop_id}",
        "descripcion": "No se pudo obtener la descripción del mod.",
        "poster": None,
        "dependencias": [],
    }

    try:
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={"User-Agent": "Mozilla/5.0"},
        )

        with urllib.request.urlopen(req, timeout=15) as r:
            resp = json.loads(r.read().decode())

        details_list = (
            resp.get("response", {})
            .get("publishedfiledetails", [])
        )

        if not details_list:
            return fallback

        details = details_list[0]

        if details.get("result") != 1:
            fallback["descripcion"] = (
                "⚠️ El mod no existe o fue eliminado del Workshop."
            )
            return fallback

        nombre = details.get("title") or f"Mod_{workshop_id}"
        nombre = re.sub(
            r'[\\/*?:"<>|]',
            "",
            nombre,
        ).strip()

        descripcion = (
            details.get("description", "")
            or "Sin descripción."
        )
        descripcion = _limpiar_bbcode(descripcion)

        poster = details.get("preview_url") or None

        dep_ids = []
        for child in details.get("children", []) or []:
            dep_id = child.get("publishedfileid")
            if dep_id:
                dep_ids.append(dep_id)

        deps = [f"Mod_{dep_id}" for dep_id in dep_ids]

        return {
            "nombre": nombre,
            "descripcion": descripcion,
            "poster": poster,
            "dependencias": deps,
        }

    except Exception as e:
        print(f"[WORKSHOP API] Error: {e}")
        return fallback


def _obtener_detalles_varios_mods(ids: list) -> dict:
    if not ids:
        return {}

    url = (
        "https://api.steampowered.com/"
        "ISteamRemoteStorage/GetPublishedFileDetails/v1/"
    )

    payload = {"itemcount": len(ids)}
    for i, mod_id in enumerate(ids):
        payload[f"publishedfileids[{i}]"] = str(mod_id)

    data = urllib.parse.urlencode(payload).encode()
    resultados = {}
    todos_dep_ids = set()
    raw_details = {}

    try:
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={"User-Agent": "Mozilla/5.0"},
        )

        with urllib.request.urlopen(req, timeout=15) as r:
            resp = json.loads(r.read().decode())

        for item in (
            resp.get("response", {})
            .get("publishedfiledetails", [])
        ):
            mod_id = str(item.get("publishedfileid"))
            if not mod_id:
                continue

            desc = (
                item.get("description", "")
                or "Sin descripción."
            )
            desc = _limpiar_bbcode(desc)

            dep_ids = []
            for child in item.get("children", []) or []:
                dep_id = child.get("publishedfileid")
                if dep_id:
                    dep_ids.append(dep_id)
                    todos_dep_ids.add(dep_id)

            raw_details[mod_id] = {
                "nombre": (
                    item.get("title")
                    or f"Mod_{mod_id}"
                ),
                "descripcion": desc,
                "poster": item.get("preview_url"),
                "dep_ids": dep_ids,
            }

        map_dep_names = {}

        if todos_dep_ids:
            dep_payload = {
                "itemcount": len(todos_dep_ids)
            }

            for i, dep_id in enumerate(todos_dep_ids):
                dep_payload[
                    f"publishedfileids[{i}]"
                ] = str(dep_id)

            dep_data = urllib.parse.urlencode(
                dep_payload
            ).encode()

            try:
                req_dep = urllib.request.Request(
                    url,
                    data=dep_data,
                    method="POST",
                    headers={
                        "User-Agent": "Mozilla/5.0"
                    },
                )

                with urllib.request.urlopen(
                    req_dep,
                    timeout=15,
                ) as r_dep:
                    resp_dep = json.loads(
                        r_dep.read().decode()
                    )

                for item_dep in (
                    resp_dep
                    .get("response", {})
                    .get("publishedfiledetails", [])
                ):
                    dep_id = str(
                        item_dep.get("publishedfileid")
                    )
                    map_dep_names[dep_id] = (
                        item_dep.get("title")
                        or f"Mod_{dep_id}"
                    )

            except Exception:
                pass

        for mod_id, data_mod in raw_details.items():
            resultados[mod_id] = {
                "nombre": data_mod["nombre"],
                "descripcion": data_mod["descripcion"],
                "poster": data_mod["poster"],
                "dependencias": [
                    map_dep_names.get(
                        dep_id,
                        f"Mod_{dep_id}",
                    )
                    for dep_id in data_mod["dep_ids"]
                ],
            }

        return resultados

    except Exception as e:
        print(f"[WORKSHOP BATCH] Error: {e}")
        return {}


async def ejecutar_depotdownloader(
    app_id: str,
    username: str = None,
    password: str = None,
    progress: ProgressCallback = None,
    es_mod: bool = False,
    workshop_id: str = None,
    code_callback: CodeCallback = None,
    cancel_event: asyncio.Event = None,
) -> tuple[bool, str]:

    dd_exe = _preparar_depotdownloader(progress)
    if not dd_exe:
        return False, "❌ No se pudo instalar DepotDownloader."

    args = [
        dd_exe,
        "-app", str(app_id),
        "-os", "windows",
        "-osarch", "64",
        "-language", "spanish",
        "-max-downloads", "6",
    ]

    if es_mod and workshop_id:
        args.extend(["-pubfile", str(workshop_id)])

    if username:
        args.extend(["-username", username])

        if password:
            args.extend(["-password", password])

        args.append("-remember-password")
        args.extend([
            "-loginid",
            str(random.randint(100000, 999999)),
        ])

    job_dir = TEMP_DIR / (
        f"{'mod' if es_mod else 'juego'}_"
        f"{app_id if not es_mod else workshop_id}"
    )

    if job_dir.exists():
        _rmtree(job_dir)

    job_dir.mkdir(parents=True, exist_ok=True)
    args.extend(["-dir", str(job_dir)])

    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            stdin=asyncio.subprocess.PIPE,
        )

        salida = ""
        buffer = ""
        code_asked = False

        last_update = time.time()
        last_data_time = time.time()
        last_size_check = time.time()
        last_bytes_descargados = 0

        TIMEOUT_INACTIVIDAD = 60
        ultimo_detalle = "Iniciando conexión..."
        estado_actual = "Iniciando DepotDownloader..."
        porcentaje_actual = 0.0
        porcentaje_real_detectado = False

        while True:
            if cancel_event and cancel_event.is_set():
                process.kill()
                await process.wait()
                return (
                    False,
                    "🛑 Descarga cancelada por el usuario.",
                )

            if process.returncode is not None:
                break

            try:
                chunk = await asyncio.wait_for(
                    process.stdout.read(4096),
                    timeout=1.0,
                )

                if not chunk:
                    break

                texto = chunk.decode(errors="ignore")
                salida += texto
                buffer += texto
                last_data_time = time.time()

                # DepotDownloader puede actualizar la misma línea con \r.
                lineas_procesar = re.split(r"[\r\n]+", buffer)
                buffer = lineas_procesar.pop()

                for line_strip in lineas_procesar:
                    line_strip = _limpiar_salida_proceso(line_strip)
                    if not line_strip:
                        continue

                    ultimo_detalle = line_strip[:180]
                    estado_actual = _estado_depot(line_strip)

                    porcentaje = _extraer_porcentaje(line_strip)
                    if porcentaje is not None:
                        porcentaje_actual = porcentaje
                        porcentaje_real_detectado = True

                    lower_line = line_strip.lower()

                    if any(
                        keyword in lower_line
                        for keyword in [
                            "two-factor",
                            "steamguard",
                            "steam guard",
                            "code:",
                            "auth code",
                        ]
                    ):
                        if not code_asked and code_callback:
                            code_asked = True
                            code = await code_callback()

                            if code and process.stdin:
                                process.stdin.write(
                                    f"{code}\n".encode()
                                )
                                await process.stdin.drain()

                await asyncio.sleep(0.05)

                if (
                    progress
                    and time.time() - last_update > 3
                ):
                    last_update = time.time()
                    ahora = time.time()

                    if ahora - last_size_check >= 1:
                        bytes_descargados = await asyncio.to_thread(
                            _tamano_carpeta,
                            job_dir,
                        )
                        intervalo = max(ahora - last_size_check, 0.1)
                        velocidad = max(
                            0,
                            bytes_descargados - last_bytes_descargados,
                        ) / intervalo

                        last_bytes_descargados = bytes_descargados
                        last_size_check = ahora
                    else:
                        bytes_descargados = last_bytes_descargados
                        velocidad = 0

                    if porcentaje_real_detectado:
                        texto_progreso = (
                            f"📊 Progreso reportado por DepotDownloader: "
                            f"{porcentaje_actual:.1f}%"
                        )
                    else:
                        texto_progreso = (
                            "📊 DepotDownloader todavía no ha reportado "
                            "un porcentaje."
                        )

                    await progress(
                        porcentaje_actual,
                        estado_actual,
                        f"{texto_progreso}\n"
                        f"📦 Descargado: {_fmt_size(bytes_descargados)}\n"
                        f"🚀 Velocidad aproximada: {_fmt_size(velocidad)}/s\n"
                        f"📝 {ultimo_detalle}",
                    )

            except asyncio.TimeoutError:
                if process.returncode is not None:
                    break

                if (
                    time.time() - last_data_time
                    > TIMEOUT_INACTIVIDAD
                ):
                    process.kill()
                    await process.wait()

                    if code_asked:
                        return (
                            False,
                            "🔐 La cuenta pidió código "
                            "Steam Guard y no se validó "
                            "a tiempo.",
                        )

                    return (
                        False,
                        "⏳ Tiempo de espera agotado "
                        "(posible bloqueo de IP).",
                    )

                if (
                    progress
                    and time.time() - last_update > 5
                ):
                    last_update = time.time()

                    restante = int(
                        TIMEOUT_INACTIVIDAD
                        - (time.time() - last_data_time)
                    )

                    bytes_descargados = await asyncio.to_thread(
                        _tamano_carpeta,
                        job_dir,
                    )

                    if porcentaje_real_detectado:
                        texto_progreso = (
                            f"Progreso reportado por DepotDownloader: "
                            f"{porcentaje_actual:.1f}%"
                        )
                    else:
                        texto_progreso = (
                            "Esperando nueva salida de DepotDownloader; "
                            "porcentaje no disponible."
                        )

                    await progress(
                        porcentaje_actual,
                        estado_actual,
                        f"{texto_progreso}\n"
                        f"📦 Descargado: {_fmt_size(bytes_descargados)}\n"
                        f"📝 {ultimo_detalle}\n"
                        f"⏳ Sin salida nueva; quedan {restante}s antes "
                        f"del timeout.",
                    )

                await asyncio.sleep(0.1)

        # Procesa el último fragmento, que puede no terminar en salto de línea.
        buffer = _limpiar_salida_proceso(buffer)
        if buffer:
            ultimo_detalle = buffer[:180]
            estado_actual = _estado_depot(buffer)
            porcentaje = _extraer_porcentaje(buffer)
            if porcentaje is not None:
                porcentaje_actual = porcentaje
                porcentaje_real_detectado = True

        await process.wait()

        salida_lower = salida.lower()

        if "invalid password" in salida_lower:
            return False, "🔑 Contraseña incorrecta."

        if (
            "no subscription" in salida_lower
            or "no licenses" in salida_lower
            or "no license" in salida_lower
            or "cuenta sin licencia" in salida_lower
        ):
            return (
                False,
                "🚫 La cuenta no tiene licencia "
                "para este juego.",
            )

        frases_sin_acceso = (
            "access unavailable",
            "access denied",
            "no access",
            "not authorized",
            "not available for this account",
            "acceso no disponible",
            "acceso no disponible para esta cuenta",
        )

        if any(frase in salida_lower for frase in frases_sin_acceso):
            return False, "🚫 La cuenta no tiene acceso disponible."

        if code_asked and process.returncode != 0:
            return (
                False,
                "🔐 La cuenta requiere clave "
                "de Steam Guard (2FA) y falló.",
            )

        if process.returncode != 0:
            lineas = [
                linea.strip()
                for linea in salida.splitlines()
                if linea.strip()
            ]

            if lineas:
                return (
                    False,
                    "❌ Error:\n"
                    + "\n".join(lineas[-3:])[:300],
                )

            return (
                False,
                "❌ DepotDownloader falló "
                "sin devolver mensaje.",
            )

        if progress:
            await progress(
                100.0,
                "Descarga completada.",
                "✅ DepotDownloader terminó correctamente.",
            )

        return True, salida

    except Exception as e:
        return False, f"❌ Error: {str(e)}"


async def comprimir_en_partes(
    origen: str,
    nombre_base: str,
    progress: ProgressCallback = None,
    cancel_event: asyncio.Event = None,
) -> list[str]:

    sevenzz = _preparar_7zip()
    if not sevenzz:
        raise RuntimeError("No se pudo preparar 7-Zip")

    origen = Path(origen)
    salida_base = origen.parent / nombre_base

    cmd = [
        sevenzz,
        "a",
        "-tzip",
        "-mx=1",
        "-bsp1",
        f"-v{ZIP_PART_MB}m",
        str(salida_base) + ".zip",
        str(origen) + "/*",
    ]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )

    buffer = ""
    ultimo_detalle = "Iniciando compresión con 7-Zip..."
    porcentaje_actual = 0.0
    siguiente_aviso = 10
    last_update = 0.0

    while True:
        if cancel_event and cancel_event.is_set():
            proc.kill()
            await proc.wait()
            raise RuntimeError(
                "🛑 Compresión cancelada por el usuario."
            )

        try:
            chunk = await asyncio.wait_for(
                proc.stdout.read(4096),
                timeout=0.5,
            )
        except asyncio.TimeoutError:
            if proc.returncode is not None:
                break
            continue

        if not chunk:
            break

        texto = chunk.decode(errors="ignore")
        buffer += texto

        # 7-Zip puede actualizar el porcentaje usando \r en vez de \n.
        lineas = re.split(r"[\r\n]+", buffer)
        buffer = lineas.pop()

        for linea in lineas:
            linea_limpia = _limpiar_salida_proceso(linea)
            if linea_limpia:
                ultimo_detalle = linea_limpia[:180]

        # Examina también el fragmento que aún no termina en salto de línea.
        fragmento = _limpiar_salida_proceso(buffer)
        if fragmento:
            ultimo_detalle = fragmento[:180]

        porcentaje = _extraer_porcentaje(texto)
        if porcentaje is None:
            porcentaje = _extraer_porcentaje(buffer)

        if porcentaje is not None:
            # La barra no debe retroceder si la salida repite porcentajes.
            porcentaje_actual = max(porcentaje_actual, porcentaje)
            porcentaje_actual = min(porcentaje_actual, 100.0)

            if progress and porcentaje_actual >= siguiente_aviso:
                # Notifica el último múltiplo de 10 alcanzado.
                porcentaje_barra = min(
                    90,
                    int(porcentaje_actual // 10) * 10,
                )

                await progress(
                    float(porcentaje_barra),
                    "Comprimiendo con 7-Zip...",
                    (
                        f"📊 Progreso de compresión: "
                        f"{porcentaje_actual:.1f}%\n"
                        f"🧩 Tamaño por parte: {ZIP_PART_MB} MB\n"
                        f"📝 {ultimo_detalle}"
                    ),
                )

                siguiente_aviso = (
                    int(porcentaje_actual // 10) * 10
                ) + 10

        # Conserva un fragmento corto por si un porcentaje llega partido
        # entre dos lecturas del proceso.
        buffer = buffer[-80:]

        # En caso de que 7-Zip tarde en informar el siguiente porcentaje,
        # mantiene actualizado el detalle sin cambiar la barra.
        if (
            progress
            and time.time() - last_update >= 10
            and porcentaje_actual < 100
        ):
            last_update = time.time()
            await progress(
                porcentaje_actual,
                "Comprimiendo con 7-Zip...",
                (
                    "7-Zip está comprimiendo.\n"
                    f"📊 Último progreso detectado: "
                    f"{porcentaje_actual:.1f}%\n"
                    f"📝 {ultimo_detalle}"
                ),
            )

    await proc.wait()

    if proc.returncode != 0:
        raise RuntimeError(
            f"7-Zip falló con código {proc.returncode}"
        )

    if progress:
        await progress(
            100.0,
            "Compresión completada.",
            "✅ 7-Zip terminó correctamente.",
        )

    zips = sorted(
        origen.parent.glob(f"{nombre_base}.zip.*")
    )

    if not zips:
        single = origen.parent / f"{nombre_base}.zip"
        if single.exists():
            return [str(single)]

        raise RuntimeError(
            "7-Zip no generó ningún archivo de salida"
        )

    archivos_finales = []

    for i, zip_path in enumerate(zips):
        nuevo_nombre = (
            origen.parent
            / f"{nombre_base}.part{i + 1}.zip"
        )

        if zip_path != nuevo_nombre:
            zip_path.rename(nuevo_nombre)

        archivos_finales.append(str(nuevo_nombre))

    return archivos_finales


async def _intentar_con_cuentas(
    ejecutar_fn,
    cuentas: list,
    progress: ProgressCallback = None,
    cancel_event: asyncio.Event = None,
) -> tuple[bool, str, Optional[str]]:

    if not cuentas:
        return (
            False,
            "❌ No hay cuentas disponibles "
            "para intentar.",
            None,
        )

    errores = []

    for idx, (user, pwd) in enumerate(cuentas):
        if cancel_event and cancel_event.is_set():
            return (
                False,
                "🛑 Descarga cancelada "
                "por el usuario.",
                None,
            )

        etiqueta = user if user else "anónimo"
        texto_cuenta = (
            f"Cuenta {idx + 1}/{len(cuentas)}: "
            f"{etiqueta}"
        )

        async def wrapped_progress(
            pct,
            estado_original,
            detalle,
            tc=texto_cuenta,
        ):
            if progress:
                await progress(
                    pct,
                    f"{tc} | {estado_original}",
                    detalle,
                )

        try:
            exito, salida = await ejecutar_fn(
                user,
                pwd,
                wrapped_progress,
                cancel_event,
            )

        except Exception as e:
            errores.append(
                f"• `{etiqueta}`: excepción {e}"
            )
            continue

        if not exito:
            if "cancelada por el usuario" in salida.lower():
                return False, salida, None

            lineas = [
                linea.strip()
                for linea in salida.splitlines()
                if linea.strip()
            ]

            if len(lineas) > 1:
                err_corto = (
                    " | ".join(lineas[-2:])[:200]
                )
            else:
                err_corto = salida[:200]

            errores.append(
                f"• `{etiqueta}`: {err_corto}"
            )

            salida_lower = salida.lower()

            # Sin licencia o sin acceso: continuar inmediatamente
            # con la siguiente cuenta, sin pausa.
            acceso_no_disponible = any(
                frase in salida_lower
                for frase in (
                    "no tiene licencia",
                    "no subscription",
                    "no licenses",
                    "no license",
                    "no tiene acceso disponible",
                    "access unavailable",
                    "access denied",
                    "no access",
                    "not authorized",
                    "not available for this account",
                    "acceso no disponible",
                )
            )

            if acceso_no_disponible:
                continue

            # Mantener la pausa para contraseña incorrecta,
            # Steam Guard o Rate Limit.
            if any(
                error in salida_lower
                for error in (
                    "contraseña incorrecta",
                    "rate limit",
                    "steam guard",
                )
            ):
                print(
                    "[THROTTLE] Esperando 60s "
                    "antes de la siguiente cuenta "
                    "para evitar bloqueo de IP..."
                )

                for _ in range(60):
                    if (
                        cancel_event
                        and cancel_event.is_set()
                    ):
                        return (
                            False,
                            "🛑 Descarga cancelada "
                            "por el usuario.",
                            None,
                        )

                    await asyncio.sleep(1)

            continue

        return True, salida, etiqueta

    if len(errores) == 1:
        return (
            False,
            f"❌ **Error de cuenta:**\n"
            f"{errores[0]}",
            None,
        )

    return (
        False,
        "❌ **Todas las cuentas fallaron:**\n"
        + "\n".join(errores),
        None,
    )


async def procesar_juego(
    app_id: str,
    cuentas: list,
    progress: ProgressCallback = None,
    code_callback: CodeCallback = None,
    cancel_event: asyncio.Event = None,
):

    libre = obtener_espacio_libre_gb()

    if libre < (
        MAX_GAME_SIZE_GB
        + ESPACIO_MINIMO_GB
    ):
        return (
            False,
            f"Espacio insuficiente. "
            f"Libre: {libre:.2f} GB.",
            [],
            {},
        )

    async def _intento(
        username,
        password,
        p_cb,
        c_ev,
    ):
        return await ejecutar_depotdownloader(
            app_id,
            username,
            password,
            p_cb,
            False,
            code_callback=code_callback,
            cancel_event=c_ev,
        )

    (
        exito,
        salida,
        cuenta_usada,
    ) = await _intentar_con_cuentas(
        _intento,
        cuentas,
        progress,
        cancel_event,
    )

    job_dir = TEMP_DIR / f"juego_{app_id}"

    if not exito:
        _rmtree(job_dir)
        return False, salida, [], {}

    archivos = (
        [
            f
            for f in job_dir.rglob("*")
            if f.is_file()
        ]
        if job_dir.exists()
        else []
    )

    tamaño = (
        sum(
            f.stat().st_size
            for f in archivos
        ) / (1024 ** 3)
        if archivos
        else 0.0
    )

    if not archivos or tamaño == 0:
        _rmtree(job_dir)
        return (
            False,
            "⚠️ No se descargaron archivos "
            f"(última cuenta: {cuenta_usada}).",
            [],
            {},
        )

    if tamaño > MAX_GAME_SIZE_GB:
        _rmtree(job_dir)
        return (
            False,
            f"El juego pesa {tamaño:.2f} GB "
            "y supera el límite.",
            [],
            {},
        )

    info_juego = _obtener_info_juego(app_id)
    info_juego["cuenta_usada"] = cuenta_usada

    try:
        zips = await comprimir_en_partes(
            str(job_dir),
            info_juego["nombre"],
            progress=progress,
            cancel_event=cancel_event,
        )

    except Exception as e:
        _rmtree(job_dir)
        return False, str(e), [], {}

    _rmtree(job_dir)

    return (
        True,
        f"Descargado ({tamaño:.2f} GB) "
        f"con {cuenta_usada}",
        zips,
        info_juego,
    )


async def procesar_mod(
    app_id: str,
    workshop_id: str,
    cuentas: list,
    progress: ProgressCallback = None,
    code_callback: CodeCallback = None,
    cancel_event: asyncio.Event = None,
):

    libre = obtener_espacio_libre_gb()

    if libre < (
        MAX_GAME_SIZE_GB
        + ESPACIO_MINIMO_GB
    ):
        return (
            False,
            f"Espacio insuficiente. "
            f"Libre: {libre:.2f} GB.",
            [],
            {},
        )

    async def _intento(
        username,
        password,
        p_cb,
        c_ev,
    ):
        return await ejecutar_depotdownloader(
            app_id,
            username,
            password,
            p_cb,
            True,
            workshop_id,
            code_callback=code_callback,
            cancel_event=c_ev,
        )

    (
        exito,
        salida,
        cuenta_usada,
    ) = await _intentar_con_cuentas(
        _intento,
        cuentas,
        progress,
        cancel_event,
    )

    job_dir = TEMP_DIR / f"mod_{workshop_id}"

    if not exito:
        _rmtree(job_dir)
        return False, salida, [], []

    archivos = (
        [
            f
            for f in job_dir.rglob("*")
            if f.is_file()
        ]
        if job_dir.exists()
        else []
    )

    tamaño = (
        sum(
            f.stat().st_size
            for f in archivos
        ) / (1024 ** 3)
        if archivos
        else 0.0
    )

    if not archivos or tamaño == 0:
        _rmtree(job_dir)
        return (
            False,
            "⚠️ No se descargó el mod "
            f"(última cuenta: {cuenta_usada}).",
            [],
            [],
        )

    info_base = _obtener_info_juego(app_id)
    info_mod = _obtener_info_mod(workshop_id)

    nombre_mod = (
        info_mod["nombre"]
        if info_mod["nombre"]
        else f"Mod_{workshop_id}"
    )

    nombre_zip = re.sub(
        r'[\\/*?:"<>|]',
        "",
        nombre_mod,
    )[:80].strip()

    if not nombre_zip:
        nombre_zip = f"Mod_{workshop_id}"

    try:
        zips = await comprimir_en_partes(
            str(job_dir),
            nombre_zip,
            progress=progress,
            cancel_event=cancel_event,
        )

    except Exception as e:
        _rmtree(job_dir)
        return False, str(e), [], []

    _rmtree(job_dir)

    info_final = {
        "nombre": nombre_mod,
        "descripcion": info_mod["descripcion"],
        "poster": (
            info_mod.get("poster")
            or info_base.get("poster")
        ),
        "requisitos": "",
        "dependencias": (
            info_mod.get("dependencias", [])
        ),
        "juego_base": (
            info_base.get("nombre")
            or f"AppID {app_id}"
        ),
        "cuenta_usada": cuenta_usada,
    }

    return (
        True,
        f"Descargado ({tamaño:.2f} GB) "
        f"con {cuenta_usada}",
        zips,
        info_final,
    )


def limpiar_todo():
    if TEMP_DIR.exists():
        for item in TEMP_DIR.iterdir():
            if item.is_dir():
                _rmtree(item)
            else:
                try:
                    item.unlink()
                except Exception:
                    pass
