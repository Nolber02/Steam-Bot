import urllib.request
import urllib.parse
import json
import re
import html

STEAM_SEARCH_URL = "https://store.steampowered.com/api/storesearch/?term={}&l=spanish&cc=US"
_APPDETAILS_URL = "https://store.steampowered.com/api/appdetails?appids={}&l=spanish&cc=US"


def buscar_juegos_steam(termino: str, max_resultados: int = 10) -> list[dict]:
    if not termino or not termino.strip():
        return []
    url = STEAM_SEARCH_URL.format(urllib.parse.quote(termino.strip()))
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        items = data.get("items", [])
        resultados = []
        for item in items[:max_resultados]:
            app_id = item.get("id")
            if not app_id:
                continue
            resultados.append({
                "id": app_id,
                "name": item.get("name", f"App {app_id}"),
                "tiny_image": item.get("tiny_image"),
                "url": f"https://store.steampowered.com/app/{app_id}/",
            })
        return resultados
    except Exception as e:
        print(f"[STEAM SEARCH] Error: {e}")
        return []


def resolver_appid(termino: str) -> str:
    if termino.isdigit():
        return termino
    juegos = buscar_juegos_steam(termino, max_resultados=1)
    if juegos:
        return str(juegos[0]["id"])
    return None


def obtener_detalles_juego(app_id: int) -> dict:
    resultado = {"espacio": "No especificado", "generos": "", "descripcion": ""}
    try:
        req = urllib.request.Request(_APPDETAILS_URL.format(app_id), headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        if not data or str(app_id) not in data or not data[str(app_id)].get("success"):
            return resultado

        game = data[str(app_id)]["data"]
        generos_lista = game.get("genres", [])
        if generos_lista:
            resultado["generos"] = ", ".join(g["description"] for g in generos_lista)
        
        desc = game.get("short_description", "")
        if desc:
            desc_limpia = re.sub(r'<[^>]+>', '', desc).strip()
            resultado["descripcion"] = desc_limpia[:200] + "..." if len(desc_limpia) > 200 else desc_limpia

        reqs = game.get("pc_requirements", {})
        if isinstance(reqs, dict):
            texto = (reqs.get("minimum", "") or "") + " " + (reqs.get("recommended", "") or "")
            texto = re.sub(r"<[^>]+>", " ", texto)
            texto = re.sub(r"\s+", " ", texto)
            patrones = [
                r"(?:storage|espacio(?:\s+en\s+disco)?|disco|hdd|ssd)\s*:?\s*([\d.,]+\s*(?:gb|mb|tb))",
                r"([\d.,]+\s*(?:gb|mb|tb))\s*(?:available|disponibles?|de\s+espacio|space)",
            ]
            for pat in patrones:
                m = re.search(pat, texto, re.IGNORECASE)
                if m:
                    resultado["espacio"] = m.group(1).upper().replace(",", ".")
                    break
    except Exception as e:
        print(f"[STEAM SEARCH] Error obteniendo detalles de {app_id}: {e}")
    return resultado


_cache_detalles = {}
def obtener_detalles_juego_cached(app_id: int) -> dict:
    if app_id in _cache_detalles:
        return _cache_detalles[app_id]
    valor = obtener_detalles_juego(app_id)
    _cache_detalles[app_id] = valor
    return valor


def buscar_mods_workshop(appid: str, search_text: str = "", max_resultados: int = 10) -> list[dict]:
    if search_text:
        url = f"https://steamcommunity.com/workshop/browse/?appid={appid}&searchtext={urllib.parse.quote(search_text)}&browsesort=textsearch&section=readytouseitems&num_per_page=30"
    else:
        url = f"https://steamcommunity.com/workshop/browse/?appid={appid}&browsesort=trend&section=readytouseitems&num_per_page=30"
    
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9,es;q=0.8"
        })
        with urllib.request.urlopen(req, timeout=15) as resp:
            html_text = resp.read().decode("utf-8", errors="ignore")

        resultados = []
        vistos = set()

        patron_bloques = r'<a[^>]*href="https://steamcommunity.com/sharedfiles/filedetails/\?id=(\d+)[^"]*"[^>]*>(.*?)</a>'
        matches = re.findall(patron_bloques, html_text, re.DOTALL)

        for mod_id, bloque in matches:
            if mod_id in vistos:
                continue
            
            img_match = re.search(r'<img[^>]*src="([^"]+)"', bloque)
            img_url = img_match.group(1) if img_match else ""
            
            titulo_match = re.search(r'<div[^>]*class="[^"]*workshopItemTitle[^"]*"[^>]*>(.*?)</div>', bloque, re.DOTALL)
            titulo = titulo_match.group(1) if titulo_match else ""
            
            if not titulo:
                titulo = re.sub(r'<[^>]+>', '', bloque).strip()

            if not titulo:
                continue

            titulo = html.unescape(re.sub(r'\s+', ' ', titulo)).strip()
            
            resultados.append({
                "id": mod_id,
                "name": titulo,
                "tiny_image": img_url,
                "url": f"https://steamcommunity.com/sharedfiles/filedetails/?id={mod_id}",
            })
            vistos.add(mod_id)

            if len(resultados) >= max_resultados:
                break

        if not resultados:
            patron_respaldo = r'data-publishedfileid="(\d+)".*?<img[^>]*src="([^"]+)".*?<div class="workshopItemTitle[^"]*">([^<]+)</div>'
            matches_respaldo = re.findall(patron_respaldo, html_text, re.DOTALL)
            for app_id, img, titulo in matches_respaldo[:max_resultados]:
                if app_id not in vistos:
                    resultados.append({
                        "id": app_id,
                        "name": html.unescape(re.sub(r'\s+', ' ', titulo)).strip(),
                        "tiny_image": img,
                        "url": f"https://steamcommunity.com/sharedfiles/filedetails/?id={app_id}",
                    })
                    vistos.add(app_id)

        return resultados
    except Exception as e:
        print(f"[STEAM SEARCH] Error buscando mods: {e}")
        return []


