import base64 as _b64
import hashlib
import math
import re
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.admin_security import get_current_platform_user, require_admin
from app.core.config import settings
from app.database import get_chat_db, get_db
from app.models.cliente import Cliente
from app.models.comprobante_vip import ComprobanteVip
from app.models.mensajes_ia_procesado import MensajeIaProcesado
from app.models.audit_log import AuditLog
from app.models.tipo_cliente import TipoCliente
from app.models.transaccion_procesada import TransaccionProcesada
from app.services.chat_phone_resolver import resolve_real_phone_for_message, resolve_real_phone_from_identifier
from app.services.notification_queue import push as _push_notif
from app.services.servicios_config import get_conferencia_config, get_conferencia_vip_config, get_numero_relampago_config, get_relampago_personalizado_config, get_rifa_enumerada_config, get_tabla_numerologica_config, get_vip_config
from app.services.rifa_enumerada import boletas_por_pagar, marcar_boletas_pagadas, notificar_pago, subir_comprobante
from app.services.comprobante_avisos import avisar_no_valido, avisar_procesado
from app.services.relampago_personalizado import asignar_relampago_personalizado, notificar_relampago_personalizado
from app.services.tabla_numerologica import notificar_tabla_numerologica, registrar_entrega as registrar_entrega_tabla_numerologica
from app.services.suscripciones import renovar_cliente
from app.services.vision_ia import analizar_imagen_con_ia

router = APIRouter(prefix="/admin/transacciones", tags=["Admin Transacciones"])

COL_TZ = ZoneInfo("America/Bogota")


def _strip_country_code(phone: str) -> str:
    """Quita el código de país y devuelve los 10 dígitos locales colombianos."""
    digits = re.sub(r"\D", "", phone)
    # Formato típico WhatsApp Colombia: 573XXXXXXXXX (12 dígitos)
    if len(digits) == 12 and digits.startswith("57"):
        return digits[2:]
    # Si viene con prefijo 57 y tiene más/menos dígitos, tomar últimos 10
    if len(digits) > 10:
        return digits[-10:]
    return digits


def _is_valid_local_phone(phone: str | None) -> bool:
    return bool(phone and re.fullmatch(r"\d{10}", phone))


# ── Schemas de respuesta ──────────────────────────────────────────────────────

class ClienteInfo(BaseModel):
    registrado: bool
    nombre: Optional[str] = None
    vip: Optional[bool] = None
    activo: Optional[bool] = None
    tipo_nombre: Optional[str] = None
    tipo_cliente: Optional[int] = None


PAGE_SIZE = 50


class TransaccionOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    phone: str
    phone_local: str
    media_content: Optional[str] = None
    media_mime_type: Optional[str] = None
    imagen_descripcion: Optional[str] = None
    cliente: ClienteInfo
    analizado_por_ia: bool = False
    es_comprobante: Optional[bool] = None
    monto_extraido: Optional[float] = None
    comprobante_num: Optional[str] = None
    destino_valido: Optional[bool] = None

    model_config = {"from_attributes": True}


class PagedTransacciones(BaseModel):
    total: int
    page: int
    pages: int
    items: list[TransaccionOut]


# ── Endpoint ──────────────────────────────────────────────────────────────────

@router.get("", response_model=PagedTransacciones)
def get_transacciones(
    fecha: Optional[date] = Query(default=None, description="Fecha YYYY-MM-DD (default: hoy en Colombia)"),
    page: int = Query(default=1, ge=1, description="Página (1-based)"),
    _user=Depends(get_current_platform_user),
    db: Session = Depends(get_db),
    chat_db: Session = Depends(get_chat_db),
):
    if fecha is None:
        fecha = datetime.now(COL_TZ).date()

    schema = settings.DATABASE_SCHEMA_2
    # Validar que el nombre de schema sea seguro (solo letras, dígitos, _)
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', schema):
        raise ValueError(f"Nombre de schema inválido: {schema}")

    # IDs ya procesados (ocultos) en portal DB
    procesados: set[uuid.UUID] = set(
        db.execute(
            select(TransaccionProcesada.id_externo).where(TransaccionProcesada.estado == False)  # noqa: E712
        ).scalars().all()
    )

    base_where = f"""
        FROM {schema}.messages m
        JOIN {schema}.conversations c ON c.id = m.conversation_id
        WHERE m.message_type = 'image'
          AND (m.created_at AT TIME ZONE 'America/Bogota')::date = :fecha
    """

    rows_all = chat_db.execute(text(f"""
        SELECT
            m.id,
            m.media_content,
            m.media_mime_type,
            m.imagen_descripcion,
            m.created_at,
            c.phone
        {base_where}
        ORDER BY m.created_at ASC
    """), {"fecha": fecha}).mappings().all()

    # Filtrar filas ya procesadas ANTES de contar/paginar para que total e items sean consistentes.
    rows_filtradas = [r for r in rows_all if r["id"] not in procesados]
    total = len(rows_filtradas)

    offset = (page - 1) * PAGE_SIZE
    rows = rows_filtradas[offset:offset + PAGE_SIZE]

    # Resolver posibles IDs/BSUIDs a telefono real usando contactos de BD2.
    resolved_cache: dict[str, str] = {}
    local_phones: list[str] = []
    for r in rows:
        phone_orig = r["phone"] or ""
        if not phone_orig:
            continue
        if phone_orig not in resolved_cache:
            resolved_cache[phone_orig] = resolve_real_phone_from_identifier(chat_db, schema, phone_orig) or phone_orig
        candidate = _strip_country_code(resolved_cache[phone_orig])
        if _is_valid_local_phone(candidate):
            local_phones.append(candidate)

    # Batch lookup de clientes por número local
    local_phones = list(set(local_phones))
    clientes_map: dict[str, Cliente] = {}
    tipos_map: dict[int, str] = {}
    if local_phones:
        found = db.execute(
            select(Cliente).where(Cliente.celular.in_(local_phones))
        ).scalars().all()
        for c in found:
            clientes_map[c.celular] = c
        tipo_ids = {c.tipo_cliente for c in found if c.tipo_cliente}
        if tipo_ids:
            tipos = db.execute(
                select(TipoCliente).where(TipoCliente.id.in_(tipo_ids))
            ).scalars().all()
            tipos_map = {t.id: t.nombre for t in tipos}

    # Batch lookup del análisis IA ya guardado (si existe) para mostrar errores en la tabla
    ia_map: dict[uuid.UUID, MensajeIaProcesado] = {}
    row_ids = [row["id"] for row in rows]
    if row_ids:
        ia_rows = db.execute(
            select(MensajeIaProcesado).where(MensajeIaProcesado.message_id.in_(row_ids))
        ).scalars().all()
        ia_map = {ia.message_id: ia for ia in ia_rows}

    items: list[TransaccionOut] = []
    for row in rows:
        phone_orig = row["phone"] or ""
        phone_resuelto = resolved_cache.get(phone_orig) or (resolve_real_phone_from_identifier(chat_db, schema, phone_orig) or phone_orig)
        phone_local = _strip_country_code(phone_resuelto)
        cli = clientes_map.get(phone_local)
        ia = ia_map.get(row["id"])

        items.append(TransaccionOut(
            id=row["id"],
            created_at=row["created_at"],
            phone=phone_orig,
            phone_local=phone_local,
            media_content=row["media_content"],
            media_mime_type=row["media_mime_type"],
            imagen_descripcion=row["imagen_descripcion"],
            cliente=ClienteInfo(
                registrado=cli is not None,
                nombre=cli.nombre if cli else None,
                vip=cli.vip if cli else None,
                activo=cli.enabled if cli else None,
                tipo_nombre=tipos_map.get(cli.tipo_cliente) if cli else None,
                tipo_cliente=cli.tipo_cliente if cli else None,
            ),
            analizado_por_ia=ia is not None,
            es_comprobante=ia.es_comprobante if ia else None,
            monto_extraido=float(ia.monto_extraido) if ia and ia.monto_extraido is not None else None,
            comprobante_num=ia.comprobante_num if ia else None,
            destino_valido=ia.destino_valido if ia else None,
        ))

    pages = max(1, math.ceil(total / PAGE_SIZE))
    return PagedTransacciones(total=total, page=page, pages=pages, items=items)


