"""
Alarma de ataque a bases del clan.

Cuando alguien ve que atacan una base, toca el botón del panel (o usa /alarma) y el bot:
1. Publica en el canal de alarmas un mensaje que menciona a todo el clan (@everyone o un rol),
   con texto a voz (TTS), un banner animado con la ubicación en letras grandes y un embed rojo
   que parpadea durante unos segundos.
2. Agrega los botones "Voy en camino" (lista quién acude) y "Ataque terminado" (cierra la alarma).

Las bases son las parcelas aprobadas en parcelas.py; también se puede escribir otra ubicación.

Variables de entorno (todas opcionales):
- CANAL_ALARMA_ID  canal donde se publican las alarmas. Si no está, se publica en el canal
                   donde se activó la alarma.
- ROL_ALARMA_ID    rol a mencionar. Si no está, se menciona a @everyone.
- ALARMA_TTS       "0" para desactivar el texto a voz. Por defecto está activado.
"""

import asyncio
import io
import logging
import math
import os
import sys
import time
import unicodedata

import discord
from discord import app_commands
from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger("alarma")

ESPERA_REPETIR = 120          # segundos antes de poder repetir la alarma de la misma base
PARPADEOS = 8                 # veces que el embed cambia de color al llegar la alarma
INTERVALO_PARPADEO = 1.3      # segundos entre cada cambio (Discord limita las ediciones)
ROJO, AMARILLO, VERDE = 0xFF1E1E, 0xFFC400, 0x2ECC71
NOMBRE_CAMPO_DEFENSORES = "🛡️ En camino"


def _leer_id_opcional(nombre: str) -> int | None:
    valor = os.environ.get(nombre, "").strip()
    if not valor:
        return None
    try:
        return int(valor)
    except ValueError:
        print(f"ERROR: {nombre} debe ser un número (ID de Discord)", file=sys.stderr)
        sys.exit(1)


