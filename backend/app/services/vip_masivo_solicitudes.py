"""Activa el VIP cuando el cliente pulsa QUIERO SER VIP en la invitación del VIP masivo.

El chatsystem deja la solicitud en Redis (lista COLA, un JSON por solicitud con "celular" y opcional "contexto_wamid").
"""
import json
import logging
import re
import threading
import time
from datetime import datetime, timezone

import redis
from sqlalchemy import select

from app.database import SessionLocal
from app.models.vip_masivo import VipMasivoLote, VipMasivoRegistro
from app.services.notification_queue import _get_redis
from app.services.vip_masivo import ORIGEN_BIENVENIDA, otorgar_vip

logger = logging.getLogger(__name__)

COLA = "vip:solicitudes"
COLA_MUERTA = "vip:solicitudes:dead"

_stop = threading.Event()


def procesar_solicitud(celular: str) -> str:
    local = re.sub(r"\D", "", celular)[-10:]
    if len(local) != 10:
        return "celular_invalido"

    db = SessionLocal()
    try:
        registro = db.execute(
            select(VipMasivoRegistro)
            .where(VipMasivoRegistro.celular_local == local, VipMasivoRegistro.estado == "invitado")
            .order_by(VipMasivoRegistro.id.desc())
            .limit(1)
            .with_for_update()
        ).scalar_one_or_none()
        if registro is None:
            return "sin_invitacion"
        lote = db.get(VipMasivoLote, registro.lote_id)
        registro.respondio_at = datetime.now(timezone.utc)
        otorgar_vip(db, registro, lote, ORIGEN_BIENVENIDA)
        return registro.estado
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _consumir() -> None:
    r: redis.Redis = _get_redis()
    logger.info("[VipSolicitudes] Iniciado")
    while not _stop.is_set():
        try:
            resultado = r.blpop(COLA, timeout=2)
            if resultado is None:
                continue
            _, crudo = resultado
            try:
                mensaje = json.loads(crudo)
                estado = procesar_solicitud(str(mensaje["celular"]))
                logger.info("[VipSolicitudes] celular=%s -> %s", mensaje["celular"], estado)
            except Exception as exc:
                logger.exception("[VipSolicitudes] Dead-letter: %s", crudo)
                r.rpush(COLA_MUERTA, json.dumps({
                    "mensaje": crudo,
                    "error": str(exc),
                    "at": datetime.now(timezone.utc).isoformat(),
                }))
        except redis.RedisError:
            logger.exception("[VipSolicitudes] Error Redis; reintentando en 5 s")
            time.sleep(5)
        except Exception:
            logger.exception("[VipSolicitudes] Error inesperado en el loop")
            time.sleep(1)
    logger.info("[VipSolicitudes] Detenido")


def start() -> threading.Thread:
    _stop.clear()
    hilo = threading.Thread(target=_consumir, name="vip-solicitudes", daemon=True)
    hilo.start()
    return hilo


def stop() -> None:
    _stop.set()
