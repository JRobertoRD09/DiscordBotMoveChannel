# DiscordBotMoveChannel

Bot de Discord (discord.py 2.4+) con el comando `/juntar destino:<canal de voz>`, que mueve a todas las personas conectadas en cualquier canal de voz del servidor hacia el canal destino, y un módulo de inscripción de parcelas del clan (`/parcelas`, en `parcelas.py`).

## Variables de entorno

| Variable | Qué es |
|---|---|
| `DISCORD_TOKEN` | Token del bot (Developer Portal → Bot → Reset Token). Nunca lo subas al repo. |
| `GUILD_ID` | ID del servidor (modo desarrollador en Discord → clic derecho al servidor → Copiar ID). |
| `CANAL_REVISION_ID` | Canal (privado) donde llegan las solicitudes de parcelas para que los admins las aprueben o rechacen. |
| `CANAL_LISTA_ID` | Canal donde el bot publica la lista de parcelas aprobadas. |
| `ROL_REVISOR_ID` | Opcional. Rol que puede aprobar o rechazar, además de quien tenga **Gestionar servidor**. El rol debe estar marcado como mencionable para que le llegue el aviso. |

Si falta alguna (salvo `ROL_REVISOR_ID`), el bot muestra el error en consola y se detiene.

## Configurar el bot en el Developer Portal

1. En https://discord.com/developers/applications crea la aplicación y, en **Bot**, copia el token.
2. No hace falta activar ningún *Privileged Gateway Intent* (el bot solo usa Guilds y Voice States).
3. En **OAuth2 → URL Generator** marca los scopes `bot` y `applications.commands`, y los permisos **Move Members**, **Connect**, **View Channels**, **Send Messages**, **Embed Links** y **Read Message History**. Abre el enlace e invita el bot a tu servidor.

## Desplegar en Bot-Hosting.net

1. Sube `main.py`, `parcelas.py` y `requirements.txt` a la raíz del servidor (o conecta este repo).
2. En las variables de entorno del panel agrega `DISCORD_TOKEN`, `GUILD_ID`, `CANAL_REVISION_ID`, `CANAL_LISTA_ID` y, si lo usas, `ROL_REVISOR_ID`.
3. Inicia el servidor. En la consola debe aparecer `Sincronizados 2 comando(s)` y `Conectado como ...`.

## Uso

- `/juntar destino:<canal>` solo lo ven quienes tienen el permiso **Mover miembros**.
- La respuesta es efímera e indica cuántas personas se movieron y cuántas fallaron.
- Si al bot le falta **Mover miembros** o **Conectar** en el canal destino, lo dice antes de mover a nadie.
- Ojo: el bot también necesita poder ver y mover gente en los canales de origen; quien esté en un canal donde no tenga permisos se cuenta como fallo.

### Parcelas

- `/parcelas panel` publica en el canal actual el botón **Inscribir parcela**. `/parcelas lista` refresca la lista y `/parcelas quitar solicitud:<N>` saca una parcela aprobada. Solo los ve quien tenga **Gestionar servidor**.
- El miembro elige Tier, Distrito y Número, le pone nombre, y la solicitud llega a `CANAL_REVISION_ID` con botones Aprobar y Rechazar. Le avisa por DM el resultado.
- Los botones siguen funcionando después de reiniciar el bot.
- Los datos se guardan en `parcelas.json` junto a `main.py` (no se sube al repo). Si lo borras, se pierden las parcelas inscritas.
- Los distritos de cada tier (`DISTRITOS_POR_TIER`, máximo 25 por tier) y el número máximo de parcela (`NUMERO_MAX`) se editan al inicio de `parcelas.py`. Al elegir un tier solo aparecen sus distritos, y el número se elige en dos pasos (rango y luego número) porque Discord limita cada lista a 25 opciones.

## Ejecutar localmente

```
pip install -r requirements.txt
DISCORD_TOKEN=... GUILD_ID=... CANAL_REVISION_ID=... CANAL_LISTA_ID=... python main.py
```
