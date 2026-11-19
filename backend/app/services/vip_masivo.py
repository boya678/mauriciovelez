import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, text

from app.core.config import settings
from app.database import SessionLocal
from app.models.cliente import Cliente
from app.models.numbers_users import NumberUser
from app.models.suscripcion import Suscripcion
from app.models.vip_masivo import VipMasivoLote, VipMasivoRegistro
from app.services.numbers import assign_number, notificar_codigo_asignado, notificar_nuevo_numero_vip

logger = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vip-masivo")
_lock = threading.Lock()


def procesar_lote(lote_id: int) -> None:
    db = SessionLocal()
    try:
        lote = db.get(VipMasivoLote, lote_id)
        if lote is None or lote.estado not in ("cargado", "procesando"):
            return
        lote.estado = "procesando"
        db.commit()

        ids = db.execute(
            select(VipMasivoRegistro.id)
            .where(VipMasivoRegistro.lote_id == lote_id, VipMasivoRegistro.estado == "pendiente")
            .order_by(VipMasivoRegistro.id)
        ).scalars().all()
    finally:
        db.close()

    for registro_id in ids:
        _procesar_registro(registro_id, lote_id)

    db = SessionLocal()
    try:
        lote = db.get(VipMasivoLote, lote_id)
        if lote:
            lote.estado = "finalizado"
            db.commit()
    finally:
        db.close()


def _procesar_registro(registro_id: int, lote_id: int) -> None:
    db = SessionLocal()
    try:
        registro = db.get(VipMasivoRegistro, registro_id)
        lote = db.get(VipMasivoLote, lote_id)
        if registro is None or lote is None or registro.estado != "pendiente":
            return

        now = datetime.now(timezone.utc)
        cliente = db.execute(
            select(Cliente).where(Cliente.celular == registro.celular_local).with_for_update()
        ).scalar_one_or_none()
        if cliente is not None:
            vip_activa = cliente.vip and db.execute(
                select(Suscripcion.id).where(
                    Suscripcion.cliente_id == cliente.id,
                    Suscripcion.activa.is_(True),
                    Suscripcion.fin >= now,
                ).limit(1)
            ).first() is not None
            if vip_activa:
                registro.cliente_id = cliente.id
                registro.nombre = cliente.nombre
                registro.estado = "vip_activo_omitido"
                db.commit()
                return
            cliente_nuevo = False
        else:
            cliente_nuevo = True
            codigo = db.execute(text("SELECT nextval('seq_vip_codigo')")).scalar()
            cliente = Cliente(
                nombre=registro.celular_local,
                celular=registro.celular_local,
                codigo_pais="57",
                vip=True,
                enabled=True,
                tipo_cliente=1,
                codigo_vip=f"{codigo:05d}",
                saldo=0,
                registro_completado=False,
            )
            db.add(cliente)
            db.flush()

        cliente.vip = True
        cliente.enabled = True
        codigo_asignado = False
        if cliente.tipo_cliente == 1 and not cliente.codigo_vip:
            codigo = db.execute(text("SELECT nextval('seq_vip_codigo')")).scalar()
            cliente.codigo_vip = f"{codigo:05d}"
            codigo_asignado = True

        suscripcion = Suscripcion(
            cliente_id=cliente.id,
            inicio=now,
            fin=now + timedelta(days=lote.dias),
            activa=True,
            origen="vip_masivo",
        )
        db.add(suscripcion)
        db.flush()
        registro.cliente_id = cliente.id
        registro.suscripcion_id = suscripcion.id
        registro.suscripcion_inicio = suscripcion.inicio
        registro.suscripcion_fin = suscripcion.fin
        registro.nombre = cliente.nombre

        today = now.astimezone(ZoneInfo("America/Bogota")).date()
        numero_vip = db.execute(
            select(NumberUser).where(
                NumberUser.id_user == cliente.id,
                NumberUser.type == "vip",
                NumberUser.valid_until >= today,
            ).limit(1)
        ).scalar_one_or_none()
        numero_nuevo = numero_vip is None
        if numero_nuevo:
            numero_vip = assign_number(db, cliente.id, "vip")

        from app.services.rifas import asignar_boletas_por_suscripcion
        asignar_boletas_por_suscripcion(db, cliente, suscripcion.id)

        registro.estado = "vip_creado" if cliente_nuevo else "vip_activado"
        db.commit()

        celular_wp = f"57{registro.celular_local}"
        from app.services.notification_queue import push
        notificacion_encolada = push("vip_masivo_gratis", celular_wp, {"dias": lote.dias})
        if numero_nuevo:
            notificar_nuevo_numero_vip(celular_wp, numero_vip.number, numero_vip.valid_until)
        if codigo_asignado:
            notificar_codigo_asignado(celular_wp, cliente.tipo_cliente, cliente.codigo_vip)

        db.refresh(registro)
        registro.notificacion_encolada = notificacion_encolada
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("Error procesando registro VIP masivo %s", registro_id)
        registro = db.get(VipMasivoRegistro, registro_id)
        if registro:
            registro.estado = "error"
            registro.error = str(exc)[:300]
            db.commit()
    finally:
        db.close()


def iniciar_lote(lote_id: int) -> None:
    with _lock:
        _pool.submit(procesar_lote, lote_id)


def reanudar_lotes() -> None:
    db = SessionLocal()
    try:
        ids = db.execute(
            select(VipMasivoLote.id).where(VipMasivoLote.estado == "procesando")
        ).scalars().all()
    finally:
        db.close()
    for lote_id in ids:
        iniciar_lote(lote_id)
