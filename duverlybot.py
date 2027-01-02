import telebot
from telebot import apihelper
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, BotCommand
apihelper.ENABLE_MIDDLEWARE = True
from telethon import TelegramClient, events
from telethon.sessions import StringSession
import asyncio
import os
import threading
import re
import html
import unicodedata
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
import time
import io
import tempfile
import requests

# --- SERVIDOR WEB DE SALUD PARA RENDER ---
class FakeServer(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write("BOT HUGO ACTUALIZADO - VERSION 3.2 🚀".encode("utf-8"))

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()

def iniciar_servidor_falso():
    puerto = int(os.environ.get("PORT", 8080))
    server = HTTPServer(('0.0.0.0', puerto), FakeServer)
    print(f"📡 Servidor escuchando en el puerto {puerto}")
    server.serve_forever()

threading.Thread(target=iniciar_servidor_falso, daemon=True).start()

# --- CONFIGURACIÓN MEDIANTE VARIABLES DE ENTORNO ---
try:
    API_ID = int(os.environ["API_ID"])
    API_HASH = os.environ["API_HASH"]
    BOT_TOKEN = os.environ["BOT_TOKEN"]
except KeyError as e:
    raise ValueError(f"❌ Falta variable de entorno obligatoria: {e}")

_TABLA_VERSALITAS = str.maketrans({
    'ᴀ': 'a', 'ʙ': 'b', 'ᴄ': 'c', 'ᴅ': 'd', 'ᴇ': 'e',
    'ꜰ': 'f', 'ɢ': 'g', 'ʜ': 'h', 'ɪ': 'i', 'ᴊ': 'j',
    'ᴋ': 'k', 'ʟ': 'l', 'ᴍ': 'm', 'ɴ': 'n', 'ᴏ': 'o',
    'ᴘ': 'p', 'ʀ': 'r', 'ʁ': 'r', 'ᴛ': 't', 'ᴜ': 'u',
    'ᴠ': 'v', 'ᴡ': 'w', 'ʏ': 'y', 'ᴢ': 'z', 'ꜱ': 's',
})

def normalizar_unicode(texto):
    """Convierte letras Unicode estilizadas (bold matemático, versalitas
    fonéticas, etc. que usan algunos proveedores para dar formato) a sus
    equivalentes ASCII normales, para que las comparaciones de texto
    (ej. 'SIN RESULTADOS') funcionen siempre sin importar la fuente usada."""
    texto = unicodedata.normalize('NFKD', texto)
    return texto.translate(_TABLA_VERSALITAS)

CAMPOS_XSDOX_PERMITIDOS = {"placa", "npartida", "oficina", "nombre", "doc", "fprop"}

def _limpiar_clave_campo(campo):
    campo = campo.lower().strip()
    for viejo, nuevo in {"á": "a", "é": "e", "í": "i", "ó": "o", "ú": "u", "ñ": "n", "°": "", "º": ""}.items():
        campo = campo.replace(viejo, nuevo)
    return re.sub(r'[^a-z0-9]', '', campo)

def filtrar_campos_xsdox(texto):
    """De la respuesta completa de XS DOX (que trae muchos campos), deja
    solo los campos en CAMPOS_XSDOX_PERMITIDOS, en su orden original, y
    envuelve el valor en <code> para que se pueda copiar con un toque."""
    lineas_filtradas = []
    for linea in texto.split('\n'):
        match = re.match(r'^\s*·\s*(.+?)\s*·\s*(.+)$', linea)
        if not match:
            continue
        campo = match.group(1).strip()
        if _limpiar_clave_campo(campo) not in CAMPOS_XSDOX_PERMITIDOS:
            continue
        valor = html.escape(match.group(2).strip().strip('`').strip())
        campo_escapado = html.escape(campo)

        if _limpiar_clave_campo(campo) == "oficina":
            lineas_filtradas.append(f"<b>· {campo_escapado} : ✅</b> <code>{valor}</code>")
        else:
            lineas_filtradas.append(f"· {campo_escapado} : <code>{valor}</code>")
    return "\n".join(lineas_filtradas)

# Los mismos datos de arriba, con los nombres que puede usar Friurus en /plat
CAMPOS_PLAT = {
    "placa", "nplaca", "noplaca", "nroplaca", "numeroplaca", "numerodeplaca",
    "partida", "npartida", "nopartida", "nropartida", "numpartida", "numeropartida", "numerodepartida",
    "partidaregistral", "npartidaregistral", "nopartidaregistral", "nropartidaregistral",
    "oficina", "oficinaregistral", "ofregistral", "sede", "sederegistral",
    "nombre", "nombres", "nombrecompleto", "propietario", "propietarios", "titular", "titulares", "razonsocial",
    "doc", "documento", "ndoc", "nodoc", "nrodoc", "ndocumento", "nodocumento", "nrodocumento",
    "numerodocumento", "numerodedocumento", "dni", "ruc",
    "fprop", "fechaprop", "fechapropiedad", "fechadepropiedad", "fpropiedad",
    "ano", "anofab", "anofabricacion", "anodefabricacion", "anomod", "anomodelo", "anodemodelo", "anodelmodelo",
    "anofabmod", "anofabricacionmodelo", "anomodelofabricacion",
}

CAMPOS_PLAT_DOCUMENTO = {c for c in CAMPOS_PLAT if "doc" in c or c in ("dni", "ruc")}

def filtrar_campos_plat(texto):
    """De la respuesta de /plat de Friurus deja solo placa, partida, oficina,
    año, nombre, documento y fecha de propiedad, con el mismo formato de XS DOX.
    Devuelve (texto, cantidad de datos sin contar la placa)."""
    salida, datos = [], 0
    # NFC: vuelve a unir la "Ñ" y las tildes, para que se copien bien
    texto = unicodedata.normalize('NFC', texto)
    lineas = [re.sub(r'[`*]|__', '', l).strip() for l in texto.split('\n')]
    lineas = [l for l in lineas if l]
    patron = re.compile(r'^\W*(\w.*?)\s*(?:[·•:►»=|\u2190-\u21ff\u2794-\u27be]|->|\s[-–—]\s)[\s>:·•]*(.*)$')
    for i, linea in enumerate(lineas):
        match = patron.match(linea)
        if not match:
            continue
        campo = match.group(1).strip(" .[]()")
        clave = _limpiar_clave_campo(campo).rstrip("0123456789")  # "PROPIETARIO 1"
        if clave not in CAMPOS_PLAT:
            continue
        valor = match.group(2).strip()
        if not valor and i + 1 < len(lineas) and not patron.match(lineas[i + 1]):
            valor = lineas[i + 1].strip(" -•·")  # el valor vino en la línea siguiente
        if not valor:
            continue
        datos += "placa" not in clave
        # "46721157 (DNI)": el tipo va fuera para que al tocar se copie solo el número
        partes = re.match(r'^(.+?)\s*(\([^()]*\))$', valor) if clave in CAMPOS_PLAT_DOCUMENTO else None
        valor, extra = partes.groups() if partes else (valor, "")
        campo, valor, extra = html.escape(campo), html.escape(valor), html.escape(f" {extra}" if extra else "")
        if "ofi" in clave or "sede" in clave or clave == "ofregistral":
            salida.append(f"<b>· {campo} : ✅</b> <code>{valor}</code>")
        else:
            salida.append(f"· {campo} : <code>{valor}</code>{extra}")
    return "\n".join(salida), datos

TXT_FRANCHESCO = "FRANCHESCO"
TXT_FRIURUS    = "FRIURUS"   # grupo "FRIURUS DATA" (se ignora el emoji del nombre)
# Proveedores que funcionan igual que Franchesco (mismos comandos y mismo filtrado)
MOTORES_TIPO_FRANCHESCO = ["FRANCHESCO", "FRIURUS DATA"]
# --- DF VIP DESACTIVADO TEMPORALMENTE (no está funcionando) ---
# Para activarlo: quita el "#" de la primera línea y borra la línea "= None".
# TXT_GHOSTOPS   = "DF VIP"
TXT_GHOSTOPS   = None
TXT_XSDOX      = "XS DOX VIP"  # nombre EXACTO del grupo/chat (sin contener texto extra)

USER_NORTH_BOT = "northdatabasicbot"

# Frases con las que North Data y XS DOX avisan que no hay TIVE
PALABRAS_SIN_TIVE = [
    "NO SE HAN ENCONTRADO", "NOT FOUND", "NO SE ENCONTRO", "NO SE ENCONTRARON", "NO ENCONTRAD",
    "NO SE HALLARON", "NO SE HALLO", "SIN RESULTADOS", "SIN REGISTROS", "SIN INFORMACI",
    "NO HAY RESULTADOS", "NO HAY REGISTROS", "NO HAY INFORMACI", "NO CUENTA CON", "NO TIENE TIVE",
    "NO REGISTRA", "NO DISPONIBLE", "NO FUE EXITOSA", "NO EXISTE", "ERROR",
]

SESSION_STRING = os.environ.get("SESSION_STRING", None)

bot = telebot.TeleBot(BOT_TOKEN)

@bot.middleware_handler(update_types=['message'])
def normalizar_comandos_minusculas(bot_instance, message):
    if message.text and message.text.startswith('/'):
        partes = message.text.split(maxsplit=1)
        comando_minuscula = partes[0].lower()
        if len(partes) > 1:
            message.text = f"{comando_minuscula} {partes[1]}"
        else:
            message.text = comando_minuscula

if SESSION_STRING:
    print("🔐 Iniciando Telethon con StringSession...")
    client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH)
