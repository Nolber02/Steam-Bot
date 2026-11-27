import sqlite3
from pathlib import Path
from datetime import datetime

DB_PATH = Path(__file__).resolve().parent / "steam_data.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS steam_accounts (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            password TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS steam_accounts_pool (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            activa INTEGER DEFAULT 1,
            ultima_vez TEXT,
            nota TEXT
        )
    """)
    conn.commit()
    conn.close()


def guardar_cuenta(user_id: int, username: str, password: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO steam_accounts (user_id, username, password)
        VALUES (?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET username=?, password=?
    """, (user_id, username, password, username, password))
    conn.commit()
    conn.close()


def obtener_cuenta(user_id: int) -> tuple:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT username, password FROM steam_accounts WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    conn.close()
    return row if row else (None, None)


def eliminar_cuenta(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM steam_accounts WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()


# ─── POOL DE CUENTAS ───
def agregar_cuenta_pool(username: str, password: str, nota: str = "") -> tuple[bool, str]:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    try:
        cursor.execute(
            "INSERT INTO steam_accounts_pool (username, password, nota) VALUES (?, ?, ?)",
            (username, password, nota),
        )
        conn.commit()
        return True, f"✅ Cuenta `{username}` añadida al pool."
    except sqlite3.IntegrityError:
        cursor.execute(
            "UPDATE steam_accounts_pool SET password=?, activa=1, nota=? WHERE username=?",
            (password, nota, username),
        )
        conn.commit()
        return True, f"🔄 Cuenta `{username}` actualizada."
    finally:
        conn.close()


def eliminar_cuenta_pool(username: str) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM steam_accounts_pool WHERE username=?", (username,))
    changed = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return changed


def listar_cuentas_pool(solo_activas: bool = True) -> list[tuple]:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    if solo_activas:
        cursor.execute("SELECT username, password, nota FROM steam_accounts_pool WHERE activa=1 ORDER BY id ASC")
    else:
        cursor.execute("SELECT username, password, nota FROM steam_accounts_pool ORDER BY id ASC")
    rows = cursor.fetchall()
    conn.close()
    return rows


def marcar_cuenta_usada(username: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE steam_accounts_pool SET ultima_vez=? WHERE username=?",
        (datetime.utcnow().isoformat(timespec="seconds"), username),
    )
    conn.commit()
    conn.close()


def desactivar_cuenta_pool(username: str) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("UPDATE steam_accounts_pool SET activa=0 WHERE username=?", (username,))
    changed = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return changed


def activar_cuenta_pool(username: str) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("UPDATE steam_accounts_pool SET activa=1 WHERE username=?", (username,))
    changed = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return changed


init_db()