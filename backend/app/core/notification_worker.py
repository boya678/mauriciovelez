"""
Worker de notificaciones WhatsApp.
Ejecuta en un thread daemon — arranca desde main.py lifespan.

- Consume notifications:queue con BLPOP (blocking, timeout 2s).
- Rate limit: time.sleep(0.05) entre envíos (~20 msg/s).
- 1 reintento por mensaje antes de moverlo a notifications:dead.
- OTP NO pasa por aquí (es síncrona en auth.py).
"""
import json
import logging
import threading
import time
from datetime import date, datetime, timezone

import httpx
import redis

from app.core.config import settings
from app.database import _SessionChat
from app.services.chat_activity_logger import registrar_notificacion_whatsapp
from app.services.notification_queue import DEAD_KEY, QUEUE_KEY, _get_redis

logger = logging.getLogger(__name__)

_stop_event = threading.Event()


# ── Funciones de envío ────────────────────────────────────────────────────────

def _wa_headers() -> dict:
    return {
        "Authorization": f"Bearer {settings.WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }


def _wa_url() -> str:
    return f"https://graph.facebook.com/v25.0/{settings.WHATSAPP_PHONE_ID}/messages"


def _send_template(numero_dest: str, template: str, components: list) -> str | None:
    """Envía la plantilla y retorna el message id que asigna Meta (o None)."""
    body = {
        "messaging_product": "whatsapp",
        "to": numero_dest,
        "type": "template",
        "template": {
            "name": template,
            "language": {"code": "es_CO"},
            "components": components,
        },
    }
    resp = httpx.post(_wa_url(), json=body, headers=_wa_headers(), timeout=10)
    if resp.status_code >= 400:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        return resp.json()["messages"][0]["id"]
    except (KeyError, IndexError, ValueError):
        return None


def _send_text(numero_dest: str, texto: str) -> str | None:
    """Mensaje de texto libre (solo válido dentro de la ventana de 24 h)."""
    body = {
        "messaging_product": "whatsapp",
        "to": numero_dest,
        "type": "text",
        "text": {"body": texto},
    }
    resp = httpx.post(_wa_url(), json=body, headers=_wa_headers(), timeout=10)
    if resp.status_code >= 400:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        return resp.json()["messages"][0]["id"]
    except (KeyError, IndexError, ValueError):
        return None


def _send_text_o_plantilla(numero_dest: str, texto: str, template: str, components: list) -> str | None:
    """Texto libre dentro de la ventana de 24 h; si Meta la da por cerrada (131047), usa la plantilla."""
    body = {
        "messaging_product": "whatsapp",
        "to": numero_dest,
        "type": "text",
        "text": {"body": texto},
    }
    resp = httpx.post(_wa_url(), json=body, headers=_wa_headers(), timeout=10)
    if resp.status_code < 400:
        try:
            return resp.json()["messages"][0]["id"]
        except (KeyError, IndexError, ValueError):
            return None
    if "131047" not in resp.text:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
    if not template:
        logger.warning("Ventana de 24 h cerrada y sin plantilla configurada para %s", numero_dest)
        return None
    return _send_template(numero_dest, template, components)


def _log_chat(numero_dest: str, content: str, external_id: str | None) -> None:
    """Deja constancia en chatsystem de la notificación enviada (best-effort)."""
    if _SessionChat is None:
        return
    chat_db = _SessionChat()
    try:
        registrar_notificacion_whatsapp(chat_db, numero_dest, content, external_id)
    finally:
        chat_db.close()


def _dispatch(type: str, celular: str, params: dict) -> None:
    """Despacha el mensaje según su tipo."""
    numero_dest = celular.lstrip("+")

    if type == "nuevo_numero_vip":
        numero = params["numero"]
        metodo = numero[:-3] + numero[-3:][::-1] if len(numero) >= 3 else numero[::-1]
        param_numero = f"{numero} y con el metodo {metodo}"
        valid_until = params["valid_until"]  # str ISO desde la queue
        msg_id = _send_template(numero_dest, settings.WHATSAPP_TEMPLATE_NOTIFICACION_NUMERO_VIP, [
            {"type": "body", "parameters": [
                {"type": "text", "text": param_numero},
                {"type": "text", "text": date.fromisoformat(valid_until).strftime("%d/%m/%Y")},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] Nuevo número VIP asignado: {numero} (vigente hasta {valid_until})", msg_id)

    elif type == "nuevo_numero_free":
        numero = params["numero"]
        metodo = numero[:-3] + numero[-3:][::-1] if len(numero) >= 3 else numero[::-1]
        param_numero = f"{numero} y con el metodo {metodo}"
        valid_until = params["valid_until"]
        msg_id = _send_template(numero_dest, settings.WHATSAPP_TEMPLATE_NOTIFICACION_NUMERO_FREE, [
            {"type": "body", "parameters": [
                {"type": "text", "text": param_numero},
                {"type": "text", "text": date.fromisoformat(valid_until).strftime("%d/%m/%Y")},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] Nuevo número gratuito asignado: {numero} (vigente hasta {valid_until})", msg_id)

    elif type == "ganador_vip":
        numero = params["numero"]
        devuelto = numero[:-3] + numero[-3:][::-1] if len(numero) >= 3 else numero
        msg_id = _send_template(numero_dest, settings.WHATSAPP_TEMPLATE_GANADOR_VIP, [
            {"type": "body", "parameters": [
                {"type": "text", "text": f"{numero} {devuelto}"},
                {"type": "text", "text": f"{params['loteria']} {params['resultado_num']}"},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] ¡Ganador VIP! Número {numero}, lotería {params['loteria']}, resultado {params['resultado_num']}", msg_id)

    elif type == "ganador_free":
        numero = params["numero"]
        devuelto = numero[:-3] + numero[-3:][::-1] if len(numero) >= 3 else numero
        msg_id = _send_template(numero_dest, settings.WHATSAPP_TEMPLATE_GANADOR_FREE, [
            {"type": "body", "parameters": [
                {"type": "text", "text": f"{numero} {devuelto}"},
                {"type": "text", "text": f"{params['loteria']} {params['resultado_num']}"},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] ¡Ganador gratuito! Número {numero}, lotería {params['loteria']}, resultado {params['resultado_num']}", msg_id)

    elif type == "ganador_relampago":
        numero = params["numero"]
        devuelto = numero[:-3] + numero[-3:][::-1] if len(numero) >= 3 else numero
        msg_id = _send_template(numero_dest, settings.WHATSAPP_TEMPLATE_GANADOR_RELAMPAGO, [
            {"type": "body", "parameters": [
                {"type": "text", "text": f"{numero} {devuelto}"},
                {"type": "text", "text": f"{params['loteria']} {params['resultado_num']}"},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] ¡Ganador relámpago! Número {numero}, lotería {params['loteria']}, resultado {params['resultado_num']}", msg_id)

    elif type == "notificar_numero_rifa":
        numero = str(params["numero"])
        descripcion = str(params["descripcion"])
        msg_id = _send_template(numero_dest, settings.WHATSAPP_TEMPLATE_NOTIFICACION_NUMERO_RIFA, [
            {"type": "body", "parameters": [
                {"type": "text", "text": numero},
                {"type": "text", "text": descripcion},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] Número de rifa asignado: {numero} ({descripcion})", msg_id)

    elif type == "recordatorio_vencimiento":
        msg_id = _send_template(numero_dest, settings.WHATSAPP_VENCIMIENTO_VIP, [])
        _log_chat(numero_dest, "[Notificación WhatsApp] Recordatorio de vencimiento de suscripción VIP", msg_id)

    elif type == "codigo_cliente":
        codigo = params["codigo_vip"]
        etiqueta = "código de embajador" if params.get("tipo_cliente") == 3 else "código VIP"
        msg_id = _send_template(numero_dest, settings.WHATSAPP_TEMPLATE_CODIGO, [
            {"type": "body", "parameters": [
                {"type": "text", "text": f"tu {etiqueta} es {codigo}"},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] Código de cliente asignado: {codigo}", msg_id)

    elif type == "contacto_transacciones":
        if not settings.WHATSAPP_CONTACTO_TRANSACCIONES:
            logger.warning("WHATSAPP_CONTACTO_TRANSACCIONES no configurado")
            return
        texto = params["texto"]
        msg_id = _send_template(numero_dest, settings.WHATSAPP_CONTACTO_TRANSACCIONES, [
            {"type": "body", "parameters": [
                {"type": "text", "text": texto},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] Mensaje sobre transacción: {texto}", msg_id)

    elif type == "notificar_renovacion":
        if not settings.WHATSAPP_NOTIFICAR_RENOVACION:
            return
        fecha_fin = params.get("fecha_fin", "")
        msg_id = _send_template(numero_dest, settings.WHATSAPP_NOTIFICAR_RENOVACION, [
            {"type": "body", "parameters": [
                {"type": "text", "text": fecha_fin},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] Renovación VIP confirmada, vence {fecha_fin}", msg_id)

    elif type == "notificar_relampago":
        if not settings.WHATSAPP_NOTIFICAR_RELAMPAGO:
            logger.warning("WHATSAPP_NOTIFICAR_RELAMPAGO no configurado")
            return
        texto = str(params.get("texto", "Notificacion relampago"))
        msg_id = _send_template(numero_dest, settings.WHATSAPP_NOTIFICAR_RELAMPAGO, [
            {"type": "body", "parameters": [
                {"type": "text", "text": texto},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] Número relámpago: {texto}", msg_id)

    elif type == "notificar_relampago_personalizado":
        if not settings.WHATSAPP_NOTIFICAR_PERSONALIZADO:
            logger.warning("WHATSAPP_NOTIFICAR_PERSONALIZADO no configurado")
            return
        texto = str(params.get("texto", "Notificacion relampago"))
        msg_id = _send_template(numero_dest, settings.WHATSAPP_NOTIFICAR_PERSONALIZADO, [
            {"type": "body", "parameters": [
                {"type": "text", "text": texto},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] Número relámpago personalizado: {texto}", msg_id)

    elif type == "notificar_tabla_numerologica":
        if not settings.WHATSAPP_TEMPLATE_NOTIFICACION_ULTIMO_CLICO:
            logger.warning("WHATSAPP_TEMPLATE_NOTIFICACION_ULTIMO_CLICO no configurado")
            return
        msg_id = _send_template(numero_dest, settings.WHATSAPP_TEMPLATE_NOTIFICACION_ULTIMO_CLICO, [
            {"type": "header", "parameters": [
                {"type": "image", "image": {"link": params["url"]}},
            ]},
        ])
        _log_chat(numero_dest, "[Notificación WhatsApp] Tabla numerológica (foto) enviada", msg_id)

    elif type == "rifa_enumerada_pagada":
        if not settings.WHATSAPP_TEMPLATE_NOTIFICACION_RIFA_ENUMERADA_PAGADA:
            logger.warning("WHATSAPP_TEMPLATE_NOTIFICACION_RIFA_ENUMERADA_PAGADA no configurado")
            return
        numeros = str(params["numeros"])
        msg_id = _send_template(numero_dest, settings.WHATSAPP_TEMPLATE_NOTIFICACION_RIFA_ENUMERADA_PAGADA, [
            {"type": "body", "parameters": [
                {"type": "text", "text": numeros},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] Pago registrado para las boletas {numeros}", msg_id)

    elif type == "rifa_enumerada_retirada":
        if not settings.WHATSAPP_TEMPLATE_NOTIFICACION_RIFA_ENUMERADA_RETIRADA:
            logger.warning("WHATSAPP_TEMPLATE_NOTIFICACION_RIFA_ENUMERADA_RETIRADA no configurado")
            return
        numeros = str(params["numeros"])
        msg_id = _send_template(numero_dest, settings.WHATSAPP_TEMPLATE_NOTIFICACION_RIFA_ENUMERADA_RETIRADA, [
            {"type": "body", "parameters": [
                {"type": "text", "text": numeros},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] Boletas retiradas: {numeros}", msg_id)

    elif type == "vip_masivo_gratis":
        if not settings.WHATSAPP_TEMPLATE_NOTIFICACION_VIP_MASIVO:
            logger.warning("WHATSAPP_TEMPLATE_NOTIFICACION_VIP_MASIVO no configurado")
            return
        dias = str(params["dias"])
        msg_id = _send_template(numero_dest, settings.WHATSAPP_TEMPLATE_NOTIFICACION_VIP_MASIVO, [
            {"type": "header", "parameters": [
                {"type": "video", "video": {"link": settings.WHATSAPP_VIP_MASIVO_VIDEO_URL}},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] Suscripción VIP gratuita por {dias} días", msg_id)

    elif type == "vip_bienvenida":
        msg_id = _send_text(numero_dest, "Excelente decisión Victorioso, bienvenido a los miembros VIP")
        _log_chat(numero_dest, "[Notificación WhatsApp] Bienvenida a miembros VIP", msg_id)

    elif type == "vip_ya_activo":
        msg_id = _send_text(numero_dest, "Victorioso, ya eras miembro VIP con anterioridad. Tu suscripción sigue activa.")
        _log_chat(numero_dest, "[Notificación WhatsApp] Aviso: ya era VIP con anterioridad", msg_id)

    elif type == "comprobante_procesado":
        proceso = str(params["proceso"])
        msg_id = _send_text_o_plantilla(
            numero_dest,
            f"Recibimos y procesamos tu comprobante de pago. Proceso: {proceso}.",
            settings.WHATSAPP_TEMPLATE_NOTIFICACION_COMPROBANTE_PROCESADO,
            [{"type": "body", "parameters": [{"type": "text", "text": proceso}]}],
        )
        _log_chat(numero_dest, f"[Notificación WhatsApp] Comprobante procesado: {proceso}", msg_id)

    elif type == "comprobante_no_valido":
        razon = str(params["razon"])
        msg_id = _send_text_o_plantilla(
            numero_dest,
            f"No pudimos validar tu comprobante. {razon}",
            settings.WHATSAPP_TEMPLATE_NOTIFICACION_COMPROBANTE_NO_VALIDO,
            [{"type": "body", "parameters": [{"type": "text", "text": razon}]}],
        )
        _log_chat(numero_dest, f"[Notificación WhatsApp] Comprobante no válido: {razon}", msg_id)

    elif type == "notificar_conferencia":
        if not settings.WHATSAPP_NOTIFICAR_CONFERENCIA:
            logger.warning("WHATSAPP_NOTIFICAR_CONFERENCIA no configurado")
            return
        fecha = str(params.get("fecha_aviso", ""))
        link = str(params.get("link_youtube", ""))
        if not fecha:
            logger.warning("notificar_conferencia sin fecha_aviso")
            return
        if not link:
            logger.warning("notificar_conferencia sin link_youtube")
            return
        msg_id = _send_template(numero_dest, settings.WHATSAPP_NOTIFICAR_CONFERENCIA, [
            {"type": "body", "parameters": [
                {"type": "text", "text": fecha},
                {"type": "text", "text": link},
            ]},
        ])
        _log_chat(numero_dest, f"[Notificación WhatsApp] Invitación a conferencia el {fecha}: {link}", msg_id)

    else:
        logger.warning("Tipo de notificación desconocido: %s", type)


# ── Loop principal ────────────────────────────────────────────────────────────

def _worker_loop() -> None:
    r: redis.Redis = _get_redis()
    logger.info("[NotifWorker] Iniciado")

    while not _stop_event.is_set():
        try:
            result = r.blpop(QUEUE_KEY, timeout=2)
            if result is None:
                continue  # timeout — volver a chequear _stop_event

            _, raw = result
            msg = json.loads(raw)
            type_ = msg["type"]
            celular = msg["celular"]
            params = msg["params"]

            # Intento 1
            try:
                _dispatch(type_, celular, params)
                logger.info("[NotifWorker] Enviado type=%s celular=%s", type_, celular)
            except Exception as e1:
                logger.warning("[NotifWorker] Fallo 1/2 type=%s celular=%s: %s", type_, celular, e1)
                time.sleep(1)
                # Intento 2 (reintento)
                try:
                    _dispatch(type_, celular, params)
                    logger.info("[NotifWorker] Enviado (retry) type=%s celular=%s", type_, celular)
                except Exception as e2:
                    logger.error(
                        "[NotifWorker] Dead-letter type=%s celular=%s error=%s",
                        type_, celular, e2,
                    )
                    import datetime as _dt
                    msg["dead_reason"] = str(e2)
                    msg["dead_at"] = datetime.now(timezone.utc).isoformat()
                    r.rpush(DEAD_KEY, json.dumps(msg))

            time.sleep(0.05)  # rate limit ~20 msg/s

        except redis.RedisError:
            logger.exception("[NotifWorker] Error Redis — reintentando en 5s")
            time.sleep(5)
        except Exception:
            logger.exception("[NotifWorker] Error inesperado en loop")
            time.sleep(1)

    logger.info("[NotifWorker] Detenido")


def start() -> threading.Thread:
    """Arranca el worker en un thread daemon. Llamar desde main.py lifespan."""
    _stop_event.clear()
    t = threading.Thread(target=_worker_loop, name="notif-worker", daemon=True)
    t.start()
    return t


def stop() -> None:
    """Señala al worker que se detenga. El thread termina en ≤3s."""
    _stop_event.set()