# ── Helpers internos ──────────────────────────────────────────────────────────

def _marcar_procesada(db: Session, id_externo: uuid.UUID) -> None:
    """Inserta o actualiza el registro de transaccion procesada con estado=False."""
    existente = db.execute(
        select(TransaccionProcesada).where(TransaccionProcesada.id_externo == id_externo)
    ).scalar_one_or_none()
    if existente is None:
        db.add(TransaccionProcesada(id_externo=id_externo, estado=False))
    else:
        existente.estado = False
    db.commit()


def _comprobante_por_hash(db: Session, image_hash: Optional[str]) -> Optional[ComprobanteVip]:
    """Control previo a procesar: comprobante ya registrado con esta misma imagen, si existe."""
    if not image_hash:
        return None
    return db.execute(
        select(ComprobanteVip).where(ComprobanteVip.image_hash == image_hash)
    ).scalars().first()


def _get_phone_from_chat(chat_db: Session, schema: str, msg_id: uuid.UUID) -> Optional[str]:
    return resolve_real_phone_for_message(chat_db, schema, msg_id)


# ── Acción: Eliminar (solo ocultar) ──────────────────────────────────────────

@router.post("/{id}/eliminar")
def eliminar_transaccion(
    id: uuid.UUID,
    db: Session = Depends(get_db),
    _user=Depends(require_admin),
):
    _marcar_procesada(db, id)
    return {"ok": True}


# ── Acción: Chequear comprobante ──────────────────────────────────────────────

class ChequeoOut(BaseModel):
    analizado_por_ia: bool
    es_comprobante: Optional[bool]
    comprobante_num: Optional[str]
    monto_extraido: Optional[float]
    numero_destino: Optional[str] = None
    nombre_destino: Optional[str] = None
    destino_valido: Optional[bool] = None
    ya_procesado: bool
    procesado_para_celular: Optional[str]


@router.get("/{id}/chequear", response_model=ChequeoOut)
def chequear_comprobante(
    id: uuid.UUID,
    db: Session = Depends(get_db),
    _user=Depends(require_admin),
):
    ia = db.execute(
        select(MensajeIaProcesado).where(MensajeIaProcesado.message_id == id)
    ).scalar_one_or_none()

    if not ia:
        return ChequeoOut(
            analizado_por_ia=False,
            es_comprobante=None,
            comprobante_num=None,
            monto_extraido=None,
            ya_procesado=False,
            procesado_para_celular=None,
        )

    duplicado = None
    if ia.comprobante_num:
        duplicado = db.execute(
            select(ComprobanteVip).where(ComprobanteVip.comprobante_num == ia.comprobante_num)
        ).scalar_one_or_none()

    # Si no encontró por comprobante_num, intenta por hash de imagen
    if duplicado is None and ia.image_hash:
        duplicado = db.execute(
            select(ComprobanteVip).where(ComprobanteVip.image_hash == ia.image_hash)
        ).scalars().first()

    if duplicado is not None:
        _marcar_procesada(db, id)

    return ChequeoOut(
        analizado_por_ia=True,
        es_comprobante=ia.es_comprobante,
        comprobante_num=ia.comprobante_num,
        monto_extraido=float(ia.monto_extraido) if ia.monto_extraido is not None else None,
        numero_destino=ia.numero_destino,
        nombre_destino=ia.nombre_destino,
        destino_valido=ia.destino_valido,
        ya_procesado=duplicado is not None,
        procesado_para_celular=duplicado.celular if duplicado else None,
    )


# ── Acción: Registrar comprobante manualmente ─────────────────────────────────

class RegistrarComprobantePayload(BaseModel):
    comprobante_num_manual: Optional[str] = None  # override si la IA no extrajo uno
    descripcion: str = ""  # validado como obligatorio en el endpoint