else:
    print("📁 Usando sesión por archivo local (sesion_hugo)...")
    client = TelegramClient('sesion_hugo', API_ID, API_HASH)

chat_id_hugo = None
loop_principal = None

entidad_franchesco = None
entidad_friurus    = None
entidad_ghostops   = None
entidad_north_bot  = None
entidad_xsdox      = None

id_franchesco = None
id_friurus    = None
id_ghostops   = None
id_north_bot  = None
id_xsdox      = None

control_operaciones = {}
# Solo en /denuncias un proveedor puede mandar varios PDF: su parte se cierra
# cuando pasan estos segundos sin que envíe otro. En los demás comandos manda
# uno solo y se cierra al recibirlo.
ESPERA_MAS_PDF = 25
pdf_recibido_por_operacion = {}
imagenes_procesadas_recientes = []

async def mapear_motores_por_id():
    global entidad_franchesco, entidad_friurus, entidad_ghostops, entidad_north_bot, entidad_xsdox
    global id_franchesco, id_friurus, id_ghostops, id_north_bot, id_xsdox

    if not client.is_connected():
        await client.connect()

    print("📋 Sincronizando e indexando IDs reales de Telegram...")
    GRUPOS_A_OBVIAR = ["CANAL FRANCHESCO DATA SAC", "FRANCHESCO MASTER", "DF VIP [ GRUPO 05 ]"]

    async for dialog in client.iter_dialogs(limit=150):
        if dialog.name:
            nombre_chat_upper = dialog.name.strip().upper()

            if any(obviar.upper() in nombre_chat_upper for obviar in GRUPOS_A_OBVIAR):
                continue

            if TXT_FRANCHESCO in nombre_chat_upper and not entidad_franchesco:
                entidad_franchesco = dialog.input_entity
                id_franchesco = dialog.id
                print(f"🎯 ID Franchesco Fijado: {id_franchesco} ({dialog.name})")

            elif TXT_FRIURUS in nombre_chat_upper and not entidad_friurus:
                entidad_friurus = dialog.input_entity
                id_friurus = dialog.id
                print(f"🎯 ID Friurus Data Fijado: {id_friurus} ({dialog.name})")

            elif TXT_GHOSTOPS and TXT_GHOSTOPS in nombre_chat_upper and not entidad_ghostops:
                entidad_ghostops = dialog.input_entity
                id_ghostops = dialog.id
                print(f"🎯 ID DF VIP [GRUPO 08] Fijado: {id_ghostops} ({dialog.name})")

            elif nombre_chat_upper == TXT_XSDOX and not entidad_xsdox:
                entidad_xsdox = dialog.input_entity
                id_xsdox = dialog.id
                print(f"🎯 ID XS DOX VIP Fijado: {id_xsdox} ({dialog.name})")

    try:
        entidad_north_bot = await client.get_input_entity(USER_NORTH_BOT)
        full_north = await client.get_entity(entidad_north_bot)
        id_north_bot = full_north.id
        print(f"🎯 ID North Bot Fijado: {id_north_bot} (@{USER_NORTH_BOT})")
    except Exception as e:
        print(f"⚠️ Alerta North Bot: {e}")

async def flujo_friurus_tive(placa, op_data):
    """En /tive, Friurus recibe primero /plat (datos de la placa) y 7
    segundos después /tive. Si /tive no encuentra nada, se prueba con /tiv
    (ver reintentar_friurus_tiv)."""
    try:
        enviado = await client.send_message(entidad_friurus, f"/plat {placa}")
        op_data["friurus_pla_id"] = enviado.id
    except Exception as e:
        print(f"❌ Error al enviar /plat a Friurus: {e}")
        op_data["motores"]["FRIURUS PLA"] = True

    await asyncio.sleep(7)

    op_data["friurus_tive_id"] = await enviar_consulta(op_data, "FRIURUS DATA", entidad_friurus, f"/tive {placa}")

async def reintentar_friurus_tiv(clave_operacion, op_data):
    """Friurus no encontró con /tive: 7 segundos después (por el anti-spam)
    se prueba con /tiv."""
    await asyncio.sleep(7)
    if control_operaciones.get(clave_operacion) is not op_data or op_data["motores"]["FRIURUS DATA"]:
        return
    op_data["friurus_tiv_id"] = await enviar_consulta(op_data, "FRIURUS DATA", entidad_friurus, f"/tiv {op_data['placa']}")
    if not op_data["friurus_tiv_id"]:
        registrar_sin_tive(clave_operacion, "FRIURUS DATA")

def procesar_plat_friurus(clave_operacion, op_data, texto):
    """Respuesta de /plat en Friurus: envía a Mi Bot los datos de la placa."""
    texto = normalizar_unicode(texto or "").strip()
    texto_norm = texto.upper()
    if not texto or texto.startswith("/") or op_data["motores"].get("FRIURUS PLA"):
        return

    campos, datos = filtrar_campos_plat(texto)
    carga = ["CARGANDO", "BUSCANDO", "PROCESANDO", "ESPERE", "ESPERA", "CONSULTANDO", "UN MOMENTO", "OBTENIENDO", "SOLICITUD RECIBIDA"]
    cerrar = True
    if datos:
        cuerpo = campos
    elif "ANTI-SPAM" in texto_norm:
        cuerpo = "⏳ Anti-Spam activo: no entregó los datos de la placa (/plat)."
    elif any(p in texto_norm for p in PALABRAS_SIN_TIVE):
        cuerpo = "❌ No se encontró información de la placa (/plat)."
    elif any(p in texto_norm for p in carga):
        return
    else:
        # Formato no reconocido: se envía completo para no perder los datos
        lineas = [l for l in texto.split('\n') if "CONSULTADO POR" not in l.upper() and "CREDITOS" not in l.upper()]
        cuerpo, cerrar = html.escape("\n".join(lineas).strip()[:3500]), False
        if not cuerpo or cuerpo in op_data.setdefault("plat_enviados", set()):
            return
        op_data["plat_enviados"].add(cuerpo)

    op_data["plat_respondio"] = True
    bot.send_message(op_data["chat_id"], f"📢 <b>Respuesta de [FRIURUS DATA]:</b>\n🏁 Placa/Partida: <code>{op_data['placa']}</code>\n\n{cuerpo}", parse_mode="HTML")
    if cerrar and control_operaciones.get(clave_operacion) is op_data:
        verificar_y_marcar_respuesta(clave_operacion, "FRIURUS PLA")

async def enviar_consulta(op_data, motor, entidad, texto):
    """Envía el comando al proveedor y guarda el id del mensaje, para
    reconocer sus respuestas aunque no mencionen la placa. Devuelve ese id,
    o None si no se pudo enviar."""
    try:
        enviado = await client.send_message(entidad, texto)
        op_data.setdefault("ids_enviados", {}).setdefault(motor, set()).add(enviado.id)
        return enviado.id
    except Exception as e:
        print(f"❌ Error al enviar {texto} a {motor}: {e}")
        return None

def nombre_como_reporte(nombre):
    """DENUNCIA_X.pdf -> REPORTE_X.pdf y DENUNCIAS_X.pdf -> REPORTES_X.pdf,
    respetando mayúsculas y minúsculas."""
    def cambiar(m):
        palabra = m.group(0)
        if palabra.isupper(): return "REPORTE"
        return "Reporte" if palabra[0].isupper() else "reporte"
    return re.sub("denuncia", cambiar, nombre, flags=re.IGNORECASE)

async def cerrar_motor_tras_pdf(clave_operacion, op_data, motor):
    """Cierra la parte del proveedor solo si ya no manda más PDF."""
    recibidos = op_data["docs"][motor]
    await asyncio.sleep(ESPERA_MAS_PDF)
    if op_data["docs"][motor] == recibidos and control_operaciones.get(clave_operacion) is op_data:
        verificar_y_marcar_respuesta(clave_operacion, motor)

def procesar_respuesta_rq(clave_operacion, motor, texto):
    """Respuestas de /rq que no son PDF: avisa si no se encontró o si el
    proveedor falló. Cualquier otro texto se reenvía y se sigue esperando el PDF."""
    op_data = control_operaciones[clave_operacion]
    texto = (texto or "").strip()
    texto_norm = normalizar_unicode(texto).upper()
    if not texto or texto.startswith("/"):
        return

    fallas = ["ANTI-SPAM", "ERROR", "NO FUE EXITOSA", "NO DISPONIBLE"]
    no_hay = [p for p in PALABRAS_SIN_TIVE if p not in fallas] + ["NO TIENE", "NO PRESENTA", "SIN REQUISITORIA", "SIN REQUERIMIENTO"]
    carga = ["CARGANDO", "BUSCANDO", "CONSULTANDO", "PROCESANDO", "ESPERE", "ESPERA", "UN MOMENTO", "OBTENIENDO", "SOLICITUD RECIBIDA"]

    if any(p in texto_norm for p in no_hay):
        estado, cerrar = "❌ No se encontró información.", True
    elif any(p in texto_norm for p in fallas):
        estado, cerrar = "⚠️ El proveedor falló. Esto NO significa que no tenga RQ: vuelve a consultar.", True
    elif any(p in texto_norm for p in carga):
        return
    else:
        estado, cerrar = "ℹ️ Respondió con texto:", False

    op_data["rq_respondieron"].add(motor)
    # Se incluye lo que dijo el proveedor para poder comprobarlo
    bot.send_message(op_data["chat_id"], f"📢 <b>Respuesta de [{motor}]:</b>\n🏁 Placa: <code>{op_data['placa']}</code>\n\n{estado}\n\n<i>{html.escape(texto[:1500])}</i>", parse_mode="HTML")
    if cerrar:
        verificar_y_marcar_respuesta(clave_operacion, motor)