def obtener_dlcs_juego(app_id: str) -> list[dict]:
    url_base = f"https://store.steampowered.com/api/appdetails?appids={app_id}&l=spanish"
    try:
        req = urllib.request.Request(url_base, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        
        if not data or str(app_id) not in data or not data[str(app_id)].get("success"):
            return []
            
        game_data = data[str(app_id)]["data"]
        dlc_ids = game_data.get("dlc", [])
        
        if not dlc_ids:
            return []
            
        resultados = []
        for i in range(0, len(dlc_ids), 10):
            chunk = dlc_ids[i:i+10]
            ids_str = ",".join(str(x) for x in chunk)
            url_dlcs = f"https://store.steampowered.com/api/appdetails?appids={ids_str}&l=spanish"
            
            req_dlc = urllib.request.Request(url_dlcs, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req_dlc, timeout=10) as resp_dlc:
                data_dlc = json.loads(resp_dlc.read().decode("utf-8"))
            
            for dlc_id in chunk:
                if str(dlc_id) in data_dlc and data_dlc[str(dlc_id)].get("success"):
                    d_data = data_dlc[str(dlc_id)]["data"]
                    resultados.append({
                        "id": str(dlc_id),
                        "name": d_data.get("name", f"DLC {dlc_id}"),
                        "tiny_image": d_data.get("header_image"),
                        "url": f"https://store.steampowered.com/app/{dlc_id}/"
                    })
                else:
                    resultados.append({
                        "id": str(dlc_id),
                        "name": f"DLC {dlc_id}",
                        "tiny_image": None,
                        "url": f"https://store.steampowered.com/app/{dlc_id}/"
                    })
        return resultados
    except Exception as e:
        print(f"[STEAM SEARCH] Error obteniendo DLCs de {app_id}: {e}")
        return []