@router.post("/{id}/registrar-comprobante")
def registrar_comprobante(
    id: uuid.UUID,
    payload: RegistrarComprobantePayload = Body(default=RegistrarComprobantePayload()),
    db: Session = Depends(get_db),
    chat_db: Session = Depends(get_chat_db),
    _user=Depends(require_admin),
):
    ia = db.execute(
        select(MensajeIaProcesado).where(MensajeIaProcesado.message_id == id)
    ).scalar_one_or_none()

    if not ia:
        raise HTTPException(status_code=400, detail="Esta imagen aún no fue analizada por la IA")

    previo = _comprobante_por_hash(db, ia.image_hash)
    if previo is not None:
        _marcar_procesada(db, id)
        raise HTTPException(status_code=409, detail=f"Imagen ya procesada para el celular {previo.celular}")

    if not ia.es_comprobante:
        raise HTTPException(status_code=400, detail="La IA no identificó esta imagen como un comprobante de pago")

    # Usar el número manual si viene; si no, el extraído por la IA
    comprobante_num = (payload.comprobante_num_manual or "").strip() or ia.comprobante_num
    if not comprobante_num:
        raise HTTPException(status_code=400, detail="Ingresa el número de comprobante manualmente")

    # Verificar duplicado por comprobante_num
    duplicado = db.execute(
        select(ComprobanteVip).where(ComprobanteVip.comprobante_num == comprobante_num)
    ).scalar_one_or_none()
    if not duplicado and ia.image_hash:
        duplicado = db.execute(
            select(ComprobanteVip).where(ComprobanteVip.image_hash == ia.image_hash)
        ).scalars().first()
    if duplicado:
        _marcar_procesada(db, id)
        raise HTTPException(
            status_code=409,
            detail=f"El comprobante '{comprobante_num}' ya está registrado para el celular {duplicado.celular}",
        )

    schema = settings.DATABASE_SCHEMA_2
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', schema):
        raise ValueError(f"Nombre de schema inválido: {schema}")

    if not payload.descripcion.strip():
        raise HTTPException(status_code=400, detail="La descripción del pago es obligatoria")

    phone_orig = _get_phone_from_chat(chat_db, schema, id)
    celular = _strip_country_code(phone_orig) if phone_orig else ""
    if not _is_valid_local_phone(celular):
        celular = "desconocido"

    db.add(ComprobanteVip(
        comprobante_num=comprobante_num,
        celular=celular,
        monto=ia.monto_extraido or 0,
        descripcion=payload.descripcion.strip(),
        message_id=id,
        image_hash=ia.image_hash,
    ))
    db.add(AuditLog(
        platform_user_id=_user.id,
        usuario=_user.usuario,
        action="CREATE",
        entity="comprobantes_vip",
        entity_id=str(id),
        detail={"comprobante_num": comprobante_num, "celular": celular,
                "monto": float(ia.monto_extraido or 0), "descripcion": payload.descripcion.strip()},
    ))
    db.commit()
    _marcar_procesada(db, id)
    return {"ok": True, "comprobante_num": comprobante_num, "celular": celular}


# ── Acción: Reprocesar con IA / continuar sin IA ─────────────────────────────

class ReprocesarOut(BaseModel):
    es_comprobante: bool
    comprobante_num: Optional[str]
    monto_extraido: Optional[float]
    accion: str   # renovado | cliente_creado | relampago_registrado | relampago_personalizado_asignado | tabla_numerologica_enviada | rifa_enumerada_pagada | rifa_sin_boletas | conferencia_registrada | conferencia_vip_registrada | ya_procesado | monto_incorrecto | destino_invalido | no_es_comprobante | sin_numero
    detalle: Optional[str] = None


_CLAVE_NO_VALIDO = {
    "no_es_comprobante": "no_es_comprobante",
    "destino_invalido": "destino_invalido",
    "monto_incorrecto": "monto_incorrecto",
    "sin_numero": "sin_numero",
    "ya_procesado": "ya_procesado",
    "rifa_sin_boletas": "sin_boletas",
}


def _finalizar_comprobante(*args, avisar_no_valido_cliente: bool = True, **kwargs) -> "ReprocesarOut":
    """Procesa el comprobante y, si no fue válido, avisa al cliente la razón (una sola vez)."""
    resultado = _finalizar_comprobante_core(*args, **kwargs)
    clave = _CLAVE_NO_VALIDO.get(resultado.accion)
    if clave and avisar_no_valido_cliente:
        avisar_no_valido(kwargs["id"], kwargs["celular_wp"], clave)
    return resultado