def avisar_rq_sin_respuesta(op_data):
    """Al cerrar un /rq, avisa qué proveedores no contestaron."""
    lineas = [f"⚠️ <b>{motor}</b>: no respondió" for motor, listo in op_data["motores"].items()
              if not listo and motor_activo(motor) and motor not in op_data["rq_respondieron"] and motor not in op_data.get("docs", {})]
    if not lineas:
        return
    try:
        bot.send_message(op_data["chat_id"], f"📢 <b>RQ sin respuesta</b>\n🏁 Placa: <code>{op_data['placa']}</code>\n\n" + "\n".join(lineas) + "\n\nEsto NO significa que no tenga RQ: vuelve a consultar.", parse_mode="HTML")
    except Exception as e:
        print(f"⚠️ No se pudo enviar el aviso de RQ sin respuesta: {e}")

def avisar_proveedores_sin_tive(op_data):
    """Al cerrar un /tive, avisa en un solo mensaje qué proveedores no
    contestaron nada claro, para que ninguno se quede callado."""
    lineas = []
    for motor, listo in op_data["motores"].items():
        if listo or motor == "FRIURUS PLA" or motor in op_data["con_botones"] or motor in op_data.get("docs", {}) or not motor_activo(motor):
            continue
        lineas.append(f"⚠️ <b>{motor}</b>: no entregó la TIVE (sin respuesta clara)")
    if motor_activo("FRIURUS PLA") and not op_data["motores"]["FRIURUS PLA"] and not op_data.get("plat_respondio"):
        lineas.append("⚠️ <b>FRIURUS (/plat)</b>: no respondió con los datos de la placa")
    if not lineas:
        return
    try:
        bot.send_message(op_data["chat_id"], f"📢 <b>Proveedores sin TIVE</b>\n🏁 Placa: <code>{op_data['placa']}</code>\n\n" + "\n".join(lineas), parse_mode="HTML")
    except Exception as e:
        print(f"⚠️ No se pudo enviar el aviso de proveedores sin TIVE: {e}")

def registrar_sin_tive(clave_operacion, motor):
    """El proveedor dijo que no hay TIVE: se avisa y se cierra su parte."""
    op_data = control_operaciones[clave_operacion]
    bot.send_message(op_data["chat_id"], f"📢 <b>Respuesta de [{motor}]:</b>\n🏁 Placa/Partida: <code>{op_data['placa']}</code>\n\n❌ No se encontró información.", parse_mode="HTML")
    verificar_y_marcar_respuesta(clave_operacion, motor)

def liberar_operacion_de_memoria(clave_operacion):
    global control_operaciones, pdf_recibido_por_operacion
    op_sin_respuesta = None
    if clave_operacion in control_operaciones:
        op_data = control_operaciones[clave_operacion]
        if (op_data["origen"] == "TIVE" and not op_data.get("hubo_respuesta")
                and not pdf_recibido_por_operacion.get(clave_operacion)):
            op_sin_respuesta = op_data
        msg_carga = control_operaciones[clave_operacion].get("msg_carga")
        if msg_carga:
            try:
                bot.delete_message(msg_carga.chat.id, msg_carga.message_id)
            except Exception:
                pass
        del control_operaciones[clave_operacion]
        if op_data["origen"] == "TIVE":
            avisar_proveedores_sin_tive(op_data)
        elif op_data["origen"] == "RQ":
            avisar_rq_sin_respuesta(op_data)
        print(f"🧹 [MEMORIA] Operación [{clave_operacion}] liberada.")

    if clave_operacion in pdf_recibido_por_operacion:
        del pdf_recibido_por_operacion[clave_operacion]

    # /tive terminó sin ninguna respuesta útil: se lanza /partida automáticamente
    if op_sin_respuesta:
        print(f"🔁 [TIVE] Sin respuesta para {op_sin_respuesta['placa']}. Lanzando /partida...")
        iniciar_consulta_ftp(op_sin_respuesta["chat_id"], op_sin_respuesta["message_id"],
                             "partida", op_sin_respuesta["placa"], "Partida SUNARP",
                             aviso="⚠️ Ningún proveedor encontró la TIVE.\n")

async def timeout_seguridad_operacion(clave_operacion, segundos=90):
    global control_operaciones
    # Se recuerda la operación exacta: si la misma placa se vuelve a consultar,
    # este temporizador no debe cortar la consulta nueva.
    op_original = control_operaciones.get(clave_operacion)
    await asyncio.sleep(segundos)
    # Si Friurus está en su segundo intento (/tiv), se le da un poco más de tiempo
    if (op_original and op_original.get("friurus_reintento") and not op_original["motores"]["FRIURUS DATA"]
            and control_operaciones.get(clave_operacion) is op_original):
        await asyncio.sleep(30)
    # En /denuncias, si están llegando varios PDF se espera a que terminen (con un tope)
    for _ in range(8 if op_original and op_original["origen"] == "DENUNCIAS" else 0):
        recibidos = sum(op_original.get("docs", {}).values())
        if not recibidos or control_operaciones.get(clave_operacion) is not op_original:
            break
        await asyncio.sleep(ESPERA_MAS_PDF)
        if sum(op_original["docs"].values()) == recibidos:
            break
    if op_original is not None and control_operaciones.get(clave_operacion) is op_original:
        print(f"⏱️ [TIME-OUT] Forzando liberación de [{clave_operacion}] ({segundos}s).")
        liberar_operacion_de_memoria(clave_operacion)

def motor_activo(nombre_motor):
    """False si el grupo está desactivado o no se encontró al arrancar:
    así la operación no se queda esperando una respuesta que nunca llegará."""
    entidades = {
        "DF VIP": entidad_ghostops,
        "FRANCHESCO": entidad_franchesco,
        "FRIURUS DATA": entidad_friurus,
        "FRIURUS PLA": entidad_friurus,
        "NORTH DATA": entidad_north_bot,
        "XS DOX VIP": entidad_xsdox,
    }
    return entidades.get(nombre_motor, True) is not None

def verificar_y_marcar_respuesta(clave_operacion, motor):
    global control_operaciones
    if clave_operacion not in control_operaciones:
        return

    if motor in control_operaciones[clave_operacion]["motores"]:
        control_operaciones[clave_operacion]["motores"][motor] = True
        print(f"📊 [PROGRESO {clave_operacion}]: {motor} -> ✅ REGISTRADO.")

    motores = control_operaciones[clave_operacion]["motores"]
    if all(listo or not motor_activo(nombre) for nombre, listo in motores.items()):
        liberar_operacion_de_memoria(clave_operacion)

# =====================================================================
# --- SECCIÓN DE COMANDOS ---
# =====================================================================

@bot.message_handler(commands=['placa'])
def recibir_orden_imagenes(message):
    global chat_id_hugo, entidad_north_bot, loop_principal, control_operaciones
    chat_id_hugo = message.chat.id
    texto = message.text.split()
    if len(texto) < 2:
        bot.reply_to(message, "❌ Envía la placa. Ejemplo: /placa CAJ270")
        return

    placa = texto[1].upper().strip().replace("-", "").replace(" ", "")
    clave_operacion = f"{placa}_PLACA"

    if entidad_north_bot:
        msg_carga = bot.reply_to(message, f"📸 Consultando en NORTH DATA para {placa}...")
        control_operaciones[clave_operacion] = {
            "placa": placa,
            "origen": "PLACA",
            "msg_carga": msg_carga,
            "fotos_north": 0,
            "motores": {"NORTH DATA": False}
        }
        if loop_principal:
            asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "NORTH DATA", entidad_north_bot, f"/pla {placa}"), loop_principal)
            asyncio.run_coroutine_threadsafe(timeout_seguridad_operacion(clave_operacion, 90), loop_principal)

@bot.message_handler(commands=['tive'])
def recibir_orden_tive_global(message):
    global chat_id_hugo, loop_principal, control_operaciones
    global entidad_ghostops, entidad_franchesco, entidad_north_bot

    chat_id_hugo = message.chat.id
    texto = message.text.split()
    if len(texto) < 2:
        bot.reply_to(message, "❌ Envía la placa. Ejemplo: /tive CAJ270")
        return

    placa = texto[1].upper().strip().replace("-", "").replace(" ", "")
    clave_operacion = f"{placa}_TIVE"
    msg_carga = bot.reply_to(message, f"⚡ ¡Ráfaga /tive activada para {placa}!\nDisparando consultas a los proveedores...")

    if not loop_principal: return
    control_operaciones[clave_operacion] = {
        "placa": placa,
        "origen": "TIVE",
        "chat_id": message.chat.id,
        "message_id": message.message_id,
        "hubo_respuesta": False,
        "con_botones": set(),   # proveedores que ofrecieron el documento con un botón
        "msg_carga": msg_carga,
        "fotos_north": 0,
        "motores": {
            "DF VIP": False,
            "FRANCHESCO": False,
            "FRIURUS DATA": False,
            "FRIURUS PLA": False,   # datos de /plat en Friurus
            "NORTH DATA": False,
            "XS DOX VIP": False
        }
    }

    if entidad_franchesco:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "FRANCHESCO", entidad_franchesco, f"/tive {placa}"), loop_principal)
    if entidad_friurus:
        asyncio.run_coroutine_threadsafe(flujo_friurus_tive(placa, control_operaciones[clave_operacion]), loop_principal)
    if entidad_ghostops:
        asyncio.run_coroutine_threadsafe(client.send_message(entidad_ghostops, f"/tive {placa}"), loop_principal)

    if entidad_xsdox:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "XS DOX VIP", entidad_xsdox, f"/tive {placa}"), loop_principal)

    if entidad_north_bot:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "NORTH DATA", entidad_north_bot, f"/tive {placa}"), loop_principal)

    asyncio.run_coroutine_threadsafe(timeout_seguridad_operacion(clave_operacion, 90), loop_principal)

