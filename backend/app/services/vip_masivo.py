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

ORIGEN_AUTOMATICO = "automatico"
ORIGEN_BIENVENIDA = "bienvenida"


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


def _vip_activa(db, cliente: Cliente, now: datetime) -> bool:
    return bool(cliente.vip) and db.execute(
        select(Suscripcion.id).where(
            Suscripcion.cliente_id == cliente.id,
            Suscripcion.activa.is_(True),
            Suscripcion.fin >= now,
        ).limit(1)
    ).first() is not None


def _procesar_registro(registro_id: int, lote_id: int) -> None:
    db = SessionLocal()
    try:
        registro = db.get(VipMasivoRegistro, registro_id)
        lote = db.get(VipMasivoLote, lote_id)
        if registro is None or lote is None or registro.estado != "pendiente":
            return

        if not lote.enviar_bienvenida:
            otorgar_vip(db, registro, lote, ORIGEN_AUTOMATICO)
            return

        # Con invitación el VIP se otorga cuando el cliente pulsa QUIERO SER VIP.
        cliente = db.execute(
            select(Cliente).where(Cliente.celular == registro.celular_local)
        ).scalar_one_or_none()
        if cliente is not None and _vip_activa(db, cliente, datetime.now(timezone.utc)):
            registro.cliente_id = cliente.id
            registro.nombre = cliente.nombre
            registro.estado = "vip_activo_omitido"
            db.commit()
            return

        from app.services.notification_queue import push
        encolada = push("vip_masivo_gratis", f"57{registro.celular_local}", {"dias": lote.dias})
        registro.notificacion_encolada = encolada
        registro.estado = "invitado" if encolada else "error"
        registro.error = None if encolada else "No se pudo encolar la invitación"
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


def otorgar_vip(db, registro: VipMasivoRegistro, lote: VipMasivoLote, origen: str) -> None:
    """Crea o activa el VIP del registro por los días del lote, avisa el número y el código, y hace commit."""
    now = datetime.now(timezone.utc)
    cliente = db.execute(
        select(Cliente).where(Cliente.celular == registro.celular_local).with_for_update()
    ).scalar_one_or_none()
    if cliente is not None:
        if _vip_activa(db, cliente, now):
            registro.cliente_id = cliente.id
            registro.nombre = cliente.nombre
            registro.estado = "vip_activo_omitido"
            db.commit()
            if origen == ORIGEN_BIENVENIDA:
                from app.services.notification_queue import push
                push("vip_ya_activo", f"57{registro.celular_local}", {})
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
    registro.origen_asignacion = origen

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

    registro.estado = "vip_creado" if cliente_nuevo else "vip_activado"
    db.commit()

    celular_wp = f"57{registro.celular_local}"
    if origen == ORIGEN_BIENVENIDA:
        from app.services.notification_queue import push
        push("vip_bienvenida", celular_wp, {})
    if numero_nuevo:
        notificar_nuevo_numero_vip(celular_wp, numero_vip.number, numero_vip.valid_until)
    if codigo_asignado:
        notificar_codigo_asignado(celular_wp, cliente.tipo_cliente, cliente.codigo_vip)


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