def _finalizar_comprobante_core(
    db: Session,
    id: uuid.UUID,
    user,
    phone_local: str,
    celular_wp: str,
    es_comprobante: bool,
    comprobante_num: Optional[str],
    monto: Optional[Decimal],
    destino_valido: bool,
    numero_destino: Optional[str],
    nombre_destino: Optional[str],
    image_hash: Optional[str],
    origen: str,
    correccion_manual: Optional[dict] = None,
    chat_db: Optional[Session] = None,
) -> ReprocesarOut:
    """Lógica posterior al análisis IA: gates de monto/destino, registro de
    comprobante y renovación/creación de cliente. Compartida por el endpoint
    que llama a la IA y por el que continúa el proceso sin volver a llamarla."""
    monto_float = float(monto) if monto is not None else None

    previo = _comprobante_por_hash(db, image_hash)
    if previo is not None:
        _marcar_procesada(db, id)
        return ReprocesarOut(es_comprobante=True, comprobante_num=previo.comprobante_num,
                             monto_extraido=monto_float, accion="ya_procesado",
                             detalle=f"Imagen ya procesada para {previo.celular}")

    if not es_comprobante:
        return ReprocesarOut(es_comprobante=False, comprobante_num=None,
                             monto_extraido=monto_float, accion="no_es_comprobante")

    if not destino_valido:
        return ReprocesarOut(
            es_comprobante=True,
            comprobante_num=comprobante_num,
            monto_extraido=monto_float,
            accion="destino_invalido",
            detalle=(
                f"Destino no coincide con la cuenta autorizada "
                f"(numero='{numero_destino}', nombre='{nombre_destino}'). "
                "Usa 'registrar comprobante' si validaste manualmente que es correcto."
            ),
        )

    conferencia_cfg = get_conferencia_config(db)
    conferencia_vip_cfg = get_conferencia_vip_config(db)
    relampago_cfg = get_numero_relampago_config(db)
    vip_cfg = get_vip_config(db)
    rp_cfg = get_relampago_personalizado_config(db)
    tn_cfg = get_tabla_numerologica_config(db)
    re_cfg = get_rifa_enumerada_config(db)
    cliente_actual = db.execute(
        select(Cliente).where(Cliente.celular == phone_local)
    ).scalar_one_or_none()
    es_vip_activo = bool(cliente_actual and cliente_actual.vip and cliente_actual.enabled)

    is_conferencia_vip = bool(
        conferencia_vip_cfg.activo
        and conferencia_vip_cfg.valor > 0
        and conferencia_vip_cfg.fecha_aviso
        and conferencia_vip_cfg.link_youtube
        and monto is not None
        and int(monto) == conferencia_vip_cfg.valor
        and es_vip_activo
    )
    is_relampago = bool(
        relampago_cfg.activo
        and relampago_cfg.valor > 0
        and monto is not None
        and int(monto) == relampago_cfg.valor
    )
    is_conferencia = bool(
        conferencia_cfg.activo
        and conferencia_cfg.valor > 0
        and conferencia_cfg.fecha_aviso
        and conferencia_cfg.link_youtube
        and monto is not None
        and int(monto) == conferencia_cfg.valor
    )
    is_vip_extra = bool(
        vip_cfg.activo
        and vip_cfg.valor > 0
        and monto is not None
        and int(monto) == vip_cfg.valor
    )
    is_relampago_pers = bool(
        rp_cfg.activo
        and rp_cfg.valor > 0
        and monto is not None
        and int(monto) == rp_cfg.valor
    )
    is_tabla_num = bool(
        tn_cfg.activo
        and tn_cfg.valor > 0
        and monto is not None
        and int(monto) == tn_cfg.valor
    )
    is_rifa_enum = bool(
        re_cfg.activo
        and re_cfg.valor > 0
        and monto is not None
        and int(monto) == re_cfg.valor
    )

    if not is_conferencia_vip and not is_conferencia and not is_relampago and not is_relampago_pers and not is_tabla_num and not is_rifa_enum and not is_vip_extra and (monto is None or int(monto) != settings.VIP_AMOUNT):
        return ReprocesarOut(es_comprobante=True, comprobante_num=comprobante_num,
                             monto_extraido=monto_float, accion="monto_incorrecto",
                             detalle=f"Monto extraído: {monto_float}, esperado VIP: {settings.VIP_AMOUNT}")

    if not comprobante_num:
        return ReprocesarOut(es_comprobante=True, comprobante_num=None,
                             monto_extraido=monto_float, accion="sin_numero",
                             detalle="La IA no extrajo número de comprobante")

    # ── Intentar registrar comprobante único ──────────────────────────────────
    duplicado = db.execute(
        select(ComprobanteVip).where(ComprobanteVip.comprobante_num == comprobante_num)
    ).scalar_one_or_none()
    if not duplicado and image_hash:
        duplicado = db.execute(
            select(ComprobanteVip).where(ComprobanteVip.image_hash == image_hash)
        ).scalars().first()

    if duplicado:
        _marcar_procesada(db, id)
        return ReprocesarOut(es_comprobante=True, comprobante_num=comprobante_num,
                             monto_extraido=monto_float, accion="ya_procesado",
                             detalle=f"Ya procesado para {duplicado.celular}")

    # Sin boletas por pagar no se registra ni se oculta: el comprobante queda pendiente.
    if is_rifa_enum and boletas_por_pagar(db, phone_local) == 0:
        return ReprocesarOut(es_comprobante=True, comprobante_num=comprobante_num,
                             monto_extraido=monto_float, accion="rifa_sin_boletas",
                             detalle="El celular no tiene boletas por pagar; el comprobante queda pendiente")

    descripcion = (
        "conferencia_vip" if is_conferencia_vip
        else "conferencia" if is_conferencia
        else "numero_relampago" if is_relampago
        else "numero_relampago_personalizado" if is_relampago_pers
        else "tabla_numerologica" if is_tabla_num
        else "rifa_enumerada" if is_rifa_enum
        else "pago vip (servicio)" if is_vip_extra
        else "pago vip"
    )

    try:
        db.add(ComprobanteVip(
            comprobante_num=comprobante_num,
            celular=phone_local,
            monto=monto,
            descripcion=descripcion,
            message_id=id,
            image_hash=image_hash,
        ))
        db.add(AuditLog(
            platform_user_id=user.id,
            usuario=user.usuario,
            action="CREATE",
            entity="comprobantes_vip",
            entity_id=str(id),
            detail={"comprobante_num": comprobante_num, "celular": phone_local,
                    "monto": float(monto), "origen": origen, "descripcion": descripcion,
                    **({"correccion_manual": correccion_manual} if correccion_manual else {})},
        ))
        db.flush()
    except Exception:
        db.rollback()
        _marcar_procesada(db, id)
        return ReprocesarOut(es_comprobante=True, comprobante_num=comprobante_num,
                             monto_extraido=monto_float, accion="ya_procesado",
                             detalle="Comprobante ya existente (detectado por hash)")

    if is_conferencia_vip:
        db.commit()
        _marcar_procesada(db, id)
        avisar_procesado(id, celular_wp, "Conferencia VIP")
        if conferencia_vip_cfg.link_youtube and settings.WHATSAPP_NOTIFICAR_CONFERENCIA:
            _push_notif(
                "notificar_conferencia",
                celular_wp,
                {
                    "fecha_aviso": conferencia_vip_cfg.fecha_aviso,
                    "link_youtube": conferencia_vip_cfg.link_youtube,
                },
            )
        return ReprocesarOut(
            es_comprobante=True,
            comprobante_num=comprobante_num,
            monto_extraido=monto_float,
            accion="conferencia_vip_registrada",
            detalle="Registrado como conferencia_vip y notificado al cliente VIP",
        )

    if is_conferencia:
        db.commit()
        _marcar_procesada(db, id)
        avisar_procesado(id, celular_wp, "Conferencia")
        if conferencia_cfg.link_youtube and settings.WHATSAPP_NOTIFICAR_CONFERENCIA:
            _push_notif(
                "notificar_conferencia",
                celular_wp,
                {
                    "fecha_aviso": conferencia_cfg.fecha_aviso,
                    "link_youtube": conferencia_cfg.link_youtube,
                },
            )
        return ReprocesarOut(
            es_comprobante=True,
            comprobante_num=comprobante_num,
            monto_extraido=monto_float,
            accion="conferencia_registrada",
            detalle="Registrado como conferencia y notificado al cliente",
        )

    if is_relampago:
        db.commit()
        _marcar_procesada(db, id)
        avisar_procesado(id, celular_wp, "Número relámpago")
        if relampago_cfg.numero and settings.WHATSAPP_NOTIFICAR_RELAMPAGO:
            _push_notif(
                "notificar_relampago",
                celular_wp,
                {"texto": relampago_cfg.numero},
            )
        return ReprocesarOut(
            es_comprobante=True,
            comprobante_num=comprobante_num,
            monto_extraido=monto_float,
            accion="relampago_registrado",
            detalle=f"Registrado como numero_relampago y notificado al cliente con numero {relampago_cfg.numero or 'sin_numero'}",
        )

    if is_relampago_pers:
        cliente_rp, asignacion, rifa_rp = asignar_relampago_personalizado(db, phone_local, rp_cfg, id)
        db.commit()
        _marcar_procesada(db, id)
        avisar_procesado(id, celular_wp, "Relámpago personalizado")
        notificar_relampago_personalizado(celular_wp, asignacion.number, rifa_rp)
        extra_rifa = f" y número de rifa {rifa_rp.numero}" if rifa_rp else ""
        return ReprocesarOut(
            es_comprobante=True,
            comprobante_num=comprobante_num,
            monto_extraido=monto_float,
            accion="relampago_personalizado_asignado",
            detalle=f"Número relampago {asignacion.number}{extra_rifa} asignado a {cliente_rp.nombre} hasta {asignacion.valid_until}",
        )

    if is_tabla_num:
        registrar_entrega_tabla_numerologica(db, phone_local, id)
        db.commit()
        _marcar_procesada(db, id)
        avisar_procesado(id, celular_wp, "Tabla numerológica")
        enviada = notificar_tabla_numerologica(db, celular_wp)
        return ReprocesarOut(
            es_comprobante=True,
            comprobante_num=comprobante_num,
            monto_extraido=monto_float,
            accion="tabla_numerologica_enviada",
            detalle="Foto de la tabla numerológica enviada" if enviada else "Registrado, pero no hay foto cargada para enviar",
        )

    if is_rifa_enum:
        pagadas = marcar_boletas_pagadas(db, phone_local, comprobante_num, monto)
        db.commit()
        _marcar_procesada(db, id)
        if pagadas:
            avisar_procesado(id, celular_wp, "Rifa enumerada")
            notificar_pago(phone_local, pagadas)
        if pagadas and chat_db is not None:
            media = chat_db.execute(
                text(f"SELECT media_content, media_mime_type FROM {settings.DATABASE_SCHEMA_2}.messages WHERE id = :id"),
                {"id": id},
            ).mappings().first()
            if media and media["media_content"]:
                subir_comprobante(phone_local, comprobante_num, media["media_content"], media["media_mime_type"] or "image/jpeg")
        return ReprocesarOut(
            es_comprobante=True,
            comprobante_num=comprobante_num,
            monto_extraido=monto_float,
            accion="rifa_enumerada_pagada",
            detalle=f"{len(pagadas)} boleta(s) marcadas como pagadas",
        )

    # ── Renovar o crear cliente ────────────────────────────────────────────
    cliente = cliente_actual
    if cliente:
        if cliente.tipo_cliente != 1:
            db.rollback()
            raise HTTPException(status_code=400,
                                detail=f"Cliente {phone_local} es tipo {cliente.tipo_cliente}, no se puede renovar")
        nueva_sus, era_vip = renovar_cliente(
            db=db,
            cliente=cliente,
            platform_user_id=user.id,
            usuario=user.usuario,
            audit_action="RENOVAR_REPROCESAR",
            audit_entity="transacciones",
            audit_entity_id=str(id),
        )
        db.commit()
        _marcar_procesada(db, id)
        avisar_procesado(id, celular_wp, "Suscripción VIP")
        if not era_vip:
            from app.core.live_events import publish_event
            publish_event("nuevo_vip", {"nombre": cliente.nombre})
        return ReprocesarOut(es_comprobante=True, comprobante_num=comprobante_num,
                             monto_extraido=monto_float, accion="renovado",
                             detalle=f"{cliente.nombre} — suscripción hasta {nueva_sus.fin.date()}")
    else:
        # Cliente nuevo VIP
        from dateutil.relativedelta import relativedelta
        from app.models.cuenta_vip import acumular_cuenta_vip
        from app.services.numbers import (
            assign_number, notificar_codigo_asignado,
            notificar_nuevo_numero_vip,
        )
        _seq = db.execute(text("SELECT nextval('seq_vip_codigo')")).scalar()
        codigo_vip = f"{_seq:05d}"
        now = datetime.now(timezone.utc)
        from app.models.suscripcion import Suscripcion
        nuevo = Cliente(
            id=uuid.uuid4(),
            nombre=phone_local,
            celular=phone_local,
            codigo_pais="57",
            vip=True,
            enabled=True,
            tipo_cliente=1,
            codigo_vip=codigo_vip,
            saldo=0,
            registro_completado=False,
        )
        db.add(nuevo)
        db.flush()
        db.add(Suscripcion(cliente_id=nuevo.id, inicio=now,
                           fin=now + relativedelta(months=1), activa=True))
        acumular_cuenta_vip(db)
        vip_num = assign_number(db, nuevo.id, "vip")
        db.flush()
        db.commit()
        _marcar_procesada(db, id)
        avisar_procesado(id, celular_wp, "Suscripción VIP")
        notificar_nuevo_numero_vip(celular_wp, vip_num.number, vip_num.valid_until)
        notificar_codigo_asignado(celular_wp, 1, codigo_vip)
        from app.core.live_events import publish_event
        publish_event("nuevo_cliente", {"nombre": nuevo.nombre})
        return ReprocesarOut(es_comprobante=True, comprobante_num=comprobante_num,
                             monto_extraido=monto_float, accion="cliente_creado",
                             detalle=f"Nuevo cliente VIP creado: {phone_local}")