# ---------------------------------------------------------------------------
# Banner animado (GIF) con la ubicación de la base
# ---------------------------------------------------------------------------
RUTAS_FUENTE = ("DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "arialbd.ttf")


def _fuente(tamano: int) -> tuple[ImageFont.ImageFont, bool]:
    """Devuelve (fuente, admite_acentos). Si el hosting no tiene ninguna fuente con acentos,
    se usa la de Pillow, que no los trae; para tener acentos subí DejaVuSans-Bold.ttf junto a main.py."""
    for ruta in RUTAS_FUENTE:
        try:
            return ImageFont.truetype(ruta, tamano), True
        except OSError:
            continue
    return ImageFont.load_default(size=tamano), False


def _sin_acentos(texto: str) -> str:
    texto = texto.replace("·", "-").replace("¡", "").replace("¿", "").replace("º", "o").replace("«", '"').replace("»", '"')
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()


def _texto_centrado(draw: ImageDraw.ImageDraw, y: int, texto: str, tamano_max: int, ancho_max: int, relleno) -> None:
    tamano = tamano_max
    while True:
        fuente, con_acentos = _fuente(tamano)
        if not con_acentos:
            texto = _sin_acentos(texto)
        x0, y0, x1, y1 = draw.textbbox((0, 0), texto, font=fuente)
        if x1 - x0 <= ancho_max or tamano <= 14:
            break
        tamano -= 2
    ancho = x1 - x0
    draw.text(((draw.im.size[0] - ancho) // 2 - x0, y), texto, font=fuente, fill=relleno,
              stroke_width=max(2, tamano // 14), stroke_fill=(0, 0, 0))


def generar_banner(ubicacion: str, nombre_base: str | None) -> io.BytesIO:
    """GIF de sirena: fondo que alterna rojo/negro, franjas de peligro y la ubicación en grande."""
    ancho, alto = 800, 320
    cuadros = []
    for i in range(8):
        encendido = i % 2 == 0
        fondo = (200, 0, 0) if encendido else (25, 0, 0)
        img = Image.new("RGB", (ancho, alto), fondo)
        d = ImageDraw.Draw(img)

        # Franjas de peligro amarillas y negras arriba y abajo, desplazándose en cada cuadro.
        paso = 40
        for y0 in (0, alto - 26):
            d.rectangle((0, y0, ancho, y0 + 26), fill=(255, 196, 0))
            for x in range(-paso * 2 + (i * 10) % paso, ancho + paso, paso):
                d.polygon([(x, y0 + 26), (x + paso // 2, y0), (x + paso, y0), (x + paso // 2, y0 + 26)], fill=(0, 0, 0))

        # Sirenas a los lados que se encienden y apagan alternadas.
        for cx, prendida in ((70, encendido), (ancho - 70, not encendido)):
            color = (255, 230, 0) if prendida else (90, 60, 0)
            if prendida:
                for r, a in ((70, 60), (55, 110)):
                    halo = Image.new("RGBA", (ancho, alto), (0, 0, 0, 0))
                    ImageDraw.Draw(halo).ellipse((cx - r, 160 - r, cx + r, 160 + r), fill=(255, 220, 0, a))
                    img.paste(halo, (0, 0), halo)
                d = ImageDraw.Draw(img)
            d.ellipse((cx - 38, 122, cx + 38, 198), fill=color, outline=(0, 0, 0), width=4)
            d.rectangle((cx - 44, 192, cx + 44, 210), fill=(40, 40, 40))
            # Rayos de luz
            if prendida:
                for k in range(8):
                    ang = math.radians(k * 45 + i * 12)
                    d.line((cx + 46 * math.cos(ang), 160 + 46 * math.sin(ang),
                            cx + 62 * math.cos(ang), 160 + 62 * math.sin(ang)), fill=(255, 255, 255), width=4)

        color_titulo = (255, 255, 255) if encendido else (255, 196, 0)
        _texto_centrado(d, 40, "¡BASE ATACADA!", 64, ancho - 260, color_titulo)
        _texto_centrado(d, 130, ubicacion.upper(), 44, ancho - 260, (255, 255, 0))
        if nombre_base:
            _texto_centrado(d, 195, f"«{nombre_base}»", 34, ancho - 260, (255, 255, 255))
        _texto_centrado(d, 252, "¡TODOS A DEFENDER!", 30, ancho - 260, (255, 255, 255) if encendido else (255, 80, 80))
        cuadros.append(img.convert("P", palette=Image.ADAPTIVE, colors=64))

    salida = io.BytesIO()
    cuadros[0].save(salida, format="GIF", save_all=True, append_images=cuadros[1:], duration=250, loop=0)
    salida.seek(0)
    return salida


# ---------------------------------------------------------------------------
# Lógica de la alarma
# ---------------------------------------------------------------------------
class GestorAlarmas:
    def __init__(self, client: discord.Client):
        self.client = client
        self.canal_alarma_id = _leer_id_opcional("CANAL_ALARMA_ID")
        self.rol_alarma_id = _leer_id_opcional("ROL_ALARMA_ID")
        self.tts = os.environ.get("ALARMA_TTS", "1").strip() != "0"
        self.ultimas: dict[str, tuple[float, str]] = {}   # ubicación -> (hora, enlace del mensaje)
        self.locks: dict[int, asyncio.Lock] = {}

    def bases(self) -> list[dict]:
        """Parcelas aprobadas del clan, ordenadas por tier, distrito y número."""
        gestor = getattr(self.client, "parcelas", None)
        if gestor is None:
            return []
        from parcelas import DISTRITOS
        orden = {d: i for i, d in enumerate(DISTRITOS)}
        aprobadas = [s for s in gestor.almacen.solicitudes.values() if s["estado"] == "aprobada"]
        aprobadas.sort(key=lambda s: (int(s["tier"]), orden.get(s["distrito"], 99), int(s["numero"])))
        return aprobadas

    def base_por_id(self, sol_id: str) -> dict | None:
        return next((b for b in self.bases() if str(b["id"]) == str(sol_id)), None)

    def lock_de(self, mensaje_id: int) -> asyncio.Lock:
        return self.locks.setdefault(mensaje_id, asyncio.Lock())

    async def canal_destino(self, interaction: discord.Interaction):
        if self.canal_alarma_id:
            canal = self.client.get_channel(self.canal_alarma_id)
            return canal or await self.client.fetch_channel(self.canal_alarma_id)
        return interaction.channel

    async def disparar(self, interaction: discord.Interaction, base: dict | None,
                       ubicacion_libre: str | None = None, detalle: str | None = None) -> None:
        """Publica la alarma. base es una parcela aprobada; si es None se usa ubicacion_libre."""
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True, thinking=True)

        if base:
            ubicacion = f"Tier {base['tier']} · {base['distrito']} · N.º {base['numero']}"
            nombre_base, dueno_id = base["nombre"], base["usuario_id"]
        else:
            ubicacion = discord.utils.escape_markdown(ubicacion_libre or "Ubicación sin indicar")[:80]
            nombre_base, dueno_id = None, None

        clave = ubicacion.lower()
        anterior = self.ultimas.get(clave)
        if anterior and time.time() - anterior[0] < ESPERA_REPETIR:
            await interaction.followup.send(
                f"🚨 Ya se dio la alarma de **{ubicacion}** hace {int(time.time() - anterior[0])} s: {anterior[1]}",
                ephemeral=True)
            return

        try:
            canal = await self.canal_destino(interaction)
        except discord.HTTPException:
            log.exception("No se pudo obtener el canal de alarmas %s", self.canal_alarma_id)
            await interaction.followup.send("❌ No encuentro el canal de alarmas. Avisale a un admin.", ephemeral=True)
            return

        permisos = canal.permissions_for(canal.guild.me)
        faltan = [n for n, ok in (("Enviar mensajes", permisos.send_messages), ("Insertar enlaces", permisos.embed_links),
                                  ("Adjuntar archivos", permisos.attach_files)) if not ok]
        if faltan:
            await interaction.followup.send(
                f"❌ No puedo publicar la alarma en {canal.mention}: me falta **{'**, **'.join(faltan)}**.", ephemeral=True)
            return

        mencion = f"<@&{self.rol_alarma_id}>" if self.rol_alarma_id else "@everyone"
        aviso_sin_ping = None
        if not self.rol_alarma_id and not permisos.mention_everyone:
            aviso_sin_ping = "⚠️ La alarma salió, pero no tengo el permiso **Mencionar @everyone**, así que no le llegó notificación a nadie."

        e = discord.Embed(
            title="🚨🚨  ¡ALERTA! ¡ATACAN UNA BASE DEL CLAN!  🚨🚨",
            description=(f"# 📍 {ubicacion}\n"
                         + (f"### 🏠 Base: **{nombre_base}**\n" if nombre_base else "")
                         + "**¡Todos los que puedan, vayan YA a defenderla!**"),
            color=ROJO)
        if dueno_id:
            e.add_field(name="👑 Dueño", value=f"<@{dueno_id}>")
        e.add_field(name="📢 Avisó", value=interaction.user.mention)
        e.add_field(name="⏰ Hora", value=discord.utils.format_dt(discord.utils.utcnow(), "R"))
        if detalle:
            e.add_field(name="📝 Detalle", value=discord.utils.escape_markdown(detalle)[:300], inline=False)
        e.add_field(name=NOMBRE_CAMPO_DEFENSORES, value="Nadie todavía. ¡Sé el primero!", inline=False)
        e.set_image(url="attachment://alarma.gif")
        e.set_footer(text="Tocá \"Voy en camino\" para que el clan sepa quién acude")
        e.timestamp = discord.utils.utcnow()

        archivo = discord.File(await asyncio.to_thread(generar_banner, ubicacion, nombre_base), filename="alarma.gif")
        vista = discord.ui.View(timeout=None)
        vista.add_item(BotonVoy())
        vista.add_item(BotonFin(interaction.user.id, dueno_id or 0))

        texto = (f"{mencion}\n🚨🚨🚨 **¡ALARMA! ¡ESTÁN ATACANDO LA BASE EN {ubicacion.upper()}!** 🚨🚨🚨")
        try:
            msg = await canal.send(
                content=texto, embed=e, file=archivo, view=vista,
                tts=self.tts and permisos.send_tts_messages,
                allowed_mentions=discord.AllowedMentions(everyone=True, roles=True, users=False))
        except discord.HTTPException:
            log.exception("No se pudo publicar la alarma")
            await interaction.followup.send("❌ No pude publicar la alarma. Avisale a un admin.", ephemeral=True)
            return

        self.ultimas[clave] = (time.time(), msg.jump_url)
        log.info("Alarma de %s por %s", ubicacion, interaction.user)
        respuesta = f"🚨 Alarma enviada: {msg.jump_url}"
        if aviso_sin_ping:
            respuesta += "\n" + aviso_sin_ping
        await interaction.followup.send(respuesta, ephemeral=True)

        # Parpadeo: el embed alterna rojo y amarillo durante unos segundos.
        asyncio.create_task(self.parpadear(msg))

    async def parpadear(self, msg: discord.Message) -> None:
        for i in range(PARPADEOS):
            await asyncio.sleep(INTERVALO_PARPADEO)
            async with self.lock_de(msg.id):
                try:
                    # Se relee el mensaje cada vez para no pisar la lista de defensores.
                    actual = await msg.channel.fetch_message(msg.id)
                    if not actual.embeds or actual.embeds[0].color.value not in (ROJO, AMARILLO):
                        return  # ya la cerraron
                    e = actual.embeds[0]
                    e.color = AMARILLO if i % 2 == 0 else ROJO
                    e.title = ("⚠️⚠️  ¡ALERTA! ¡ATACAN UNA BASE DEL CLAN!  ⚠️⚠️" if i % 2 == 0
                               else "🚨🚨  ¡ALERTA! ¡ATACAN UNA BASE DEL CLAN!  🚨🚨")
                    await actual.edit(embed=e)
                except discord.HTTPException:
                    return


# ---------------------------------------------------------------------------
# Botones del mensaje de alarma (persistentes)
# ---------------------------------------------------------------------------
def _ids_en(texto: str) -> list[int]:
    return [int(p.strip("<@!>")) for p in texto.split() if p.startswith("<@") and p.strip("<@!>").isdigit()]


class BotonVoy(discord.ui.DynamicItem[discord.ui.Button], template=r"alarma:voy"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Voy en camino", emoji="🛡️",
                                           style=discord.ButtonStyle.danger, custom_id="alarma:voy"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        gestor: GestorAlarmas = interaction.client.alarmas
        async with gestor.lock_de(interaction.message.id):
            msg = await interaction.channel.fetch_message(interaction.message.id)
            e = msg.embeds[0]
            indice = next((i for i, f in enumerate(e.fields) if f.name == NOMBRE_CAMPO_DEFENSORES), None)
            if indice is None:
                await interaction.response.send_message("Esta alarma ya no está activa.", ephemeral=True)
                return
            ids = _ids_en(e.fields[indice].value)
            if interaction.user.id in ids:
                ids.remove(interaction.user.id)
                aviso = "Te quité de la lista de defensores."
            else:
                ids.append(interaction.user.id)
                aviso = "🛡️ ¡Anotado! El clan sabe que vas en camino."
            valor = " ".join(f"<@{i}>" for i in ids) if ids else "Nadie todavía. ¡Sé el primero!"
            e.set_field_at(indice, name=NOMBRE_CAMPO_DEFENSORES, value=valor[:1024], inline=False)
            await interaction.response.edit_message(embed=e)
        await interaction.followup.send(aviso, ephemeral=True)


class BotonFin(discord.ui.DynamicItem[discord.ui.Button],
               template=r"alarma:fin:(?P<aviso>\d+):(?P<dueno>\d+)"):
    def __init__(self, aviso_id: int, dueno_id: int):
        self.aviso_id, self.dueno_id = aviso_id, dueno_id
        super().__init__(discord.ui.Button(label="Ataque terminado", emoji="✅", style=discord.ButtonStyle.secondary,
                                           custom_id=f"alarma:fin:{aviso_id}:{dueno_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["aviso"]), int(match["dueno"]))

    async def callback(self, interaction: discord.Interaction):
        usuario = interaction.user
        if usuario.id not in (self.aviso_id, self.dueno_id) and not usuario.guild_permissions.manage_guild:
            await interaction.response.send_message(
                "Solo quien dio la alarma, el dueño de la base o un admin pueden cerrarla.", ephemeral=True)
            return
        gestor: GestorAlarmas = interaction.client.alarmas
        async with gestor.lock_de(interaction.message.id):
            msg = await interaction.channel.fetch_message(interaction.message.id)
            e = msg.embeds[0]
            e.color = VERDE
            e.title = "✅  Ataque terminado"
            e.add_field(name="🔒 Cerrada por", value=usuario.mention, inline=False)
            e.set_footer(text="Alarma cerrada")
            e.timestamp = discord.utils.utcnow()
            await interaction.response.edit_message(content="~~🚨 Alarma de ataque~~ ✅ **Terminada**", embed=e, view=None)
        log.info("Alarma %s cerrada por %s", interaction.message.id, usuario)


# ---------------------------------------------------------------------------
# Panel con el botón grande "¡ATACAN UNA BASE!"
# ---------------------------------------------------------------------------
class ModalOtraUbicacion(discord.ui.Modal, title="¿Dónde están atacando?"):
    ubicacion = discord.ui.TextInput(label="Ubicación de la base", max_length=80,
                                     placeholder="Ej.: Tier 1 · REDSTONE · N.º 12")
    detalle = discord.ui.TextInput(label="Detalle (opcional)", required=False, max_length=300,
                                   style=discord.TextStyle.paragraph, placeholder="Ej.: son 3, tienen tanque")

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.alarmas.disparar(
            interaction, None, ubicacion_libre=self.ubicacion.value.strip(), detalle=self.detalle.value.strip() or None)


class ElegirBase(discord.ui.View):
    """Selector efímero de la base atacada. Si hay más de 25 bases, primero se elige el tier."""

    def __init__(self, gestor: GestorAlarmas, tier: str | None = None):
        super().__init__(timeout=300)
        self.gestor = gestor
        bases = gestor.bases()
        tiers = sorted({b["tier"] for b in bases}, key=int)

        if len(bases) > 25 and tier is None:
            sel = discord.ui.Select(placeholder="Primero elegí el tier de la base", options=[
                discord.SelectOption(label=f"Tier {t}", value=t, emoji="🗺️") for t in tiers])
            sel.callback = self._elegir_tier
            self.add_item(sel)
        elif bases:
            lista = [b for b in bases if tier is None or b["tier"] == tier][:25]
            sel = discord.ui.Select(placeholder="¿Qué base están atacando?", options=[
                discord.SelectOption(label=f"{b['nombre']}"[:100], emoji="🏠", value=str(b["id"]),
                                     description=f"Tier {b['tier']} · {b['distrito']} · N.º {b['numero']}")
                for b in lista])
            sel.callback = self._elegir_base
            self.add_item(sel)

        otra = discord.ui.Button(label="Otra ubicación", emoji="📍", style=discord.ButtonStyle.secondary)
        otra.callback = self._otra
        self.add_item(otra)

    async def _elegir_tier(self, interaction: discord.Interaction):
        await interaction.response.edit_message(view=ElegirBase(self.gestor, interaction.data["values"][0]))

    async def _elegir_base(self, interaction: discord.Interaction):
        base = self.gestor.base_por_id(interaction.data["values"][0])
        await interaction.response.edit_message(content="🚨 Enviando alarma…", view=None)
        if base is None:
            await interaction.followup.send("Esa base ya no está en la lista. Usá «Otra ubicación».", ephemeral=True)
            return
        await self.gestor.disparar(interaction, base)

    async def _otra(self, interaction: discord.Interaction):
        await interaction.response.send_modal(ModalOtraUbicacion())


class BotonAtaque(discord.ui.DynamicItem[discord.ui.Button], template=r"alarma:panel"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="¡ATACAN UNA BASE!", emoji="🚨",
                                           style=discord.ButtonStyle.danger, custom_id="alarma:panel"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        gestor: GestorAlarmas = interaction.client.alarmas
        texto = ("Elegí la base que están atacando:" if gestor.bases()
                 else "No hay bases inscritas todavía. Tocá «Otra ubicación» y escribí dónde es:")
        await interaction.response.send_message(texto, view=ElegirBase(gestor), ephemeral=True)


# ---------------------------------------------------------------------------
# Comandos: /alarma (cualquier miembro) y /panel-alarma (admins)
# ---------------------------------------------------------------------------
@app_commands.command(name="alarma", description="🚨 Avisa a todo el clan que están atacando una base")
@app_commands.describe(base="Base atacada: elegí una de la lista o escribí la ubicación",
                       detalle="Información extra (cuántos son, desde dónde atacan, etc.)")
@app_commands.guild_only()
async def cmd_alarma(interaction: discord.Interaction, base: str, detalle: str | None = None):
    gestor: GestorAlarmas = interaction.client.alarmas
    encontrada = gestor.base_por_id(base) if base.isdigit() else None
    await gestor.disparar(interaction, encontrada, ubicacion_libre=None if encontrada else base, detalle=detalle)


@cmd_alarma.autocomplete("base")
async def autocompletar_base(interaction: discord.Interaction, actual: str) -> list[app_commands.Choice[str]]:
    texto = actual.lower()
    opciones = []
    for b in interaction.client.alarmas.bases():
        etiqueta = f"{b['nombre']} — Tier {b['tier']} · {b['distrito']} · N.º {b['numero']}"
        if texto in etiqueta.lower():
            opciones.append(app_commands.Choice(name=etiqueta[:100], value=str(b["id"])))
    return opciones[:25]


@app_commands.command(name="panel-alarma", description="Publica en este canal el botón de alarma de ataque")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def cmd_panel_alarma(interaction: discord.Interaction):
    e = discord.Embed(
        title="🚨 ALARMA DE ATAQUE 🚨",
        description=("¿Están atacando una base del clan?\n\n"
                     "**Tocá el botón rojo**, elegí la base y el bot avisa a todo el clan "
                     "con la ubicación para que vayan a defenderla."),
        color=ROJO)
    vista = discord.ui.View(timeout=None)
    vista.add_item(BotonAtaque())
    await interaction.channel.send(embed=e, view=vista)
    await interaction.response.send_message("Panel de alarma publicado.", ephemeral=True)


# ---------------------------------------------------------------------------
# Registro: llamar desde setup_hook en main.py, después de registrar_parcelas y ANTES de tree.sync(...)
# ---------------------------------------------------------------------------
def registrar_alarma(client: discord.Client, tree: app_commands.CommandTree, guild_id: int) -> None:
    client.alarmas = GestorAlarmas(client)
    client.add_dynamic_items(BotonAtaque, BotonVoy, BotonFin)
    guild = discord.Object(id=guild_id)
    tree.add_command(cmd_alarma, guild=guild)
    tree.add_command(cmd_panel_alarma, guild=guild)
    log.info("Módulo de alarma registrado")