@bot.message_handler(commands=['boleta'])
def recibir_orden_boleta_global(message):
    global chat_id_hugo, loop_principal, control_operaciones
    global entidad_ghostops, entidad_franchesco, entidad_north_bot

    chat_id_hugo = message.chat.id
    texto = message.text.split()
    if len(texto) < 2:
        bot.reply_to(message, "❌ Envía la placa. Ejemplo: /boleta CAJ270")
        return

    placa = texto[1].upper().strip().replace("-", "").replace(" ", "")
    clave_operacion = f"{placa}_BOLETA"
    msg_carga = None
    try:
        msg_carga = bot.reply_to(message, f"🧾 ¡Ráfaga /boleta activada para {placa}!\nDisparando consultas de boletas informativas...")
    except Exception as network_error:
        print(f"⚠️ Aviso de red: {network_error}")

    if not loop_principal: return
    control_operaciones[clave_operacion] = {
        "placa": placa,
        "origen": "BOLETA",
        "msg_carga": msg_carga,
        "motores": {
            "DF VIP": False,
            "FRANCHESCO": False,
            "FRIURUS DATA": False,
            "NORTH DATA": False,
            "XS DOX VIP": False
        }
    }

    if entidad_franchesco:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "FRANCHESCO", entidad_franchesco, f"/boi {placa}"), loop_principal)
    if entidad_friurus:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "FRIURUS DATA", entidad_friurus, f"/bolif {placa}"), loop_principal)
    if entidad_ghostops:
        asyncio.run_coroutine_threadsafe(client.send_message(entidad_ghostops, f"/boi {placa}"), loop_principal)

    if entidad_xsdox:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "XS DOX VIP", entidad_xsdox, f"/boleta {placa}"), loop_principal)

    if entidad_north_bot:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "NORTH DATA", entidad_north_bot, f"/bol {placa}"), loop_principal)

    asyncio.run_coroutine_threadsafe(timeout_seguridad_operacion(clave_operacion, 90), loop_principal)

@bot.message_handler(commands=['propiedades'])
def recibir_orden_partidadni_global(message):
    global chat_id_hugo, loop_principal, control_operaciones
    global entidad_ghostops, entidad_franchesco

    chat_id_hugo = message.chat.id
    texto = message.text.split()
    if len(texto) < 2:
        bot.reply_to(message, "❌ Envía el DNI. Ejemplo: /propiedades 12345678")
        return

    dni = texto[1].upper().strip()
    clave_operacion = f"{dni}_PARTIDADNI"
    msg_carga = None
    try:
        msg_carga = bot.reply_to(message, f"📑 ¡Ráfaga /propiedades activada para DNI: {dni}!\nConsultando...")
    except Exception as network_error:
        print(f"⚠️ Aviso de red: {network_error}")

    if not loop_principal: return
    control_operaciones[clave_operacion] = {
        "placa": dni,
        "origen": "PARTIDADNI",
        "msg_carga": msg_carga,
        "motores": {
            "DF VIP": False,
            "FRANCHESCO": False,
            "FRIURUS DATA": False
        }
    }

    if entidad_franchesco:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "FRANCHESCO", entidad_franchesco, f"/propdf {dni}"), loop_principal)
    if entidad_friurus:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "FRIURUS DATA", entidad_friurus, f"/propdf {dni}"), loop_principal)
    if entidad_ghostops:
        asyncio.run_coroutine_threadsafe(client.send_message(entidad_ghostops, f"/propdf {dni}"), loop_principal)

    asyncio.run_coroutine_threadsafe(timeout_seguridad_operacion(clave_operacion, 90), loop_principal)

@bot.message_handler(commands=['nombre'])
def recibir_orden_nombre_global(message):
    global chat_id_hugo, loop_principal, control_operaciones
    global entidad_ghostops, entidad_franchesco

    chat_id_hugo = message.chat.id
    texto_completo = message.text.split(maxsplit=1)
    if len(texto_completo) < 2:
        bot.reply_to(message, "❌ Envía el nombre completo. Ejemplo: /nombre CRISTIAN CONDORI MONTOYA")
        return

    nombre_original = texto_completo[1].upper().strip()
    palabras = nombre_original.split()
    nombre_formateado = " | ".join(palabras)
    clave_operacion = f"{''.join(palabras)}_NOMBRE"

    msg_carga = None
    try:
        msg_carga = bot.reply_to(message, f"👤 Búsqueda por Nombre activada: {nombre_original}\nFormato: `/nm {nombre_formateado}`")
    except Exception as network_error:
        print(f"⚠️ Aviso de red: {network_error}")

    if not loop_principal: return
    control_operaciones[clave_operacion] = {
        "placa": "".join(palabras),
        "origen": "NOMBRE",
        "msg_carga": msg_carga,
        "motores": {
            "DF VIP": False,
            "FRANCHESCO": False,
            "FRIURUS DATA": False
        }
    }

    if entidad_franchesco:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "FRANCHESCO", entidad_franchesco, f"/nm {nombre_formateado}"), loop_principal)
    if entidad_friurus:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "FRIURUS DATA", entidad_friurus, f"/nm {nombre_formateado}"), loop_principal)
    if entidad_ghostops:
        asyncio.run_coroutine_threadsafe(client.send_message(entidad_ghostops, f"/nm {nombre_formateado}"), loop_principal)

    asyncio.run_coroutine_threadsafe(timeout_seguridad_operacion(clave_operacion, 90), loop_principal)

@bot.message_handler(commands=['denuncias'])
def recibir_orden_denuncias_global(message):
    global chat_id_hugo, loop_principal, control_operaciones
    global entidad_ghostops, entidad_franchesco

    chat_id_hugo = message.chat.id
    texto = message.text.split()
    if len(texto) < 2:
        bot.reply_to(message, "❌ Envía la placa. Ejemplo: /denuncias CAJ270")
        return

    placa = texto[1].upper().strip().replace("-", "").replace(" ", "")
    clave_operacion = f"{placa}_DENUNCIAS"
    msg_carga = None
    try:
        msg_carga = bot.reply_to(message, f"🚨 ¡Ráfaga /denuncias activada para {placa}!\nConsultando antecedentes...")
    except Exception as network_error:
        print(f"⚠️ Aviso de red: {network_error}")

    if not loop_principal: return
    control_operaciones[clave_operacion] = {
        "placa": placa,
        "origen": "DENUNCIAS",
        "msg_carga": msg_carga,
        "motores": {
            "DF VIP": False,
            "FRANCHESCO": False,
            "FRIURUS DATA": False
        }
    }

    if entidad_franchesco:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "FRANCHESCO", entidad_franchesco, f"/denpla {placa}"), loop_principal)
    if entidad_friurus:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "FRIURUS DATA", entidad_friurus, f"/denp {placa}"), loop_principal)
    if entidad_ghostops:
        asyncio.run_coroutine_threadsafe(client.send_message(entidad_ghostops, f"/denunv {placa}"), loop_principal)

    asyncio.run_coroutine_threadsafe(timeout_seguridad_operacion(clave_operacion, 90), loop_principal)

@bot.message_handler(commands=['rq'])
def recibir_orden_rq_global(message):
    global chat_id_hugo, loop_principal, control_operaciones
    global entidad_franchesco, entidad_xsdox

    chat_id_hugo = message.chat.id
    texto = message.text.split()
    if len(texto) < 2:
        bot.reply_to(message, "❌ Envía la placa. Ejemplo: /rq CAJ270")
        return

    placa = texto[1].upper().strip().replace("-", "").replace(" ", "")
    clave_operacion = f"{placa}_RQ"
    msg_carga = None
    try:
        msg_carga = bot.reply_to(message, f"🔍 ¡Consulta /rq activada para {placa}!\nDisparando solicitud...")
    except Exception as network_error:
        print(f"⚠️ Aviso de red: {network_error}")

    if not loop_principal: return
    control_operaciones[clave_operacion] = {
        "placa": placa,
        "origen": "RQ",
        "chat_id": message.chat.id,
        "rq_respondieron": set(),    # proveedores que ya contestaron algo
        "msg_carga": msg_carga,
        "motores": {
            "FRANCHESCO": False,
            "XS DOX VIP": False
        }
    }

    if entidad_franchesco:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "FRANCHESCO", entidad_franchesco, f"/rqv {placa}"), loop_principal)
    if entidad_xsdox:
        asyncio.run_coroutine_threadsafe(enviar_consulta(control_operaciones[clave_operacion], "XS DOX VIP", entidad_xsdox, f"/rqpla {placa}"), loop_principal)

    asyncio.run_coroutine_threadsafe(timeout_seguridad_operacion(clave_operacion, 90), loop_principal)

# =====================================================================
# --- API FILTRA TU PLACA (/informe y /partida) ---
# =====================================================================
FTP_API = "https://filtratuplaca.com/api/v1"
FTP_CLAVE = os.environ.get("FILTRATUPLACA_API_KEY")
FTP_INTERVALO = 10      # segundos entre cada consulta de avance
FTP_MAX_ESPERA = 600    # tope de espera (10 min) por consulta

class ErrorFiltraTuPlaca(Exception):
    pass

