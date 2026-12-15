"""Bot de Discord que reúne en un canal de voz a todas las personas conectadas en voz.

Variables de entorno requeridas:
    DISCORD_TOKEN      Token del bot (nunca se escribe en el código).
    GUILD_ID           ID del servidor donde se registran los comandos.
    CANAL_REVISION_ID  Canal donde llegan las solicitudes de parcelas (ver parcelas.py).
    CANAL_LISTA_ID     Canal donde se publica la lista de parcelas aprobadas.
    ROL_REVISOR_ID     (opcional) Rol que puede aprobar o rechazar parcelas.
    CANAL_ALARMA_ID    (opcional) Canal donde se publican las alarmas de ataque (ver alarma.py).
    ROL_ALARMA_ID      (opcional) Rol a mencionar en las alarmas; si no está, @everyone.
"""

import logging
import os
import sys

import discord
from discord import app_commands

from alarma import registrar_alarma
from parcelas import registrar_parcelas

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
log = logging.getLogger("bot")


def leer_configuracion() -> tuple[str, int]:
    """Lee DISCORD_TOKEN y GUILD_ID. Si falta alguno o es inválido, avisa y detiene el bot."""
    errores = []

    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        errores.append("Falta la variable de entorno DISCORD_TOKEN (el token del bot).")

    guild_id_texto = os.environ.get("GUILD_ID", "").strip()
    guild_id = 0
    if not guild_id_texto:
        errores.append("Falta la variable de entorno GUILD_ID (el ID del servidor).")
    else:
        try:
            guild_id = int(guild_id_texto)
        except ValueError:
            errores.append(f"GUILD_ID debe ser un número, pero tiene el valor: {guild_id_texto!r}")

    if errores:
        for error in errores:
            log.error(error)
        log.error("Configura las variables de entorno y vuelve a iniciar el bot.")
        sys.exit(1)

    return token, guild_id


TOKEN, GUILD_ID = leer_configuracion()
GUILD = discord.Object(id=GUILD_ID)


class BotJuntar(discord.Client):
    def __init__(self) -> None:
        intents = discord.Intents.none()
        intents.guilds = True
        intents.voice_states = True
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    def enlace_invitacion(self) -> str:
        permisos = discord.Permissions(
            view_channel=True,
            connect=True,
            move_members=True,
            send_messages=True,
            embed_links=True,
            read_message_history=True,
            attach_files=True,
            mention_everyone=True,
            send_tts_messages=True,
        )
        return discord.utils.oauth_url(
            self.application_id or 0, permissions=permisos, scopes=("bot", "applications.commands")
        )

    async def setup_hook(self) -> None:
        # Registra /parcelas y sus botones persistentes antes de sincronizar.
        registrar_parcelas(self, self.tree, GUILD_ID)
        # Registra /alarma, /panel-alarma y sus botones (usa las parcelas aprobadas como bases).
        registrar_alarma(self, self.tree, GUILD_ID)

        # Sincroniza solo en el servidor indicado para que los comandos aparezcan al instante.
        try:
            comandos = await self.tree.sync(guild=GUILD)
        except discord.Forbidden:
            log.error(
                "Discord rechazó registrar los comandos en el servidor %s (403 Missing Access). "
                "Revisa que GUILD_ID sea el ID del SERVIDOR (no de un canal ni de un usuario) y que el bot "
                "esté invitado ahí con los scopes 'bot' y 'applications.commands'.",
                GUILD_ID,
            )
            log.error("Invita el bot con este enlace y reinícialo: %s", self.enlace_invitacion())
            return
        log.info("Sincronizados %d comando(s) en el servidor %s", len(comandos), GUILD_ID)

    async def on_ready(self) -> None:
        log.info("Conectado como %s (ID %s)", self.user, self.user.id if self.user else "?")
        if self.get_guild(GUILD_ID) is None:
            nombres = ", ".join(f"{g.name} ({g.id})" for g in self.guilds) or "ninguno"
            log.error("El bot NO está en el servidor %s. Servidores donde sí está: %s", GUILD_ID, nombres)
            log.error("Enlace de invitación: %s", self.enlace_invitacion())


