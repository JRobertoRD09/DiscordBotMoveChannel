# DiscordBotMoveChannel

Bot de Discord (discord.py 2.4+) con el comando `/juntar destino:<canal de voz>`, que mueve a todas las personas conectadas en cualquier canal de voz del servidor hacia el canal destino.

## Variables de entorno

| Variable | Qué es |
|---|---|
| `DISCORD_TOKEN` | Token del bot (Developer Portal → Bot → Reset Token). Nunca lo subas al repo. |
| `GUILD_ID` | ID del servidor (modo desarrollador en Discord → clic derecho al servidor → Copiar ID). |

Si falta alguna, el bot muestra el error en consola y se detiene.

## Configurar el bot en el Developer Portal

1. En https://discord.com/developers/applications crea la aplicación y, en **Bot**, copia el token.
2. No hace falta activar ningún *Privileged Gateway Intent* (el bot solo usa Guilds y Voice States).
3. En **OAuth2 → URL Generator** marca los scopes `bot` y `applications.commands`, y los permisos **Move Members**, **Connect** y **View Channels**. Abre el enlace e invita el bot a tu servidor.

## Desplegar en Bot-Hosting.net

1. Sube `main.py` y `requirements.txt` a la raíz del servidor (o conecta este repo).
2. En las variables de entorno del panel agrega `DISCORD_TOKEN` y `GUILD_ID`.
3. Inicia el servidor. En la consola debe aparecer `Sincronizados 1 comando(s)` y `Conectado como ...`.

## Uso

- `/juntar destino:<canal>` solo lo ven quienes tienen el permiso **Mover miembros**.
- La respuesta es efímera e indica cuántas personas se movieron y cuántas fallaron.
- Si al bot le falta **Mover miembros** o **Conectar** en el canal destino, lo dice antes de mover a nadie.
- Ojo: el bot también necesita poder ver y mover gente en los canales de origen; quien esté en un canal donde no tenga permisos se cuenta como fallo.

## Ejecutar localmente

```
pip install -r requirements.txt
DISCORD_TOKEN=... GUILD_ID=... python main.py
```