def ftp_pedir_pdf(tipo, placa):
    """tipo: 'informe' o 'partida'. Devuelve los bytes del PDF."""
    if not FTP_CLAVE:
        raise ErrorFiltraTuPlaca("Falta configurar FILTRATUPLACA_API_KEY en el servidor.")
    h = {"Authorization": f"Bearer {FTP_CLAVE}"}

    r = requests.post(f"{FTP_API}/{tipo}", json={"placa": placa}, headers=h, timeout=30)
    try:
        datos = r.json()
    except ValueError:
        print(f"⚠️ [FTP] Respuesta no-JSON HTTP {r.status_code}: {r.text[:300]}")
        if r.status_code == 403 and "cloudflare" in (r.headers.get("server") or "").lower():
            raise ErrorFiltraTuPlaca("Cloudflare bloqueó la conexión desde el servidor (HTTP 403). Hay que permitir /api/v1/ en Cloudflare.")
        raise ErrorFiltraTuPlaca(f"Respuesta inválida del servidor (HTTP {r.status_code}).")
    if not datos.get("exito"):
        raise ErrorFiltraTuPlaca(datos.get("error") or f"Error HTTP {r.status_code}")
    id_consulta = datos["id"]

    inicio = time.time()
    while True:
        if time.time() - inicio > FTP_MAX_ESPERA:
            raise ErrorFiltraTuPlaca("Tiempo de espera agotado. Intenta de nuevo más tarde.")
        time.sleep(FTP_INTERVALO)
        try:
            e = requests.get(f"{FTP_API}/consultas/{id_consulta}", headers=h, timeout=30).json()
        except (requests.RequestException, ValueError) as err:
            print(f"⚠️ [FTP] Error consultando avance: {err}")
            continue
        if e.get("estado") == "listo":
            break
        if e.get("estado") == "error":
            raise ErrorFiltraTuPlaca(e.get("mensaje") or "La consulta falló.")

    pdf = requests.get(f"{FTP_API}/consultas/{id_consulta}/pdf", headers=h, timeout=60)
    if pdf.status_code != 200:
        raise ErrorFiltraTuPlaca(f"No se pudo descargar el PDF (HTTP {pdf.status_code}).")
    return pdf.content

def _procesar_ftp(message, tipo, comando, titulo):
    texto = message.text.split()
    if len(texto) < 2:
        bot.reply_to(message, f"❌ Envía la placa. Ejemplo: /{comando} CAJ270")
        return

    placa = texto[1].upper().strip().replace("-", "").replace(" ", "")
    iniciar_consulta_ftp(message.chat.id, message.message_id, tipo, placa, titulo)

def iniciar_consulta_ftp(chat_id, message_id, tipo, placa, titulo, aviso=""):
    """Pide el PDF en un hilo propio y lo envía al chat. La usan /informe,
    /partida y el respaldo automático de /tive."""
    def trabajo():
        msg_carga = None
        try:
            msg_carga = bot.send_message(chat_id, f"{aviso}🔍 Generando {titulo} de {placa}...\n⏳ Puede tardar de 1 a 5 minutos.",
                                         reply_to_message_id=message_id)
        except Exception as e:
            print(f"⚠️ Aviso de red: {e}")

        try:
            contenido = ftp_pedir_pdf(tipo, placa)
            archivo = io.BytesIO(contenido)
            archivo.name = f"{tipo.upper()}_{placa}.pdf"
            bot.send_document(chat_id, archivo,
                              caption=f"✅ {titulo} de <b>{html.escape(placa)}</b>",
                              parse_mode="HTML", reply_to_message_id=message_id)
        except ErrorFiltraTuPlaca as e:
            bot.send_message(chat_id, f"❌ {titulo} {placa}: {html.escape(str(e))}", parse_mode="HTML")
        except Exception as e:
            print(f"❌ [FTP] Error inesperado en {tipo} {placa}: {e}")
            bot.send_message(chat_id, f"❌ Error inesperado al generar {titulo} de {placa}.")
        finally:
            if msg_carga:
                try:
                    bot.delete_message(msg_carga.chat.id, msg_carga.message_id)
                except Exception:
                    pass

    # Hilo propio: la consulta tarda minutos y no debe bloquear al bot
    threading.Thread(target=trabajo, daemon=True).start()

@bot.message_handler(commands=['informe'])
def recibir_orden_informe(message):
    _procesar_ftp(message, "informe", "informe", "Informe completo")

@bot.message_handler(commands=['partida'])
def recibir_orden_partida(message):
    _procesar_ftp(message, "partida", "partida", "Partida SUNARP")

# =====================================================================
# --- PANEL INTERACTIVO Y MENÚ ---
# =====================================================================

def generar_menu_principal(first_name):
    markup = InlineKeyboardMarkup(row_width=2)
    numero_whatsapp = "51952513161"

    msg_ayuda = urllib.parse.quote("NECESITO AYUDA POR FAVOR LLAMAME")
    msg_avisar = urllib.parse.quote("hay algo que no esta funcionando bien")
    msg_urgencia = urllib.parse.quote("por favor llamame urgente tengo unos problemas")

    btn_ayuda = InlineKeyboardButton("🆘 AYUDA", url=f"https://wa.me/{numero_whatsapp}?text={msg_ayuda}")
    btn_avisar = InlineKeyboardButton("📢 AVISAR", url=f"https://wa.me/{numero_whatsapp}?text={msg_avisar}")
    btn_urgencia = InlineKeyboardButton("🚨 URGENCIA", url=f"https://wa.me/{numero_whatsapp}?text={msg_urgencia}")
    btn_vehiculos = InlineKeyboardButton("🚙 VEHICULOS", callback_data="menu_vehiculos")

    markup.add(btn_vehiculos, btn_ayuda)
    markup.add(btn_avisar, btn_urgencia)

    texto = (
        f"Hola, <b>{first_name}</b>\n\n"
        "💻 <b>[ PANEL DE COMANDOS ]</b>\n\n"
        "Bienvenido a este <b>BOT VEHICULAR</b> de uso exclusivo.\n\n"
        "<b>Selecciona una opción según la categoría que deseas explorar.</b>\n"
    )
    return texto, markup

@bot.message_handler(commands=['start', 'menu', 'cmds'])
def enviar_panel_comandos(message):
    texto, markup = generar_menu_principal(message.from_user.first_name)
    bot.send_message(message.chat.id, texto, parse_mode="HTML", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: True)
def responder_clicks_botones(call):
    if call.data == "menu_vehiculos":
        markup_vehiculos = InlineKeyboardMarkup()
        btn_regresar = InlineKeyboardButton("⬅️ Volver al Menú", callback_data="volver_principal")
        markup_vehiculos.add(btn_regresar)

        texto_vehiculos = (
            "📋 <b>[ CATEGORÍA ⇒ VEHÍCULOS ]</b>\n\n"
            "1️⃣ <b>PARTIDA SUNARP COMPLETA (PDF)</b>\n"
            "• Comando: /partida [placa]\n"
            "• Ejemplo: /partida CAJ270\n\n"
            "2️⃣ <b>CONSULTA PLACA (FRANCHESCO)</b>\n"
            "• Comando: /placa [placa]\n"
            "• Ejemplo: /placa CAJ270\n\n"
            "3️⃣ <b>BUSQUEDA TIVE EN BOTS</b>\n"
            "• Comando: /tive [placa]\n"
            "• Ejemplo: /tive CAJ270\n"
            "• Si nadie la encuentra, busca la partida automáticamente\n\n"
            "4️⃣ <b>BUSQUEDA BOLETAS INFORMATIVAS</b>\n"
            "• Comando: /boleta [placa]\n"
            "• Ejemplo: /boleta CAJ270\n\n"
            "5️⃣ <b>BUSQUEDA DENUNCIAS DEL VEHICULO</b>\n"
            "• Comando: /denuncias [placa]\n"
            "• Ejemplo: /denuncias CAJ270\n\n"
            "6️⃣ <b>BUSCA TODAS LAS PROPIEDADES POR DNI</b>\n"
            "• Comando: /propiedades [DNI]\n"
            "• Ejemplo: /propiedades 44556677\n\n"
            "7️⃣ <b>BUSCA EL DNI POR NOMBRE</b>\n"
            "• Comando: /nombre [NOMBRE Y APELLIDO]\n"
            "• Ejemplo: /nombre Cristian Condori Montoya\n\n"
            "8️⃣ <b>CONSULTA REQUERIMIENTO (RQ)</b>\n"
            "• Comando: /rq [placa]\n"
            "• Ejemplo: /rq CAJ270\n\n"
            "9️⃣ <b>INFORME COMPLETO DEL VEHICULO (PDF)</b>\n"
            "• Comando: /informe [placa]\n"
            "• Ejemplo: /informe CAJ270"
        )
        bot.edit_message_text(chat_id=call.message.chat.id, message_id=call.message.message_id, text=texto_vehiculos, parse_mode="HTML", reply_markup=markup_vehiculos)

    elif call.data == "volver_principal":
        bot.answer_callback_query(call.id)
        texto_menu, markup_menu = generar_menu_principal(call.from_user.first_name)
        bot.edit_message_text(
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            text=texto_menu,
            parse_mode="HTML",
            reply_markup=markup_menu
        )

    elif call.data.startswith("prov_"):
        partes = call.data.split("_")
        if len(partes) < 4: return

        prov_chat_id = int(partes[1])
        prov_msg_id = int(partes[2])
        boton_data_hex = partes[3]
        boton_data_bytes = bytes.fromhex(boton_data_hex)

        bot.answer_callback_query(call.id, text="⏳ Solicitando documento al proveedor...")

        if loop_principal:
            async def presionar_boton_remoto():
                try:
                    mensaje_remoto = await client.get_messages(prov_chat_id, ids=prov_msg_id)
                    if mensaje_remoto and mensaje_remoto.reply_markup:
                        for i, row in enumerate(mensaje_remoto.reply_markup.rows):
                            for j, button in enumerate(row.buttons):
                                if hasattr(button, 'data') and button.data == boton_data_bytes:
                                    print(f"⚡ Pulsando botón '{button.text}'...")
                                    await mensaje_remoto.click(i, j)
                                    return
                except Exception as e:
                    print(f"❌ Error al presionar botón proveedor: {e}")

            asyncio.run_coroutine_threadsafe(presionar_boton_remoto(), loop_principal)