def _resolver_telefono_transaccion(chat_db: Session, schema: str, id: uuid.UUID) -> tuple[str, str]:
    """Resuelve (phone_local, celular_wp) para una transacción, validando que exista."""
    phone_orig = _get_phone_from_chat(chat_db, schema, id)
    if not phone_orig:
        raise HTTPException(status_code=404, detail="Mensaje no encontrado en la BD de chat")
    phone_resuelto = resolve_real_phone_from_identifier(chat_db, schema, phone_orig) or phone_orig
    phone_local = _strip_country_code(phone_resuelto)
    if not _is_valid_local_phone(phone_local):
        raise HTTPException(status_code=400, detail="No se pudo resolver un celular valido desde el identificador del chat")
    celular_wp = re.sub(r"\D", "", phone_resuelto) or f"57{phone_local}"
    return phone_local, celular_wp


@router.post("/{id}/reprocesar", response_model=ReprocesarOut)
def reprocesar_con_ia(
    id: uuid.UUID,
    db: Session = Depends(get_db),
    chat_db: Session = Depends(get_chat_db),
    user=Depends(require_admin),
):
    if not settings.AZURE_OPENAI_ENDPOINT or not settings.AZURE_OPENAI_API_KEY:
        raise HTTPException(status_code=503, detail="Azure OpenAI no configurado")

    schema = settings.DATABASE_SCHEMA_2
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', schema):
        raise ValueError(f"Nombre de schema inválido: {schema}")

    # ── 1. Obtener imagen del chat DB ─────────────────────────────────────────
    row = chat_db.execute(text(f"""
        SELECT m.media_content, m.media_mime_type, c.phone
        FROM {schema}.messages m
        JOIN {schema}.conversations c ON c.id = m.conversation_id
        WHERE m.id = :msg_id AND m.media_content IS NOT NULL
        LIMIT 1
    """), {"msg_id": id}).mappings().first()

    if not row:
        raise HTTPException(status_code=404, detail="Imagen no encontrada en la BD de chat")

    base64_img: str = row["media_content"]
    mime_type: str = row["media_mime_type"] or "image/jpeg"
    phone_orig: str = row["phone"] or ""
    phone_resuelto = resolve_real_phone_from_identifier(chat_db, schema, phone_orig) or phone_orig
    phone_local = _strip_country_code(phone_resuelto)
    if not _is_valid_local_phone(phone_local):
        raise HTTPException(status_code=400, detail="No se pudo resolver un celular valido desde el identificador del chat")
    celular_wp = re.sub(r"\D", "", phone_resuelto) or f"57{phone_local}"

    # ── 2. Calcular hash ──────────────────────────────────────────────────────
    image_hash = hashlib.sha256(_b64.b64decode(base64_img)).hexdigest()

    previo = _comprobante_por_hash(db, image_hash)
    if previo is not None:
        _marcar_procesada(db, id)
        return ReprocesarOut(es_comprobante=True, comprobante_num=previo.comprobante_num,
                             accion="ya_procesado", detalle=f"Imagen ya procesada para {previo.celular}")

    # ── 3. Llamar a la IA ─────────────────────────────────────────────────────
    try:
        resultado_ia = analizar_imagen_con_ia(base64_img, mime_type, origen="reprocesar_manual")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Error al llamar a la IA: {exc}")

    es_comprobante: bool = bool(resultado_ia.get("es_comprobante"))
    comprobante_num = resultado_ia.get("comprobante_num") or None
    monto_raw = resultado_ia.get("monto")
    monto = Decimal(str(monto_raw)) if monto_raw is not None else None
    numero_destino = resultado_ia.get("numero_destino") or None
    nombre_destino = resultado_ia.get("nombre_destino") or None
    destino_valido = bool(resultado_ia.get("destino_valido"))

    # ── 4. Actualizar / reemplazar el registro de análisis IA ─────────────────
    ia_existente = db.execute(
        select(MensajeIaProcesado).where(MensajeIaProcesado.message_id == id)
    ).scalar_one_or_none()

    if ia_existente:
        ia_existente.es_comprobante = es_comprobante
        ia_existente.monto_extraido = monto
        ia_existente.comprobante_num = comprobante_num
        ia_existente.numero_destino = numero_destino
        ia_existente.nombre_destino = nombre_destino
        ia_existente.destino_valido = destino_valido
        ia_existente.image_hash = image_hash
        ia_existente.processed_at = datetime.now(timezone.utc)
    else:
        db.add(MensajeIaProcesado(
            message_id=id,
            es_comprobante=es_comprobante,
            monto_extraido=monto,
            comprobante_num=comprobante_num,
            numero_destino=numero_destino,
            nombre_destino=nombre_destino,
            destino_valido=destino_valido,
            image_hash=image_hash,
        ))
    db.commit()

    return _finalizar_comprobante(
        db=db,
        id=id,
        user=user,
        phone_local=phone_local,
        celular_wp=celular_wp,
        es_comprobante=es_comprobante,
        comprobante_num=comprobante_num,
        monto=monto,
        destino_valido=destino_valido,
        numero_destino=numero_destino,
        nombre_destino=nombre_destino,
        image_hash=image_hash,
        origen="reprocesar",
        chat_db=chat_db,
    )


