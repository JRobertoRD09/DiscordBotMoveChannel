"""
Módulo de inscripción de parcelas del clan.

Flujo:
1. Un admin publica con /parcelas panel un mensaje con el botón "Inscribir parcela".
2. El miembro elige Tier, Distrito y Número en listas desplegables y escribe el nombre.
3. La solicitud llega al canal de revisión con botones Aprobar / Rechazar.
4. Al aprobarla, la parcela aparece en la lista pública del canal de lista.

Variables de entorno:
- CANAL_REVISION_ID  canal (privado) donde llegan las solicitudes para los admins
- CANAL_LISTA_ID     canal donde se muestra la lista de parcelas aprobadas
- ROL_REVISOR_ID     (opcional) rol que puede aprobar/rechazar, además de quien
                     tenga el permiso "Gestionar servidor"
"""

import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path

import discord
from discord import app_commands

log = logging.getLogger("parcelas")

# ---------------------------------------------------------------------------
# Configuración del juego: editá estas listas según Rob Run.
# Cada tier puede tener como máximo 25 distritos (límite de Discord).
# ---------------------------------------------------------------------------
DISTRITOS_POR_TIER = {
    "1": ["Cascadas", "LONEDORD", "REDSTONE", "DUSTBOWL", "FAIRFIELD", "RUSTVALE"],
    "2": ["EL PESO", "FALLROCK", "RIVERTOWN"],
    "3": ["TIERRAS ALTAS"],
}
TIERS = list(DISTRITOS_POR_TIER)
DISTRITOS = [d for lista in DISTRITOS_POR_TIER.values() for d in lista]
NUMERO_MAX = 51

# Discord permite 25 opciones por lista, así que el número se elige en dos pasos:
# primero el rango y después el número dentro de ese rango.
# Los rangos se reparten parejos (con 51 quedan 1-17, 18-34 y 35-51).
_TAMANO_RANGO = -(-NUMERO_MAX // -(-NUMERO_MAX // 25))
RANGOS_NUMERO = [(i, min(i + _TAMANO_RANGO - 1, NUMERO_MAX)) for i in range(1, NUMERO_MAX + 1, _TAMANO_RANGO)]

ARCHIVO_DATOS = Path("parcelas.json")
LARGO_MAX_NOMBRE = 40

assert len(TIERS) <= 25 and all(len(d) <= 25 for d in DISTRITOS_POR_TIER.values()) \
    and len(RANGOS_NUMERO) <= 25 and all(b - a < 25 for a, b in RANGOS_NUMERO), "Cada lista desplegable admite como máximo 25 opciones"


# ---------------------------------------------------------------------------
# Almacenamiento en un archivo JSON (persiste entre reinicios del bot)
# ---------------------------------------------------------------------------
class Almacen:
    def __init__(self, ruta: Path):
        self.ruta = ruta
        self.lock = asyncio.Lock()
        if ruta.exists():
            self.datos = json.loads(ruta.read_text(encoding="utf-8"))
        else:
            self.datos = {"siguiente_id": 1, "mensaje_lista_id": None, "solicitudes": {}}

    def guardar(self) -> None:
        # Escribe a un archivo temporal y lo reemplaza, para no corromper el JSON
        tmp = self.ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.datos, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.ruta)

    @property
    def solicitudes(self) -> dict:
        return self.datos["solicitudes"]

    def buscar_ocupada(self, tier: str, distrito: str, numero: str):
        """Devuelve la solicitud pendiente o aprobada que ya usa esa parcela, si existe."""
        for s in self.solicitudes.values():
            if (s["tier"], s["distrito"], s["numero"]) == (tier, distrito, numero) \
                    and s["estado"] in ("pendiente", "aprobada"):
                return s
        return None


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def _leer_id(nombre: str, obligatorio: bool = True):
    valor = os.environ.get(nombre)
    if not valor:
        if obligatorio:
            print(f"ERROR: falta la variable de entorno {nombre}", file=sys.stderr)
            sys.exit(1)
        return None
    try:
        return int(valor)
    except ValueError:
        print(f"ERROR: {nombre} debe ser un número (ID de Discord)", file=sys.stderr)
        sys.exit(1)


