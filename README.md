# Steam-Bot

Bot privado de Telegram para buscar, descargar y subir juegos, DLC y mods de Steam mediante Steam DepotDownloader.

Permite gestionar cuentas de Steam, utilizar un pool de cuentas con reintentos automáticos y enviar los archivos descargados directamente a Telegram.

---

## ✨ Características

- Descarga de juegos mediante AppID o enlaces de Steam.
- Descarga de mods desde Steam Workshop.
- Detección automática del juego asociado a un mod.
- Descargas manuales mediante `/mod APP_ID WORKSHOP_ID`.
- Compresión automática en partes ZIP.
- Cancelación de descargas.
- Reintentos automáticos entre varias cuentas.
- Búsqueda `inline` de juegos, mods y DLC.
- Gestión de cuentas personales y pool de cuentas.
- Compatibilidad con Steam Guard.
- Solo responde al propietario configurado.

---

## 🧩 Requisitos

- Python 3.9 o superior
- `curl`
- `tar`
- `unzip`
- Conexión a Internet
- Cuenta de Telegram creada mediante [@BotFather](https://t.me/BotFather)
- API ID y API Hash obtenidos desde [my.telegram.org](https://my.telegram.org)

El bot descarga automáticamente:

- **DepotDownloader**
- **7-Zip**

---

## 📥 Instalación

### 1. Clonar el repositorio

```bash
git clone https://github.com/usuario/repositorio.git
cd repositorio

## 2. Crear un entorno virtual

```bash
python -m venv venv
source venv/bin/activate
```

En Windows:

```bash
venv\Scripts\activate
```

## 3. Instalar dependencias

```bash
pip install -r requirements.txt
```

## 4. Configurar variables de entorno

```env
API_ID=123456
API_HASH=tu_api_hash
BOT_TOKEN=tu_bot_token
OWNER_ID=123456789
STEAM_SESSION_IN_MEMORY=1
```

- `API_ID`: identificador de API de Telegram.
- `API_HASH`: hash de API de Telegram.
- `BOT_TOKEN`: token proporcionado por BotFather.
- `OWNER_ID`: ID numérico del administrador.
- `STEAM_SESSION_IN_MEMORY`: `1` evita crear archivos de sesión permanentes.

Las variables de entorno tienen prioridad sobre `steam_config.ini`.

## ⚙️ Configuración

El archivo `steam_config.ini` permite ajustar los límites:

```ini
[Steam]
max_game_size_gb = 10
zip_part_size_mb = 512
steamcmd_timeout = 3600
```

### Opciones disponibles

- `max_game_size_gb`: tamaño máximo permitido para cada juego.
- `zip_part_size_mb`: tamaño aproximado de cada parte ZIP.
- `steamcmd_timeout`: tiempo máximo configurado para operaciones de Steam.

## ▶️ Ejecutar el bot

```bash
python steam_bot.py
```

Al iniciar, el bot:

- Conecta con Telegram.
- Registra los comandos y handlers inline.
- Envía un mensaje de inicio al propietario.
- Prepara las carpetas temporales necesarias.

## 🤖 Comandos disponibles

### Cuenta personal

| Comando | Descripción |
|---|---|
| `/cuenta` | Mostrar la cuenta personal configurada |
| `/cuenta <usuario> <contraseña>` | Guardar cuenta personal |
| `/cuenta anonimo` | Activar el modo anónimo |
| `/cuenta remove` | Eliminar la cuenta personal |

### Pool de cuentas

| Comando | Descripción |
|---|---|
| `/addcuenta <usuario> <contraseña> [nota]` | Añadir o actualizar una cuenta |
| `/delcuenta <usuario>` | Eliminar una cuenta del pool |
| `/cuentas` | Listar todas las cuentas |
| `/oncuenta <usuario>` | Activar una cuenta |
| `/offcuenta <usuario>` | Desactivar una cuenta |

### Sistema

| Comando | Descripción |
|---|---|
| `/start` | Mostrar el menú principal |
| `/help` | Mostrar la ayuda |
| `/status` | Mostrar el estado del sistema |
| `/limpiar` | Eliminar archivos temporales |
| `/mod <app_id> <workshop_id>` | Descargar un mod manualmente |

## 🎮 Descargar juegos

Envía al bot un enlace de Steam:

```text
https://store.steampowered.com/app/108600
```

El bot:

- Obtiene la información del juego.
- Comprueba el espacio disponible.
- Descarga mediante DepotDownloader.
- Detecta Steam Guard si es necesario.
- Comprime los archivos en partes ZIP.
- Sube las partes al chat de Telegram.

## 🧩 Descargar mods

Envía un enlace del Workshop:

```text
https://steamcommunity.com/sharedfiles/filedetails/?id=123456789
```

También puedes usar el comando manual:

```text
/mod 108600 123456789
```

El bot detecta el nombre del mod, sus dependencias y el juego base.

## 🔍 Búsquedas inline

Escribe el nombre del bot seguido de una búsqueda.

### Buscar juegos

```text
@TuBot project zomboid
```

### Mostrar mods populares

```text
@TuBot mods project zomboid
```

También puedes usar el AppID:

```text
@TuBot mods 108600
```

### Buscar un mod específico

```text
@TuBot mods 108600 | vehicle
```

```text
@TuBot mods project zomboid | vehicle
```

### Buscar DLC

```text
@TuBot dlc project zomboid
```

## 🔐 Steam Guard

Si Steam solicita autenticación adicional:

1. El bot mostrará una solicitud de Steam Guard.
2. Envía el código directamente al bot.
3. Tendrás hasta 5 minutos para introducirlo.
4. El proceso continuará automáticamente.

## 🗂️ Estructura del proyecto

```text
.
├── steam_bot.py          # Punto de entrada del bot
├── steam_commands.py     # Comandos y búsquedas inline
├── steam_engine.py       # Descargas y compresión
├── steam_search.py       # Consultas a Steam
├── database.py           # SQLite y pool de cuentas
├── steam_config.ini      # Configuración
├── steam_data.db         # Base de datos SQLite
├── requirements.txt      # Dependencias
├── temp_steam_dir/       # Archivos temporales
├── depotdownloader/      # DepotDownloader
└── 7zip_bin/             # 7-Zip
```

## 🧹 Limpieza de archivos

Los archivos temporales se eliminan automáticamente después de:

- Comprimir los archivos descargados.
- Finalizar una descarga.
- Detectar errores críticos.

También pueden eliminarse manualmente:

```text
/limpiar
```

Las partes ZIP se eliminan después de enviarlas a Telegram.

## 🛑 Cancelar una descarga

Durante una descarga:

1. Pulsa el botón **Cancelar descarga**.
2. Se detendrá el proceso de DepotDownloader.
3. Los archivos temporales se eliminarán cuando sea posible.

## ⚠️ Consideraciones

- Las cuentas deben estar autorizadas para Steam Guard.
- Algunas cuentas pueden requerir verificación adicional.
- Steam puede bloquear temporalmente una cuenta o una dirección IP.
- El tamaño máximo depende de `max_game_size_gb`.
- El bot está diseñado para funcionar como bot privado.
- Las cuentas y contraseñas se almacenan localmente.

Mantén protegida la base de datos `steam_data.db` y nunca compartas públicamente las credenciales.

## 📦 Despliegue

Para ejecutar el bot sin archivos de sesión permanentes:

```env
STEAM_SESSION_IN_MEMORY=1
```

Recomendaciones:

- Usar variables de entorno.
- Reservar suficiente espacio libre.
- Proteger el archivo SQLite y las credenciales.

## 🤝 Contribuciones

Las contribuciones son bienvenidas:

1. Haz un fork del proyecto.
2. Crea una rama:

   ```bash
   git checkout -b feature/nueva-funcion
   ```

3. Realiza los cambios:

   ```bash
   git commit -m "Añade una nueva función"
   ```

4. Envía la rama:

   ```bash
   git push origin feature/nueva-funcion
   ```

5. Abre un Pull Request.

## ⚖️ Uso responsable

Este proyecto utiliza servicios y herramientas relacionadas con Steam. Úsalo únicamente con cuentas propias y respetando los términos de servicio de Steam, los derechos de los propietarios de los contenidos y las leyes aplicables.