# ── Acción: Continuar el proceso SIN volver a llamar a la IA ─────────────────

class ProcesarSinIaPayload(BaseModel):
    comprobante_num_manual: Optional[str] = None  # override si la IA no extrajo uno
    monto_manual: Optional[float] = None          # override si la IA leyó mal el monto
    es_comprobante_manual: Optional[bool] = None  # override si la IA dijo que no era comprobante
    destino_valido_manual: Optional[bool] = None  # override si la IA se equivocó con el destino


@router.post("/{id}/procesar", response_model=ReprocesarOut)
def procesar_sin_ia(
    id: uuid.UUID,
    payload: ProcesarSinIaPayload = Body(default=ProcesarSinIaPayload()),
    db: Session = Depends(get_db),
    chat_db: Session = Depends(get_chat_db),
    user=Depends(require_admin),
):
    """Continúa el flujo posterior al análisis IA (gates + registro + renovación)
    usando el análisis ya guardado, sin volver a llamar a la IA. Permite corregir
    manualmente el monto, el número de comprobante, es_comprobante o destino_valido
    cuando la IA se equivocó."""
    ia = db.execute(
        select(MensajeIaProcesado).where(MensajeIaProcesado.message_id == id)
    ).scalar_one_or_none()
    if not ia:
        raise HTTPException(status_code=400, detail="Esta imagen aún no fue analizada por la IA")

    previo = _comprobante_por_hash(db, ia.image_hash)
    if previo is not None:
        _marcar_procesada(db, id)
        return ReprocesarOut(es_comprobante=True, comprobante_num=previo.comprobante_num,
                             accion="ya_procesado", detalle=f"Imagen ya procesada para {previo.celular}")

    es_comprobante = payload.es_comprobante_manual if payload.es_comprobante_manual is not None else ia.es_comprobante
    if not es_comprobante:
        raise HTTPException(status_code=400, detail="La IA no identificó esta imagen como un comprobante de pago")

    monto = Decimal(str(payload.monto_manual)) if payload.monto_manual is not None else ia.monto_extraido
    comprobante_num = (payload.comprobante_num_manual or "").strip() or ia.comprobante_num
    if not comprobante_num:
        raise HTTPException(status_code=400, detail="Ingresa el número de comprobante manualmente")

    destino_valido = payload.destino_valido_manual if payload.destino_valido_manual is not None else ia.destino_valido

    # Registrar la corrección para auditoría y dejar el análisis IA consistente
    correccion: dict = {}
    if payload.monto_manual is not None and ia.monto_extraido != monto:
        correccion["monto"] = {"ia": float(ia.monto_extraido) if ia.monto_extraido is not None else None, "manual": float(monto)}
    if payload.es_comprobante_manual is not None and ia.es_comprobante != es_comprobante:
        correccion["es_comprobante"] = {"ia": ia.es_comprobante, "manual": es_comprobante}
    if payload.comprobante_num_manual and payload.comprobante_num_manual.strip() != (ia.comprobante_num or ""):
        correccion["comprobante_num"] = {"ia": ia.comprobante_num, "manual": comprobante_num}
    if payload.destino_valido_manual is not None and ia.destino_valido != destino_valido:
        correccion["destino_valido"] = {"ia": ia.destino_valido, "manual": destino_valido}

    if correccion:
        ia.monto_extraido = monto
        ia.es_comprobante = es_comprobante
        ia.comprobante_num = comprobante_num
        ia.destino_valido = destino_valido
        correccion["usuario"] = user.usuario
        db.commit()

    schema = settings.DATABASE_SCHEMA_2
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', schema):
        raise ValueError(f"Nombre de schema inválido: {schema}")

    phone_local, celular_wp = _resolver_telefono_transaccion(chat_db, schema, id)

    return _finalizar_comprobante(
        db=db,
        id=id,
        user=user,
        phone_local=phone_local,
        celular_wp=celular_wp,
        es_comprobante=True,
        comprobante_num=comprobante_num,
        monto=monto,
        destino_valido=destino_valido,
        numero_destino=ia.numero_destino,
        nombre_destino=ia.nombre_destino,
        image_hash=ia.image_hash,
        origen="procesar_manual_corregido" if correccion else "procesar_sin_ia",
        correccion_manual=correccion or None,
        chat_db=chat_db,
    )