def _etiqueta(s: dict) -> str:
    return f"Tier {s['tier']} · {s['distrito']} · N.º {s['numero']}"


def _embed_solicitud(s: dict) -> discord.Embed:
    colores = {
        "pendiente": discord.Color.gold(),
        "aprobada": discord.Color.green(),
        "rechazada": discord.Color.red(),
        "eliminada": discord.Color.dark_grey(),
    }
    e = discord.Embed(title=f"Solicitud #{s['id']} — {s['nombre']}", color=colores[s["estado"]])
    e.add_field(name="Tier", value=s["tier"])
    e.add_field(name="Distrito", value=s["distrito"])
    e.add_field(name="Número", value=s["numero"])
    e.add_field(name="Dueño", value=f"<@{s['usuario_id']}>", inline=False)
    e.add_field(name="Estado", value=s["estado"].capitalize(), inline=False)
    if s.get("revisor_id"):
        e.add_field(name="Revisada por", value=f"<@{s['revisor_id']}>", inline=False)
    if s.get("motivo"):
        e.add_field(name="Motivo", value=s["motivo"], inline=False)
    e.timestamp = discord.utils.utcnow()
    return e


async def _avisar_por_dm(client: discord.Client, usuario_id: int, texto: str) -> None:
    # Si el usuario tiene los DMs cerrados, simplemente no se le avisa
    try:
        usuario = client.get_user(usuario_id) or await client.fetch_user(usuario_id)
        await usuario.send(texto)
    except discord.HTTPException:
        log.info("No se pudo enviar DM al usuario %s", usuario_id)


async def _obtener_canal(client: discord.Client, canal_id: int):
    canal = client.get_channel(canal_id)
    if canal is None:
        canal = await client.fetch_channel(canal_id)
    return canal