def quitar_partida2_del_menu():
    """Telegram guarda la lista que aparece al escribir "/". Quita de ahí
    /partida2 y deja /partida, sin tocar los demás comandos."""
    try:
        actuales = bot.get_my_commands()
        if not any(c.command == "partida2" for c in actuales):
            return
        nuevos = [c for c in actuales if c.command != "partida2"]
        if not any(c.command == "partida" for c in nuevos):
            nuevos.append(BotCommand("partida", "Partida SUNARP completa (PDF)"))
        bot.set_my_commands(nuevos)
        print("📋 /partida2 eliminado de la lista de comandos de Telegram.")
    except Exception as e:
        print(f"⚠️ No se pudo actualizar la lista de comandos: {e}")

def arrancar_bot_padre():
    try:
        bot.remove_webhook()
    except Exception as e:
        print(f"⚠️ Aviso Webhook: {e}")

    quitar_partida2_del_menu()

    while True:
        try:
            print("🤖 Servidor Telebot iniciando polling...")
            bot.infinity_polling(timeout=60, long_polling_timeout=60, logger_level=50)
        except Exception as e:
            error_msg = str(e)
            if "Conflict" in error_msg or "409" in error_msg:
                print("⏳ Conflicto 409 detectado (reinicio previo). Reintentando en 8 segundos...")
                time.sleep(8)
            else:
                print(f"❌ Error en Telebot: {e}. Reiniciando en 5s...")
                time.sleep(5)