# ── Acción: Reprocesar todas las pendientes de un día ────────────────────────

class ReprocesarTodoOut(BaseModel):
    pendientes: int
    procesados: int
    fecha: str


def _ids_imagenes_por_fecha(chat_db: Session, schema: str, fecha: date) -> set[uuid.UUID]:
    rows = chat_db.execute(text(f"""
        SELECT m.id
        FROM {schema}.messages m
        WHERE m.message_type = 'image'
          AND (m.created_at AT TIME ZONE 'America/Bogota')::date = :fecha
    """), {"fecha": fecha}).mappings().all()
    return {r["id"] for r in rows}


# Acciones que dejan la transacción oculta/resuelta (igual a ACCIONES_FINALES del front)
_ACCIONES_FINALES = {
    "renovado", "cliente_creado", "relampago_registrado", "relampago_personalizado_asignado", "tabla_numerologica_enviada", "rifa_enumerada_pagada",
    "conferencia_registrada", "conferencia_vip_registrada", "ya_procesado",
}


def _procesar_analizados_pendientes(
    db: Session, chat_db: Session, user, fecha: Optional[date],
) -> "ReprocesarTodoOut":
    """Aplica a cada transacción ya analizada por IA y aún NO oculta el mismo
    flujo del botón manual 'Procesar' (usa los datos de IA ya guardados, sin
    volver a llamarla). Las que nunca fueron analizadas se dejan intactas."""
    schema = settings.DATABASE_SCHEMA_2
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', schema):
        raise ValueError(f"Nombre de schema inválido: {schema}")

    ocultos = set(
        db.execute(
            select(TransaccionProcesada.id_externo).where(TransaccionProcesada.estado == False)  # noqa: E712
        ).scalars().all()
    )
    query = select(MensajeIaProcesado)
    if ocultos:
        query = query.where(MensajeIaProcesado.message_id.notin_(ocultos))
    analizados = db.execute(query).scalars().all()

    if fecha is not None:
        ids_fecha = _ids_imagenes_por_fecha(chat_db, schema, fecha)
        analizados = [ia for ia in analizados if ia.message_id in ids_fecha]

    procesados = 0
    for ia in analizados:
        try:
            phone_local, celular_wp = _resolver_telefono_transaccion(chat_db, schema, ia.message_id)
            resultado = _finalizar_comprobante(
                db=db,
                id=ia.message_id,
                user=user,
                phone_local=phone_local,
                celular_wp=celular_wp,
                es_comprobante=ia.es_comprobante,
                comprobante_num=ia.comprobante_num,
                monto=ia.monto_extraido,
                destino_valido=ia.destino_valido,
                numero_destino=ia.numero_destino,
                nombre_destino=ia.nombre_destino,
                image_hash=ia.image_hash,
                origen="procesar_masivo",
                chat_db=chat_db,
                avisar_no_valido_cliente=False,
            )
            if resultado.accion in _ACCIONES_FINALES:
                procesados += 1
        except HTTPException:
            db.rollback()
            continue
        except Exception:
            db.rollback()
            continue

    return ReprocesarTodoOut(
        pendientes=len(analizados),
        procesados=procesados,
        fecha="todas" if fecha is None else str(fecha),
    )


@router.post("/reprocesar-todo", response_model=ReprocesarTodoOut)
def reprocesar_todo_del_dia(
    fecha: Optional[date] = Query(default=None, description="Fecha YYYY-MM-DD (default: hoy en Colombia)"),
    db: Session = Depends(get_db),
    chat_db: Session = Depends(get_chat_db),
    user=Depends(require_admin),
):
    """Aplica 'Procesar' (sin volver a llamar IA) a todas las transacciones del
    día ya analizadas y aún no ocultas."""
    if fecha is None:
        fecha = datetime.now(COL_TZ).date()
    return _procesar_analizados_pendientes(db, chat_db, user, fecha=fecha)


@router.post("/reprocesar-todas-fechas", response_model=ReprocesarTodoOut)
def reprocesar_todas_las_fechas(
    db: Session = Depends(get_db),
    chat_db: Session = Depends(get_chat_db),
    user=Depends(require_admin),
):
    """Igual que reprocesar-todo, pero sin filtrar por fecha: aplica 'Procesar'
    a todas las transacciones ya analizadas y aún no ocultas, de cualquier día."""
    return _procesar_analizados_pendientes(db, chat_db, user, fecha=None)


class OcultarYaProcesadosOut(BaseModel):
    revisados: int
    ocultados: int


@router.post("/ocultar-ya-procesados", response_model=OcultarYaProcesadosOut)
def ocultar_ya_procesados(
    db: Session = Depends(get_db),
    user=Depends(require_admin),
):
    """Barrido único: oculta las transacciones que ya están analizadas y cuyo
    comprobante_num/image_hash ya existe en comprobantes_vip, pero que por el
    hueco anterior (chequear/registrar/renovar) nunca se marcaron como ocultas."""
    ya_ocultos = set(
        db.execute(
            select(TransaccionProcesada.id_externo).where(TransaccionProcesada.estado == False)  # noqa: E712
        ).scalars().all()
    )
    query = select(MensajeIaProcesado)
    if ya_ocultos:
        query = query.where(MensajeIaProcesado.message_id.notin_(ya_ocultos))
    analizados = db.execute(query).scalars().all()

    ocultados = 0
    for ia in analizados:
        duplicado = None
        if ia.comprobante_num:
            duplicado = db.execute(
                select(ComprobanteVip).where(ComprobanteVip.comprobante_num == ia.comprobante_num)
            ).scalar_one_or_none()
        if duplicado is None and ia.image_hash:
            duplicado = db.execute(
                select(ComprobanteVip).where(ComprobanteVip.image_hash == ia.image_hash)
            ).scalars().first()
        if duplicado is not None:
            _marcar_procesada(db, ia.message_id)
            ocultados += 1

    db.add(AuditLog(
        platform_user_id=user.id,
        usuario=user.usuario,
        action="OCULTAR_YA_PROCESADOS",
        entity="transacciones",
        entity_id="barrido",
        detail={"revisados": len(analizados), "ocultados": ocultados},
    ))
    db.commit()

    return OcultarYaProcesadosOut(revisados=len(analizados), ocultados=ocultados)


# ── Acción: Renovar suscripción ───────────────────────────────────────────────