# ---------------------------------------------------------------------------
# Lógica principal
# ---------------------------------------------------------------------------
class GestorParcelas:
    def __init__(self, client: discord.Client):
        self.client = client
        self.almacen = Almacen(ARCHIVO_DATOS)
        self.canal_revision_id = _leer_id("CANAL_REVISION_ID")
        self.canal_lista_id = _leer_id("CANAL_LISTA_ID")
        self.rol_revisor_id = _leer_id("ROL_REVISOR_ID", obligatorio=False)

    def puede_revisar(self, miembro: discord.Member) -> bool:
        if miembro.guild_permissions.manage_guild:
            return True
        return bool(self.rol_revisor_id) and any(r.id == self.rol_revisor_id for r in miembro.roles)

    # ----- Crear solicitud -----
    async def crear_solicitud(self, interaction: discord.Interaction,
                              tier: str, distrito: str, numero: str, nombre: str) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)

        async with self.almacen.lock:
            ocupada = self.almacen.buscar_ocupada(tier, distrito, numero)
            if ocupada:
                estado = "ya está inscrita" if ocupada["estado"] == "aprobada" else "ya tiene una solicitud pendiente"
                await interaction.followup.send(
                    f"⚠️ La parcela **Tier {tier} · {distrito} · N.º {numero}** {estado}.", ephemeral=True)
                return

            sol_id = self.almacen.datos["siguiente_id"]
            self.almacen.datos["siguiente_id"] += 1
            s = {
                "id": sol_id, "usuario_id": interaction.user.id,
                "tier": tier, "distrito": distrito, "numero": numero, "nombre": nombre,
                "estado": "pendiente", "creada": int(time.time()),
                "revisor_id": None, "motivo": None, "mensaje_revision_id": None,
            }
            self.almacen.solicitudes[str(sol_id)] = s
            self.almacen.guardar()

        # Enviar al canal de revisión
        try:
            canal = await _obtener_canal(self.client, self.canal_revision_id)
            vista = discord.ui.View(timeout=None)
            vista.add_item(BotonAprobar(sol_id))
            vista.add_item(BotonRechazar(sol_id))
            mencion = f"<@&{self.rol_revisor_id}> " if self.rol_revisor_id else ""
            msg = await canal.send(
                content=f"{mencion}Nueva solicitud de parcela",
                embed=_embed_solicitud(s), view=vista,
                allowed_mentions=discord.AllowedMentions(roles=True, users=False),
            )
        except discord.HTTPException:
            log.exception("No se pudo enviar la solicitud #%s al canal de revisión", sol_id)
            async with self.almacen.lock:
                del self.almacen.solicitudes[str(sol_id)]
                self.almacen.guardar()
            await interaction.followup.send(
                "❌ No pude enviar la solicitud a los admins. Avisale a un admin, por favor.", ephemeral=True)
            return

        async with self.almacen.lock:
            s["mensaje_revision_id"] = msg.id
            self.almacen.guardar()

        log.info("Solicitud #%s creada por %s: %s", sol_id, interaction.user, _etiqueta(s))
        await interaction.followup.send(
            f"✅ Solicitud **#{sol_id}** enviada: **{nombre}** ({_etiqueta(s)}).\n"
            "Un admin la va a revisar y te aviso por DM cuando tenga respuesta.", ephemeral=True)

    # ----- Revisar (aprobar / rechazar) -----
    async def revisar(self, interaction: discord.Interaction, sol_id: int,
                      aprobar: bool, motivo: str | None = None) -> None:
        if not self.puede_revisar(interaction.user):
            await interaction.response.send_message("⛔ No tenés permiso para revisar solicitudes.", ephemeral=True)
            return

        async with self.almacen.lock:
            s = self.almacen.solicitudes.get(str(sol_id))
            if s is None:
                await interaction.response.send_message("Esa solicitud ya no existe.", ephemeral=True)
                return
            if s["estado"] != "pendiente":
                await interaction.response.send_message(f"Esa solicitud ya fue {s['estado']}.", ephemeral=True)
                return
            s["estado"] = "aprobada" if aprobar else "rechazada"
            s["revisor_id"] = interaction.user.id
            s["motivo"] = motivo or None
            self.almacen.guardar()

        # Actualiza el mensaje de revisión y quita los botones
        await interaction.response.edit_message(content=None, embed=_embed_solicitud(s), view=None)
        log.info("Solicitud #%s %s por %s", sol_id, s["estado"], interaction.user)

        if aprobar:
            await self.actualizar_lista()
            await _avisar_por_dm(self.client, s["usuario_id"],
                                 f"✅ Tu parcela **{s['nombre']}** ({_etiqueta(s)}) fue aprobada y ya aparece en la lista del clan.")
        else:
            extra = f"\nMotivo: {motivo}" if motivo else ""
            await _avisar_por_dm(self.client, s["usuario_id"],
                                 f"❌ Tu solicitud de la parcela **{s['nombre']}** ({_etiqueta(s)}) fue rechazada.{extra}")

    # ----- Lista pública -----
    def _embeds_lista(self) -> list[discord.Embed]:
        aprobadas = [s for s in self.almacen.solicitudes.values() if s["estado"] == "aprobada"]
        orden_d = {d: i for i, d in enumerate(DISTRITOS)}
        aprobadas.sort(key=lambda s: (int(s["tier"]), orden_d.get(s["distrito"], 99), int(s["numero"])))

        if not aprobadas:
            return [discord.Embed(title="🏡 Parcelas del clan",
                                  description="Todavía no hay parcelas inscritas.",
                                  color=discord.Color.blurple())]

        # Arma el texto agrupado por tier
        lineas, tier_actual = [], None
        for s in aprobadas:
            if s["tier"] != tier_actual:
                tier_actual = s["tier"]
                lineas.append(f"\n**━━ Tier {tier_actual} ━━**")
            lineas.append(f"`{s['distrito']} · N.º {s['numero']}` — **{s['nombre']}** · <@{s['usuario_id']}>")

        # Parte el texto en varios embeds si es muy largo (máx. 10 embeds por mensaje)
        embeds, bloque = [], ""
        for linea in lineas:
            if len(bloque) + len(linea) + 1 > 3900:
                embeds.append(bloque)
                bloque = ""
            bloque += linea + "\n"
        embeds.append(bloque)

        resultado = []
        for i, texto in enumerate(embeds[:10]):
            e = discord.Embed(description=texto.strip(), color=discord.Color.blurple())
            if i == 0:
                e.title = f"🏡 Parcelas del clan ({len(aprobadas)})"
            resultado.append(e)
        resultado[-1].set_footer(text="Actualizada")
        resultado[-1].timestamp = discord.utils.utcnow()
        return resultado

    async def actualizar_lista(self) -> None:
        """Edita el mensaje de la lista; si no existe, publica uno nuevo."""
        canal = await _obtener_canal(self.client, self.canal_lista_id)
        embeds = self._embeds_lista()
        msg_id = self.almacen.datos.get("mensaje_lista_id")
        if msg_id:
            try:
                msg = await canal.fetch_message(msg_id)
                await msg.edit(embeds=embeds)
                return
            except discord.NotFound:
                pass
        msg = await canal.send(embeds=embeds, allowed_mentions=discord.AllowedMentions.none())
        async with self.almacen.lock:
            self.almacen.datos["mensaje_lista_id"] = msg.id
            self.almacen.guardar()