# --- CLIENTE ASÍNCRONO TELETHON ---
async def main():
    global loop_principal, control_operaciones
    global id_franchesco, id_friurus, id_ghostops, id_north_bot, id_xsdox
    loop_principal = asyncio.get_running_loop()

    await mapear_motores_por_id()

    @client.on(events.NewMessage())
    async def escuchador_global_mensajes(event):
        global chat_id_hugo, control_operaciones
        global id_franchesco, id_friurus, id_ghostops, id_north_bot, id_xsdox

        chat_actual_id = event.chat_id
        if not chat_id_hugo or not control_operaciones:
            return

        origen_texto = "DESCONOCIDO"
        if id_franchesco and chat_actual_id == id_franchesco: origen_texto = "FRANCHESCO"
        elif id_friurus and chat_actual_id == id_friurus: origen_texto = "FRIURUS DATA"
        elif id_ghostops and chat_actual_id == id_ghostops: origen_texto = "DF VIP"
        elif id_north_bot and chat_actual_id == id_north_bot: origen_texto = "NORTH DATA"
        elif id_xsdox and chat_actual_id == id_xsdox: origen_texto = "XS DOX VIP"

        if origen_texto == "DESCONOCIDO": return

        op_encontrada = None
        placa_detectada = None
        texto_a_buscar = ""

        if event.message.text:
            texto_a_buscar = normalizar_unicode(event.message.text).upper()
        if event.message.media and event.message.document:
            for attr in event.message.document.attributes:
                if hasattr(attr, 'file_name') and attr.file_name:
                    texto_a_buscar += " " + attr.file_name.upper()

        # ¿Es la respuesta directa al /plat que se envió a Friurus?
        es_pla_friurus = False
        id_respondido = event.message.reply_to_msg_id
        if origen_texto == "FRIURUS DATA" and id_respondido:
            for clave, op_data in list(control_operaciones.items()):
                if op_data.get("friurus_pla_id") == id_respondido:
                    op_encontrada = clave
                    placa_detectada = op_data["placa"]
                    es_pla_friurus = True
                    break

        # ¿Es la respuesta directa a un comando que envió este bot?
        if id_respondido and not op_encontrada:
            for clave, op_data in list(control_operaciones.items()):
                if id_respondido in op_data.get("ids_enviados", {}).get(origen_texto, ()):
                    op_encontrada = clave
                    placa_detectada = op_data["placa"]
                    break

        # ¿Es parte de un grupo de archivos (álbum) ya reconocido?
        id_album = event.message.grouped_id
        if id_album and not op_encontrada:
            for clave, op_data in list(control_operaciones.items()):
                if (origen_texto, id_album) in op_data.get("albumes", ()):
                    op_encontrada = clave
                    placa_detectada = op_data["placa"]
                    break

        for clave, op_data in list(control_operaciones.items()):
            if op_encontrada: break
            if op_data["placa"] in texto_a_buscar.replace("-", "").replace("_", "").replace(" ", "").replace("|", ""):
                if origen_texto in op_data["motores"]:
                    op_encontrada = clave
                    placa_detectada = op_data["placa"]
                    break

        if not op_encontrada:
            for clave, op_data in list(control_operaciones.items()):
                if origen_texto in op_data["motores"] and not op_data["motores"][origen_texto]:
                    # En /rq no se aceptan respuestas dirigidas a otra persona del grupo
                    if op_data["origen"] == "RQ" and id_respondido:
                        continue

                    if op_data["origen"] == "NOMBRE":
                        if texto_a_buscar.strip().startswith("/"):
                            continue
                        palabras_validas_nombre = ["DNI", "NOMBRES", "APELLIDOS", "RESULTADOS", "NO SE ENCONTRÓ", "NO SE ENCONTRO", "ERROR", "NO EXISTE", "ANTI-SPAM"]
                        if any(palabra in texto_a_buscar for palabra in palabras_validas_nombre):
                            op_encontrada = clave
                            placa_detectada = op_data["placa"]
                            break
                        else:
                            continue

                    if origen_texto in ["NORTH DATA", "XS DOX VIP"]:
                        if op_data["origen"] in ["TIVE", "BOLETA", "RQ"]:
                            op_encontrada = clave
                            placa_detectada = op_data["placa"]
                            break
                    elif origen_texto == "DF VIP":
                        if op_data["origen"] in ["PARTIDA", "PARTIDAV", "PARTIDADNI"]:
                            if "MEXES" in texto_a_buscar or "PARTIDA" in texto_a_buscar:
                                op_encontrada = clave
                                placa_detectada = op_data["placa"]
                                break
                    elif origen_texto in MOTORES_TIPO_FRANCHESCO:
                        palabras_validas_franchesco = ["MEXES", "HUGO", "BOLETA", "TIVE", "INFORMATIVA", "PROCESADO", "REGISTRO", "NO SE ENCONTRÓ", "NO SE ENCONTRO", "ERROR", "NO EXISTE", "SIN RESULTADOS"]
                        if any(palabra in texto_a_buscar for palabra in palabras_validas_franchesco):
                            op_encontrada = clave
                            placa_detectada = op_data["placa"]
                            break

        if not op_encontrada:
            if event.message.media:
                print(f"ℹ️ [{origen_texto}] Imagen/archivo ignorado: no menciona la placa ni responde a una consulta.")
            return

        op_actual = control_operaciones.get(op_encontrada)
        if op_actual and id_album:
            op_actual.setdefault("albumes", set()).add((origen_texto, id_album))

        # Datos de /plat en Friurus (durante /tive)
        documento = event.message.document
        es_pdf = documento and not (documento.mime_type or "").startswith(("video/", "image/"))
        if origen_texto == "FRIURUS DATA" and op_actual and op_actual["origen"] == "TIVE" and not es_pdf:
            texto_plano = texto_a_buscar.replace("-", "").replace("_", "").replace(" ", "").replace("|", "")
            propios = op_actual.get("ids_enviados", {}).get("FRIURUS DATA", ())
            if not es_pla_friurus and not op_actual["motores"]["FRIURUS PLA"]:
                # Si Friurus no responde citando, se reconoce por el contenido. Con
                # /tive ya enviado, un "no se encontró" o anti-spam es de /tive.
                es_pla_friurus = (id_respondido not in propios and not event.message.reply_markup
                                  and "TIVE" not in texto_a_buscar
                                  and (not id_respondido or op_actual["placa"] in texto_plano)
                                  and (not op_actual.get("friurus_tive_id")
                                       or not any(p in texto_a_buscar for p in PALABRAS_SIN_TIVE + ["ANTI-SPAM"])
                                       or filtrar_campos_plat(texto_a_buscar)[1] > 0))
            if es_pla_friurus:
                procesar_plat_friurus(op_encontrada, op_actual, event.message.message)
                return

        # Friurus dice que no hay TIVE: primero se prueba /tiv y solo si
        # tampoco encuentra se avisa. Los PDF y los mensajes con botones siguen abajo.
        if (origen_texto == "FRIURUS DATA" and op_actual and op_actual["origen"] == "TIVE"
                and not es_pdf and not event.message.reply_markup
                and not texto_a_buscar.strip().startswith("/") and "ANTI-SPAM" not in texto_a_buscar
                and any(p in texto_a_buscar for p in PALABRAS_SIN_TIVE)):
            if id_respondido and id_respondido not in propios and op_actual["placa"] not in texto_plano:
                return  # le responde a otra persona del grupo
            if not op_actual.get("friurus_tive_id"):
                return  # /tive aún no se envía: habla de /plat
            elif not op_actual.get("friurus_reintento"):
                op_actual["friurus_reintento"] = True
                asyncio.run_coroutine_threadsafe(reintentar_friurus_tiv(op_encontrada, op_actual), loop_principal)
                return
            elif not op_actual.get("friurus_tiv_id") or id_respondido == op_actual["friurus_tive_id"]:
                return  # aviso repetido de /tive
            else:
                if not op_actual["motores"]["FRIURUS DATA"]:
                    registrar_sin_tive(op_encontrada, origen_texto)
                return

        # Respuestas de /rq: el PDF sigue abajo; lo demás se resuelve aquí
        if op_actual and op_actual["origen"] == "RQ":
            documento = event.message.document
            if not documento or (documento.mime_type or "").startswith(("video/", "image/")):
                procesar_respuesta_rq(op_encontrada, origen_texto, event.message.message)
                return

        # Las únicas imágenes que se reenvían son las de /placa. De las demás solo se aprovecha su texto. Incluye las
        # imágenes y animaciones enviadas como archivo, que no son PDF.
        documento = event.message.document
        tipo_archivo = (documento.mime_type or "") if documento else ""
        es_video = tipo_archivo.startswith("video/") or tipo_archivo == "application/x-tgsticker"
        es_imagen = bool(event.message.photo) or tipo_archivo.startswith("image/")
        origen_op = op_actual["origen"]
        solo_texto = es_video or (es_imagen and (origen_op == "NOMBRE" or (origen_texto == "XS DOX VIP" and origen_op != "PLACA")))

        # Entrega de Documentos (PDF)
        if event.message.media and documento and not es_imagen and not es_video:
            nombre_original = "documento.pdf"
            for attr in event.message.document.attributes:
                if hasattr(attr, 'file_name') and attr.file_name:
                    nombre_original = attr.file_name
                    break

            if op_actual["origen"] == "DENUNCIAS":
                nombre_original = nombre_como_reporte(nombre_original)

            pdf_recibido_por_operacion[op_encontrada] = True
            docs = op_actual.setdefault("docs", {})
            docs[origen_texto] = docs.get(origen_texto, 0) + 1

            tipo_identificador = "👤 DNI" if op_actual["origen"] == "PARTIDADNI" else "🏁 Placa/Partida"
            caption_personalizado = f"📄 <b>Resultado ({origen_texto}):</b>\n{tipo_identificador}: <code>{placa_detectada}</code>"
            chat_destino = op_actual.get("chat_id", chat_id_hugo)

            # Carpeta propia por archivo: varios PDF pueden llamarse igual
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as carpeta:
                for intento in range(3):
                    try:
                        ruta = await event.message.download_media(file=os.path.join(carpeta, os.path.basename(nombre_original)))
                        with open(ruta, 'rb') as doc:
                            bot.send_document(chat_destino, doc, caption=caption_personalizado, parse_mode="HTML")
                        break
                    except Exception as e:
                        print(f"❌ Error al entregar {nombre_original} (intento {intento + 1}): {e}")
                        if intento < 2:
                            await asyncio.sleep(4)
                else:
                    bot.send_message(chat_destino, f"⚠️ {origen_texto} envió un PDF de {placa_detectada}, pero no pude reenviarlo. Revísalo en su grupo.")

            if op_actual["origen"] == "DENUNCIAS":
                asyncio.run_coroutine_threadsafe(cerrar_motor_tras_pdf(op_encontrada, op_actual, origen_texto), loop_principal)
            elif control_operaciones.get(op_encontrada) is op_actual:
                verificar_y_marcar_respuesta(op_encontrada, origen_texto)
            return

        # Entrega de Fotos
        elif event.message.media and es_imagen and not solo_texto and origen_texto in ["FRANCHESCO", "FRIURUS DATA", "NORTH DATA", "XS DOX VIP"]:
            comando_origen = control_operaciones[op_encontrada]["origen"]
            caption_proveedor = event.message.message if event.message.message else ""

            caption_normalizada = normalizar_unicode(caption_proveedor).upper()

            palabras_carga_imagen = ["CONSULTANDO PLACA", "POR FAVOR ESPERA", "ESTAMOS PROCESANDO", "UN MOMENTO PORFAVOR", "UN MOMENTO POR FAVOR", "PROCESANDO TU SOLICITUD"]
            if any(carga in caption_normalizada for carga in palabras_carga_imagen):
                return

            if origen_texto == "NORTH DATA" and comando_origen in ["RQ", "BOLETA"]:
                palabras_error_np = ["SIN RESULTADOS", "NO SE HAN ENCONTRADO DATOS", "NOT FOUND DATA", "NO SE ENCONTRÓ", "NO SE ENCONTRO", "NO SE HALLARON", "ERROR", "NO EXISTE", "NO CUENTA CON TIVE"]
                if any(err in caption_normalizada for err in palabras_error_np):
                    msg_carga = control_operaciones[op_encontrada].get("msg_carga")
                    if msg_carga:
                        try: bot.delete_message(msg_carga.chat.id, msg_carga.message_id)
                        except Exception: pass

                    reporte_np = caption_proveedor.strip() or "⚠️ Sin resultados."
                    bot.send_message(chat_id_hugo, f"📢 <b>Respuesta de [{origen_texto}]:</b>\n🏁 Placa/Partida: <code>{placa_detectada}</code>\n\n{reporte_np}", parse_mode="HTML")
                    verificar_y_marcar_respuesta(op_encontrada, origen_texto)
                return

            if comando_origen == "TIVE" and any(err in caption_normalizada for err in PALABRAS_SIN_TIVE):
                registrar_sin_tive(op_encontrada, origen_texto)
                return

            # Otras fotos durante /tive (ej. "cargando") no cierran la parte
            # del proveedor: su PDF todavía puede estar por llegar.
            if comando_origen == "TIVE" and origen_texto in ["NORTH DATA"] + MOTORES_TIPO_FRANCHESCO:
                return

            if origen_texto in MOTORES_TIPO_FRANCHESCO and comando_origen in ["BOLETA", "DENUNCIAS", "PARTIDADNI"]:
                # Solo una foto de "no se encontró" cierra su parte; las demás
                # (ej. "cargando") no, porque sus PDF pueden estar por llegar.
                if any(err in caption_normalizada for err in PALABRAS_SIN_TIVE):
                    bot.send_message(chat_id_hugo, f"📢 <b>Respuesta de [{origen_texto}]:</b>\n🏁 Placa/Partida: <code>{placa_detectada}</code>\n\n❌ No se encontró información.", parse_mode="HTML")
                    if origen_texto not in op_actual.get("docs", {}):
                        verificar_y_marcar_respuesta(op_encontrada, origen_texto)
                return

            ruta_img = await event.message.download_media(file=f"{placa_detectada}.jpg")
            try:
                msg_carga = control_operaciones[op_encontrada].get("msg_carga")
                if msg_carga:
                    try: bot.delete_message(msg_carga.chat.id, msg_carga.message_id)
                    except Exception: pass

                with open(ruta_img, 'rb') as foto_enviar:
                    bot.send_photo(chat_id_hugo, foto_enviar)
            except Exception as e:
                print(f"❌ Error al enviar foto: {e}")

            verificar_y_marcar_respuesta(op_encontrada, origen_texto)
            if os.path.exists(ruta_img):
                try: os.remove(ruta_img)
                except Exception: pass
            return

        # Entrega de Texto
        elif event.message.text:
            texto_grupo = normalizar_unicode(event.message.text).upper()
            motor_respuesta = origen_texto

            if texto_grupo.startswith(('/TIVE', '/TIV', '/PLA', '/PARTI', '/BOI', '/BOL', '/DENPLA', '/DENP', '/DENUNV', '/PROP', '/RQ')) and len(texto_grupo) < 15 and "NO SE" not in texto_grupo:
                return

            if texto_grupo.strip() == "CMDS" or (texto_grupo.startswith('/') and len(texto_grupo) < 7):
                return

            if origen_texto in MOTORES_TIPO_FRANCHESCO and "ANTI-SPAM ACTIVADO" in texto_grupo:
                bot.send_message(chat_id_hugo, f"⏳ <b>Alerta [{origen_texto}]:</b>\n\n⚠️ Anti-Spam activo en este proveedor. Espera unos segundos.", parse_mode="HTML")
                verificar_y_marcar_respuesta(op_encontrada, motor_respuesta)
                return

            palabras_carga = ["BUSCANDO", "PROCESANDO", "ESPERE", "CONSULTANDO", "RECIBIDO", "UN MOMENTO", "BUSQUEDA ACTIVADA", "SOLICITUD RECIBIDA", "CRÉDITOS RESTANTES", "OBTENIENDO LA TIVE", "OBTENIENDO"]
            if any(carga in texto_grupo for carga in palabras_carga):
                return

            comando_origen = control_operaciones[op_encontrada]["origen"]

            if origen_texto in MOTORES_TIPO_FRANCHESCO:
                if any(err in texto_grupo for err in ["NO SE ENCONTRÓ", "NO SE ENCONTRO", "ERROR"]):
                    if comando_origen in ["PLACA", "DENUNCIAS"]:
                        msg_carga = control_operaciones[op_encontrada].get("msg_carga")
                        if msg_carga:
                            try: bot.delete_message(msg_carga.chat.id, msg_carga.message_id)
                            except Exception: pass

                    bot.send_message(chat_id_hugo, f"📢 <b>Respuesta de [{origen_texto}]:</b>\n🏁 Placa/Partida: <code>{placa_detectada}</code>\n\n❌ No se encontró información.", parse_mode="HTML")
                    if motor_respuesta in op_actual.get("docs", {}):
                        return  # ya mandó algún PDF: se cierra solo cuando deje de enviar
                    verificar_y_marcar_respuesta(op_encontrada, motor_respuesta)
                    return

            if origen_texto == "DF VIP":
                es_error_df = any(err in texto_grupo for err in ["NO SE ENCONTRÓ", "NO SE ENCONTRO", "ERROR", "NO EXISTE"])
                if es_error_df:
                    if comando_origen == "TIVE":
                        bot.send_message(chat_id_hugo, f"⚠️ <b>Aviso [DF VIP]:</b>\n🏁 Placa: <code>{placa_detectada}</code>\n\n❌ TIVE no encontrada. Consultando Partida en 15s...", parse_mode="HTML")

                        async def ejecutar_respaldo_partida(id_grupo, placa, clave_op):
                            await asyncio.sleep(15)
                            global control_operaciones
                            if clave_op in control_operaciones:
                                control_operaciones[clave_op]["origen"] = "PARTIDAV"
                                await client.send_message(id_grupo, f"/partidav {placa}")

                        asyncio.run_coroutine_threadsafe(ejecutar_respaldo_partida(id_ghostops, placa_detectada, op_encontrada), loop_principal)
                        return

                    if comando_origen in ["PARTIDAV", "DENUNCIAS", "PARTIDADNI"]:
                        msg_carga = control_operaciones[op_encontrada].get("msg_carga")
                        if msg_carga:
                            try: bot.delete_message(msg_carga.chat.id, msg_carga.message_id)
                            except Exception: pass

                    bot.send_message(chat_id_hugo, f"⚠️ <b>Resultado [{origen_texto}]:</b>\n🏁 Placa: <code>{placa_detectada}</code>\n\n❌ Sin registros disponibles.", parse_mode="HTML")
                    verificar_y_marcar_respuesta(op_encontrada, origen_texto)
                    return

                elif comando_origen == "PARTIDAV":
                    if "MEXES" not in texto_grupo and "PARTIDA" not in texto_grupo:
                        return

            if origen_texto == "NORTH DATA":
                if comando_origen == "TIVE":
                    if any(err in texto_grupo for err in PALABRAS_SIN_TIVE):
                        registrar_sin_tive(op_encontrada, origen_texto)
                    return

                es_error_north = any(err in texto_grupo for err in ["NO SE HAN ENCONTRADO DATOS", "NOT FOUND DATA", "NO SE ENCONTRÓ", "NO SE ENCONTRO", "NO SE HALLARON", "SIN RESULTADOS", "ERROR", "NO EXISTE", "NO CUENTA CON TIVE"])
                if es_error_north:
                    texto_original = normalizar_unicode(event.message.text)
                    reporte_recortado = "⚠️ Sin resultados o no cuenta con TIVE."
                    if "NO CUENTA CON TIVE" in texto_original.upper():
                        for linea in texto_original.split('\n'):
                            if "NO CUENTA CON TIVE" in linea.upper():
                                reporte_recortado = linea.strip()
                                break
                    else:
                        lineas = [l for l in texto_original.split('\n') if "CONSULTADO POR" not in l.upper() and "CREDITOS" not in l.upper()]
                        reporte_recortado = "\n".join(lineas).strip() or texto_original.strip()

                    bot.send_message(chat_id_hugo, f"📢 <b>Respuesta de [{origen_texto}]:</b>\n🏁 Placa/Partida: <code>{placa_detectada}</code>\n\n{reporte_recortado}", parse_mode="HTML")

                    verificar_y_marcar_respuesta(op_encontrada, origen_texto)
                    return

                elif comando_origen == "PLACA":
                    texto_original = normalizar_unicode(event.message.text)
                    lineas_limpias = [l for l in texto_original.split('\n') if "CONSULTADO POR" not in l.upper() and "CREDITOS" not in l.upper()]
                    reporte_recortado = "\n".join(lineas_limpias).strip() or texto_original.strip()

                    msg_carga = control_operaciones[op_encontrada].get("msg_carga")
                    if msg_carga:
                        try: bot.delete_message(msg_carga.chat.id, msg_carga.message_id)
                        except Exception: pass

                    bot.send_message(chat_id_hugo, f"📢 <b>Respuesta de [{origen_texto}]:</b>\n🏁 Placa: <code>{placa_detectada}</code>\n\n{reporte_recortado}", parse_mode="HTML")
                    verificar_y_marcar_respuesta(op_encontrada, origen_texto)
                    return
                else:
                    return

            if origen_texto == "XS DOX VIP":
                es_error_xsdox = any(err in texto_grupo for err in ["NO SE ENCONTRÓ", "NO SE ENCONTRO", "SIN RESULTADOS", "ERROR", "NO EXISTE"])
                if comando_origen == "TIVE" and any(err in texto_grupo for err in PALABRAS_SIN_TIVE):
                    es_error_xsdox = True
                msg_carga = control_operaciones[op_encontrada].get("msg_carga")

                if es_error_xsdox:
                    if msg_carga:
                        try: bot.delete_message(msg_carga.chat.id, msg_carga.message_id)
                        except Exception: pass
                    bot.send_message(chat_id_hugo, f"📢 <b>Respuesta de [{origen_texto}]:</b>\n🏁 Placa/Partida: <code>{placa_detectada}</code>\n\n❌ No se encontró información.", parse_mode="HTML")
                    verificar_y_marcar_respuesta(op_encontrada, origen_texto)
                    return

                texto_original = normalizar_unicode(event.message.text)
                campos_filtrados = filtrar_campos_xsdox(texto_original)
                if not campos_filtrados:
                    return

                control_operaciones[op_encontrada]["hubo_respuesta"] = True
                if msg_carga:
                    try: bot.delete_message(msg_carga.chat.id, msg_carga.message_id)
                    except Exception: pass

                bot.send_message(chat_id_hugo, f"📢 <b>Respuesta de [{origen_texto}]:</b>\n🏁 Placa/Partida: <code>{placa_detectada}</code>\n\n{campos_filtrados}", parse_mode="HTML")
                if comando_origen != "TIVE":
                    verificar_y_marcar_respuesta(op_encontrada, origen_texto)
                return

            texto_original = normalizar_unicode(event.message.text)
            lineas_limpias = []
            for linea in texto_original.split('\n'):
                if "CONSULTADO POR" in linea.upper() or "CREDITOS" in linea.upper(): break
                linea_procesada = linea.replace("`", "").replace("**", "").replace("__", "").replace("*", "").replace("[", "").replace("]", "")
                linea_procesada = re.sub(r'(=&gt;|&gt;|⇒|=>|->|➾)', ':', linea_procesada)
                lineas_limpias.append(linea_procesada)

            reporte_recortado = "\n".join(lineas_limpias).strip() or texto_original.strip()

            try:
                markup_botones = None
                if event.message.reply_markup and hasattr(event.message.reply_markup, 'rows'):
                    markup_botones = InlineKeyboardMarkup()
                    for row in event.message.reply_markup.rows:
                        fila_botones = []
                        for button in row.buttons:
                            if hasattr(button, 'data'):
                                boton_data_hex = button.data.hex()
                                callback_compuesto = f"prov_{chat_actual_id}_{event.message.id}_{boton_data_hex}"
                                if len(callback_compuesto) <= 64:
                                    fila_botones.append(InlineKeyboardButton(text=button.text, callback_data=callback_compuesto))
                        if fila_botones:
                            # Un botón para pedir el documento cuenta como respuesta útil
                            control_operaciones[op_encontrada]["hubo_respuesta"] = True
                            if comando_origen == "TIVE":
                                control_operaciones[op_encontrada]["con_botones"].add(origen_texto)
                            markup_botones.add(*fila_botones)

                mensaje_html = f"📢 <b>Respuesta de [{origen_texto}]:</b>\n🏁 Placa/Partida: <code>{placa_detectada}</code>\n\n{reporte_recortado}"
                bot.send_message(chat_id_hugo, mensaje_html, parse_mode="HTML", reply_markup=markup_botones)
            except Exception as e:
                print(f"⚠️ Respaldo por excepción de formato: {e}")
                bot.send_message(chat_id_hugo, f"📢 Respuesta de [{origen_texto}]:\n🏁 Placa/Partida: {placa_detectada}\n\n{texto_original}")

            # Si ofreció botones en /tive, se sigue esperando el PDF que se pida
            op_final = control_operaciones.get(op_encontrada)
            if op_final and motor_respuesta in op_final.get("con_botones", ()):
                return
            # En estos comandos el resultado son PDF: un texto no cierra la parte
            if comando_origen in ["BOLETA", "DENUNCIAS", "PARTIDADNI"]:
                return
            verificar_y_marcar_respuesta(op_encontrada, motor_respuesta)

    # Friurus puede editar su mensaje de "cargando" para poner ahí los datos
    @client.on(events.MessageEdited())
    async def escuchador_ediciones_plat(event):
        if not id_friurus or event.chat_id != id_friurus or not event.message.reply_to_msg_id:
            return
        for clave, op_data in list(control_operaciones.items()):
            if op_data.get("friurus_pla_id") == event.message.reply_to_msg_id:
                procesar_plat_friurus(clave, op_data, event.message.message)
                return

    print("🚀 Sistema multimotor iniciado y en escucha.")
    await client.run_until_disconnected()

if __name__ == '__main__':
    threading.Thread(target=arrancar_bot_padre, daemon=True).start()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(main())
    except KeyboardInterrupt:
        print("Bot detenido por el usuario.")
    finally:
        loop.close()