@router.post("/{id}/renovar")
def renovar_desde_transaccion(
    id: uuid.UUID,
    db: Session = Depends(get_db),
    chat_db: Session = Depends(get_chat_db),
    user=Depends(require_admin),
):
    schema = settings.DATABASE_SCHEMA_2
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', schema):
        raise ValueError(f"Nombre de schema inválido: {schema}")

    phone_orig = _get_phone_from_chat(chat_db, schema, id)
    if not phone_orig:
        raise HTTPException(status_code=404, detail="Mensaje no encontrado en la BD de chat")

    phone_local = _strip_country_code(phone_orig)
    if not _is_valid_local_phone(phone_local):
        raise HTTPException(status_code=400, detail="No se pudo resolver un celular valido desde el identificador del chat")
    celular_wp = re.sub(r"\D", "", phone_orig) or f"57{phone_local}"

    # ── Validar evidencia mínima del comprobante ──────────────────────────────
    # Para renovar desde transacciones exigimos que el análisis IA exista y
    # contenga tanto número de comprobante como hash de imagen.
    ia_registro = db.execute(
        select(MensajeIaProcesado).where(MensajeIaProcesado.message_id == id)
    ).scalar_one_or_none()

    if not ia_registro:
        raise HTTPException(
            status_code=400,
            detail="Debes chequear o reprocesar la imagen antes de renovar",
        )

    previo = _comprobante_por_hash(db, ia_registro.image_hash)
    if previo is not None:
        _marcar_procesada(db, id)
        raise HTTPException(status_code=409, detail=f"Imagen ya procesada para el celular {previo.celular}")

    if not ia_registro.comprobante_num:
        raise HTTPException(
            status_code=400,
            detail="No se puede renovar: falta número de comprobante en el análisis IA",
        )

    if not ia_registro.image_hash:
        raise HTTPException(
            status_code=400,
            detail="No se puede renovar: falta hash de imagen en el análisis IA",
        )

    # ── Chequeo de comprobante duplicado ──────────────────────────────────────
    # Si ya existe por número o por hash, no debe renovar de nuevo.
    duplicado = db.execute(
        select(ComprobanteVip).where(
            ComprobanteVip.comprobante_num == ia_registro.comprobante_num
        )
    ).scalar_one_or_none()
    if duplicado is None:
        duplicado = db.execute(
            select(ComprobanteVip).where(
                ComprobanteVip.image_hash == ia_registro.image_hash
            )
        ).scalars().first()
    if duplicado:
        _marcar_procesada(db, id)
        raise HTTPException(
            status_code=409,
            detail=f"El comprobante '{ia_registro.comprobante_num}' ya fue procesado anteriormente para el celular {duplicado.celular}",
        )

    # ── Registrar el comprobante YA — el dinero nunca se puede perder, pase lo
    # que pase después (cliente inexistente, tipo incorrecto, etc.) ───────────
    db.add(ComprobanteVip(
        comprobante_num=ia_registro.comprobante_num,
        celular=phone_local,
        monto=ia_registro.monto_extraido or 0,
        descripcion="pago vip",
        message_id=id,
        image_hash=ia_registro.image_hash,
    ))
    db.commit()
    _marcar_procesada(db, id)

    # ── Renovar cliente existente, o crear uno nuevo VIP si no existe ─────────
    cliente = db.execute(
        select(Cliente).where(Cliente.celular == phone_local)
    ).scalar_one_or_none()

    if cliente:
        if cliente.tipo_cliente != 1:
            raise HTTPException(
                status_code=400,
                detail=f"Comprobante registrado, pero el cliente {phone_local} es tipo {cliente.tipo_cliente} y no se puede renovar",
            )
        nueva, era_vip = renovar_cliente(
            db=db,
            cliente=cliente,
            platform_user_id=user.id,
            usuario=user.usuario,
            audit_action="RENOVAR_TRANSACCION",
            audit_entity="transacciones",
            audit_entity_id=str(id),
        )
        db.commit()
        if not era_vip:
            from app.core.live_events import publish_event
            publish_event("nuevo_vip", {"nombre": cliente.nombre})
        return {"ok": True, "cliente": cliente.nombre, "nueva_fin": nueva.fin.isoformat()}

    # Cliente nuevo VIP (mismo flujo que en _finalizar_comprobante)
    from dateutil.relativedelta import relativedelta
    from app.models.cuenta_vip import acumular_cuenta_vip
    from app.models.suscripcion import Suscripcion
    from app.services.numbers import (
        assign_number, notificar_codigo_asignado,
        notificar_nuevo_numero_vip,
    )
    _seq = db.execute(text("SELECT nextval('seq_vip_codigo')")).scalar()
    codigo_vip = f"{_seq:05d}"
    now = datetime.now(timezone.utc)
    nuevo = Cliente(
        id=uuid.uuid4(),
        nombre=phone_local,
        celular=phone_local,
        codigo_pais="57",
        vip=True,
        enabled=True,
        tipo_cliente=1,
        codigo_vip=codigo_vip,
        saldo=0,
        registro_completado=False,
    )
    db.add(nuevo)
    db.flush()
    db.add(Suscripcion(cliente_id=nuevo.id, inicio=now, fin=now + relativedelta(months=1), activa=True))
    acumular_cuenta_vip(db)
    vip_num = assign_number(db, nuevo.id, "vip")
    db.flush()
    db.commit()
    notificar_nuevo_numero_vip(celular_wp, vip_num.number, vip_num.valid_until)
    notificar_codigo_asignado(celular_wp, 1, codigo_vip)
    from app.core.live_events import publish_event
    publish_event("nuevo_cliente", {"nombre": nuevo.nombre})
    return {"ok": True, "cliente": nuevo.nombre, "cliente_creado": True}


# ── Acción: Enviar mensaje WhatsApp ──────────────────────────────────────────

class MensajePayload(BaseModel):
    texto: str


@router.post("/{id}/mensaje")
def enviar_mensaje_transaccion(
    id: uuid.UUID,
    payload: MensajePayload,
    db: Session = Depends(get_db),
    chat_db: Session = Depends(get_chat_db),
    _user=Depends(require_admin),
):
    if not settings.WHATSAPP_CONTACTO_TRANSACCIONES:
        raise HTTPException(status_code=503, detail="WHATSAPP_CONTACTO_TRANSACCIONES no configurado")

    schema = settings.DATABASE_SCHEMA_2
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', schema):
        raise ValueError(f"Nombre de schema inválido: {schema}")

    phone_orig = _get_phone_from_chat(chat_db, schema, id)
    if not phone_orig:
        raise HTTPException(status_code=404, detail="Mensaje no encontrado en la BD de chat")

    numero_dest = re.sub(r"\D", "", phone_orig)
    if not numero_dest:
        raise HTTPException(status_code=400, detail="No se pudo resolver un numero de destino para WhatsApp")
    _push_notif("contacto_transacciones", numero_dest, {"texto": payload.texto})
    return {"ok": True}