# ---------------------------------------------------------------------------
# Formulario (listas desplegables + nombre)
# ---------------------------------------------------------------------------
class ModalNombre(discord.ui.Modal, title="Nombre de la parcela"):
    nombre = discord.ui.TextInput(label="¿Cómo se llama la parcela?",
                                  placeholder="Ej.: La Hacienda", min_length=2, max_length=LARGO_MAX_NOMBRE)

    def __init__(self, tier: str, distrito: str, numero: str):
        super().__init__()
        self.tier, self.distrito, self.numero = tier, distrito, numero

    async def on_submit(self, interaction: discord.Interaction):
        nombre = discord.utils.escape_markdown(self.nombre.value.strip())
        await interaction.client.parcelas.crear_solicitud(
            interaction, self.tier, self.distrito, self.numero, nombre)


class FormularioParcela(discord.ui.View):
    """Formulario efímero. Las listas se rearman en cada paso:
    al elegir el tier solo aparecen sus distritos, y al elegir el rango, sus números."""

    def __init__(self):
        super().__init__(timeout=600)
        self.tier = self.distrito = self.numero = None
        self.rango: tuple[int, int] | None = None
        self._armar()

    def _armar(self) -> None:
        self.clear_items()

        sel_tier = discord.ui.Select(placeholder="1. Tier de la parcela", row=0, options=[
            discord.SelectOption(label=f"Tier {t}", value=t, default=(t == self.tier)) for t in TIERS])
        sel_tier.callback = self._elegir_tier
        self.add_item(sel_tier)

        if self.tier:
            opciones = [discord.SelectOption(label=d, value=d, default=(d == self.distrito))
                        for d in DISTRITOS_POR_TIER[self.tier]]
            sel_distrito = discord.ui.Select(placeholder="2. Distrito", row=1, options=opciones)
        else:
            sel_distrito = discord.ui.Select(placeholder="2. Distrito (primero elegí el tier)", row=1,
                                             options=[discord.SelectOption(label="-", value="-")], disabled=True)
        sel_distrito.callback = self._elegir_distrito
        self.add_item(sel_distrito)

        sel_rango = discord.ui.Select(placeholder="3. Rango del número de parcela", row=2, options=[
            discord.SelectOption(label=f"N.º {a} al {b}", value=f"{a}-{b}", default=(self.rango == (a, b)))
            for a, b in RANGOS_NUMERO])
        sel_rango.callback = self._elegir_rango
        self.add_item(sel_rango)

        if self.rango:
            a, b = self.rango
            sel_numero = discord.ui.Select(placeholder="4. Número de parcela", row=3, options=[
                discord.SelectOption(label=f"N.º {n}", value=str(n), default=(str(n) == self.numero))
                for n in range(a, b + 1)])
        else:
            sel_numero = discord.ui.Select(placeholder="4. Número de parcela (primero elegí el rango)", row=3,
                                           options=[discord.SelectOption(label="-", value="-")], disabled=True)
        sel_numero.callback = self._elegir_numero
        self.add_item(sel_numero)

        boton = discord.ui.Button(label="5. Ponerle nombre y enviar", style=discord.ButtonStyle.primary, row=4)
        boton.callback = self._continuar
        self.add_item(boton)

    async def _refrescar(self, interaction: discord.Interaction) -> None:
        self._armar()
        await interaction.response.edit_message(view=self)

    async def _elegir_tier(self, interaction: discord.Interaction):
        nuevo = interaction.data["values"][0]
        if nuevo != self.tier:
            self.tier, self.distrito = nuevo, None
        await self._refrescar(interaction)

    async def _elegir_distrito(self, interaction: discord.Interaction):
        self.distrito = interaction.data["values"][0]
        await self._refrescar(interaction)

    async def _elegir_rango(self, interaction: discord.Interaction):
        a, b = (int(x) for x in interaction.data["values"][0].split("-"))
        if (a, b) != self.rango:
            self.rango, self.numero = (a, b), None
        await self._refrescar(interaction)

    async def _elegir_numero(self, interaction: discord.Interaction):
        self.numero = interaction.data["values"][0]
        await self._refrescar(interaction)

    async def _continuar(self, interaction: discord.Interaction):
        faltan = [n for n, v in (("Tier", self.tier), ("Distrito", self.distrito), ("Número", self.numero)) if v is None]
        if faltan:
            await interaction.response.send_message(f"Te falta elegir: {', '.join(faltan)}.", ephemeral=True)
            return
        await interaction.response.send_modal(ModalNombre(self.tier, self.distrito, self.numero))