client = BotJuntar()


def permisos_faltantes_del_bot(destino: discord.VoiceChannel) -> list[str]:
    """Devuelve los permisos que le faltan al bot en el canal destino."""
    permisos = destino.permissions_for(destino.guild.me)
    faltan = []
    if not permisos.move_members:
        faltan.append("Mover miembros")
    if not permisos.connect:
        faltan.append("Conectar")
    return faltan


async def juntar_en(destino: discord.VoiceChannel) -> tuple[int, int]:
    """Mueve a todas las personas de los demás canales de voz al destino.

    Devuelve (movidas, fallidas).
    """
    guild = destino.guild

    # Se toma una foto de quién está conectado antes de mover a nadie,
    # para no recorrer listas que cambian mientras se mueve a la gente.
    por_mover: list[discord.Member] = []
    for canal in guild.voice_channels:
        if canal.id == destino.id:
            continue
        por_mover.extend(canal.members)

    movidas = 0
    fallidas = 0
    for miembro in por_mover:
        try:
            await miembro.move_to(destino, reason="Comando /juntar")
            movidas += 1
        except (discord.HTTPException, discord.ClientException) as error:
            # Se desconectó, falta de permisos en el canal de origen, etc.
            fallidas += 1
            log.warning("No se pudo mover a %s: %s", miembro, error)

    return movidas, fallidas


@client.tree.command(name="juntar", description="Mueve a todas las personas en voz a un canal de voz", guild=GUILD)
@app_commands.describe(destino="Canal de voz al que se moverá a todos")
@app_commands.guild_only()
@app_commands.default_permissions(move_members=True)
async def juntar(interaction: discord.Interaction, destino: discord.VoiceChannel) -> None:
    # Discord oculta el comando a quien no tenga "Mover miembros", pero un administrador
    # puede cambiar eso en la configuración del servidor, así que se verifica de nuevo.
    if not interaction.permissions.move_members:
        await interaction.response.send_message(
            "Necesitas el permiso **Mover miembros** para usar este comando.", ephemeral=True
        )
        return

    faltan = permisos_faltantes_del_bot(destino)
    if faltan:
        await interaction.response.send_message(
            f"No puedo mover gente a {destino.mention}: me falta el permiso "
            f"**{'** y **'.join(faltan)}** en ese canal.",
            ephemeral=True,
        )
        return

    # Mover a muchas personas puede tardar más de 3 segundos.
    await interaction.response.defer(ephemeral=True, thinking=True)

    movidas, fallidas = await juntar_en(destino)

    if movidas == 0 and fallidas == 0:
        mensaje = f"No había nadie en otros canales de voz. Todos ya están en {destino.mention} o nadie está conectado."
    else:
        mensaje = f"Listo. Moví a **{movidas}** persona(s) a {destino.mention}."
        if fallidas:
            mensaje += f" No pude mover a **{fallidas}** (se desconectaron o me faltan permisos en su canal)."

    await interaction.followup.send(mensaje, ephemeral=True)


@client.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
    log.exception("Error en un comando", exc_info=error)
    mensaje = "Ocurrió un error inesperado al ejecutar el comando."
    if interaction.response.is_done():
        await interaction.followup.send(mensaje, ephemeral=True)
    else:
        await interaction.response.send_message(mensaje, ephemeral=True)


if __name__ == "__main__":
    try:
        client.run(TOKEN, log_handler=None)
    except discord.LoginFailure:
        log.error("El token en DISCORD_TOKEN no es válido. Revísalo en el Developer Portal.")
        sys.exit(1)
    except discord.PrivilegedIntentsRequired:
        log.error("El bot pidió un intent privilegiado que no está activado en el Developer Portal.")
        sys.exit(1)