# ---------------------------------------------------------------------------
# Botones persistentes (siguen funcionando después de reiniciar el bot)
# ---------------------------------------------------------------------------
class BotonInscribir(discord.ui.DynamicItem[discord.ui.Button], template=r"parcela:inscribir"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Inscribir parcela", emoji="📝",
                                           style=discord.ButtonStyle.success, custom_id="parcela:inscribir"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            "Elegí los datos de tu parcela y después tocá el botón para ponerle nombre:",
            view=FormularioParcela(), ephemeral=True)


class BotonAprobar(discord.ui.DynamicItem[discord.ui.Button], template=r"parcela:aprobar:(?P<id>\d+)"):
    def __init__(self, sol_id: int):
        self.sol_id = sol_id
        super().__init__(discord.ui.Button(label="Aprobar", emoji="✅",
                                           style=discord.ButtonStyle.success, custom_id=f"parcela:aprobar:{sol_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["id"]))

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.parcelas.revisar(interaction, self.sol_id, aprobar=True)


class ModalRechazo(discord.ui.Modal, title="Rechazar solicitud"):
    motivo = discord.ui.TextInput(label="Motivo (opcional, se le envía al miembro)",
                                  style=discord.TextStyle.paragraph, required=False, max_length=300)

    def __init__(self, sol_id: int):
        super().__init__()
        self.sol_id = sol_id

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.parcelas.revisar(
            interaction, self.sol_id, aprobar=False, motivo=self.motivo.value.strip())


class BotonRechazar(discord.ui.DynamicItem[discord.ui.Button], template=r"parcela:rechazar:(?P<id>\d+)"):
    def __init__(self, sol_id: int):
        self.sol_id = sol_id
        super().__init__(discord.ui.Button(label="Rechazar", emoji="✖️",
                                           style=discord.ButtonStyle.danger, custom_id=f"parcela:rechazar:{sol_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["id"]))

    async def callback(self, interaction: discord.Interaction):
        if not interaction.client.parcelas.puede_revisar(interaction.user):
            await interaction.response.send_message("⛔ No tenés permiso para revisar solicitudes.", ephemeral=True)
            return
        await interaction.response.send_modal(ModalRechazo(self.sol_id))


# ---------------------------------------------------------------------------
# Comandos de admin: /parcelas panel | lista | quitar
# ---------------------------------------------------------------------------
grupo = app_commands.Group(
    name="parcelas", description="Administrar las parcelas del clan",
    default_permissions=discord.Permissions(manage_guild=True), guild_only=True)


@grupo.command(name="panel", description="Publica en este canal el botón para inscribir parcelas")
async def cmd_panel(interaction: discord.Interaction):
    e = discord.Embed(
        title="📝 Inscripción de parcelas",
        description=("¿Tenés una parcela? Inscribila tocando el botón.\n\n"
                     "Vas a elegir **Tier**, **Distrito** y **Número**, y ponerle un **nombre**. "
                     "Un admin la revisa y, si la aprueba, aparece en la lista del clan."),
        color=discord.Color.green())
    vista = discord.ui.View(timeout=None)
    vista.add_item(BotonInscribir())
    await interaction.channel.send(embed=e, view=vista)
    await interaction.response.send_message("Panel publicado.", ephemeral=True)


@grupo.command(name="lista", description="Vuelve a publicar o refresca la lista de parcelas")
async def cmd_lista(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    await interaction.client.parcelas.actualizar_lista()
    await interaction.followup.send("Lista actualizada.", ephemeral=True)


@grupo.command(name="quitar", description="Quita una parcela aprobada de la lista")
@app_commands.describe(solicitud="Número de la solicitud (aparece como #N en el canal de revisión)")
async def cmd_quitar(interaction: discord.Interaction, solicitud: int):
    gestor = interaction.client.parcelas
    async with gestor.almacen.lock:
        s = gestor.almacen.solicitudes.get(str(solicitud))
        if s is None or s["estado"] != "aprobada":
            await interaction.response.send_message("No hay una parcela aprobada con ese número.", ephemeral=True)
            return
        s["estado"] = "eliminada"
        gestor.almacen.guardar()
    await interaction.response.defer(ephemeral=True)
    await gestor.actualizar_lista()
    log.info("Parcela #%s quitada por %s", solicitud, interaction.user)
    await interaction.followup.send(f"Parcela **{s['nombre']}** quitada de la lista.", ephemeral=True)


class ConfirmarLimpiar(discord.ui.View):
    """Pide confirmación antes de vaciar la lista (efímera, solo la ve quien usó el comando)."""

    def __init__(self, autor_id: int, cantidad: int):
        super().__init__(timeout=60)
        self.autor_id = autor_id
        self.cantidad = cantidad

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.autor_id

    @discord.ui.button(label="Sí, vaciar la lista", style=discord.ButtonStyle.danger)
    async def confirmar(self, interaction: discord.Interaction, button: discord.ui.Button):
        gestor = interaction.client.parcelas
        async with gestor.almacen.lock:
            quitadas = 0
            for s in gestor.almacen.solicitudes.values():
                if s["estado"] == "aprobada":
                    s["estado"] = "eliminada"
                    quitadas += 1
            gestor.almacen.guardar()
        self.stop()
        await interaction.response.edit_message(content=f"Vaciando la lista ({quitadas} parcela(s))...", view=None)
        await gestor.actualizar_lista()
        log.info("Lista de parcelas vaciada por %s (%d parcelas)", interaction.user, quitadas)
        await interaction.edit_original_response(
            content=f"🧹 Listo. Quité **{quitadas}** parcela(s) de la lista. Las solicitudes pendientes no se tocaron.")

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancelar(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="Cancelado. La lista quedó igual.", view=None)


@grupo.command(name="limpiar", description="Vacía la lista: quita todas las parcelas aprobadas")
async def cmd_limpiar(interaction: discord.Interaction):
    gestor = interaction.client.parcelas
    cantidad = sum(1 for s in gestor.almacen.solicitudes.values() if s["estado"] == "aprobada")
    if cantidad == 0:
        await interaction.response.send_message("La lista ya está vacía.", ephemeral=True)
        return
    await interaction.response.send_message(
        f"⚠️ Vas a quitar **{cantidad}** parcela(s) aprobada(s) de la lista. ¿Seguro?",
        view=ConfirmarLimpiar(interaction.user.id, cantidad), ephemeral=True)


# ---------------------------------------------------------------------------
# Registro: llamar desde setup_hook en main.py, ANTES de tree.sync(...)
# ---------------------------------------------------------------------------
def registrar_parcelas(client: discord.Client, tree: app_commands.CommandTree, guild_id: int) -> None:
    client.parcelas = GestorParcelas(client)
    client.add_dynamic_items(BotonInscribir, BotonAprobar, BotonRechazar)
    tree.add_command(grupo, guild=discord.Object(id=guild_id))
    log.info("Módulo de parcelas registrado")
