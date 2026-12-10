import io
import json
from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

import openpyxl
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.admin_security import require_admin
from app.core.config import settings
from app.database import get_db
from app.models.audit_log import AuditLog
from app.models.cliente import Cliente
from app.models.loteria_resultado import LoteriaResultado
from app.models.numero_acierto import NumeroAcierto
from app.models.numbers_historic import NumberHistoric
from app.models.suscripcion import Suscripcion
from app.models.vip_masivo import VipMasivoLote, VipMasivoRegistro
from app.services.rifa_enumerada_util import leer_celulares
from app.services.servicios_config import get_vip_masivo_dias, set_vip_masivo_dias
from app.services.vip_masivo import iniciar_lote

router = APIRouter(prefix="/admin/servicios/vip-masivo", tags=["Admin Servicios"])
COL_TZ = ZoneInfo("America/Bogota")
MAX_EXCEL_BYTES = 5 * 1024 * 1024
MAX_VISIBLE_INVALIDAS = 50


class ConfigOut(BaseModel):
    dias: int


class ConfigIn(BaseModel):
    dias: int = Field(ge=1, le=365)


class InvalidRow(BaseModel):
    fila: int
    valor: str


class LoteOut(BaseModel):
    id: int
    archivo: str
    estado: str
    dias: int
    enviar_bienvenida: bool
    total_filas: int
    validas: int
    invalidas: int
    duplicadas: int
    creados: int
    activados: int
    omitidos_vip_activo: int
    errores: int
    invitados: int
    invalidas_detalle: list[InvalidRow]


def _lote_out(db: Session, lote: VipMasivoLote) -> LoteOut:
    estados = dict(
        db.execute(
            select(VipMasivoRegistro.estado, func.count())
            .where(VipMasivoRegistro.lote_id == lote.id)
            .group_by(VipMasivoRegistro.estado)
        ).all()
    )
    return LoteOut(
        id=lote.id,
        archivo=lote.archivo,
        estado=lote.estado,
        dias=lote.dias,
        enviar_bienvenida=lote.enviar_bienvenida,
        total_filas=lote.total_filas,
        validas=lote.validas,
        invalidas=lote.invalidas,
        duplicadas=lote.duplicadas,
        creados=estados.get("vip_creado", 0),
        activados=estados.get("vip_activado", 0),
        omitidos_vip_activo=estados.get("vip_activo_omitido", 0),
        errores=estados.get("error", 0),
        invitados=estados.get("invitado", 0),
        invalidas_detalle=[InvalidRow(**row) for row in json.loads(lote.invalidas_json or "[]")],
    )


@router.get("/config", response_model=ConfigOut)
def get_config(db: Session = Depends(get_db), _user=Depends(require_admin)):
    return ConfigOut(dias=get_vip_masivo_dias(db))


@router.put("/config", response_model=ConfigOut)
def put_config(payload: ConfigIn, db: Session = Depends(get_db), user=Depends(require_admin)):
    dias = set_vip_masivo_dias(db, payload.dias)
    db.add(AuditLog(
        platform_user_id=user.id,
        usuario=user.usuario,
        action="UPDATE",
        entity="servicios.vip_masivo",
        entity_id="config",
        detail={"dias": dias},
    ))
    db.commit()
    return ConfigOut(dias=dias)


@router.post("/lote", response_model=LoteOut)
def cargar_excel(
    archivo: UploadFile = File(...),
    dias: Optional[int] = None,
    bienvenida: bool = True,
    db: Session = Depends(get_db),
    user=Depends(require_admin),
):
    contenido = archivo.file.read()
    if len(contenido) > MAX_EXCEL_BYTES:
        raise HTTPException(status_code=400, detail="El Excel no puede superar 5 MB")
    try:
        datos = leer_celulares(contenido)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=400, detail="No se pudo leer el Excel; debe ser .xlsx")
    if not datos["validas"]:
        raise HTTPException(status_code=400, detail="No hay celulares válidos en la primera columna")
    dias_lote = get_vip_masivo_dias(db) if dias is None else dias
    if not 1 <= dias_lote <= 365:
        raise HTTPException(status_code=400, detail="Los días deben estar entre 1 y 365")

    lote = VipMasivoLote(
        usuario=user.usuario,
        archivo=(archivo.filename or "beneficiarios.xlsx")[:200],
        dias=dias_lote,
        enviar_bienvenida=bienvenida,
        estado="cargado",
        total_filas=datos["total_filas"],
        validas=len(datos["validas"]),
        invalidas=len(datos["invalidas"]),
        duplicadas=datos["duplicadas"],
        invalidas_json=json.dumps(datos["invalidas"][:MAX_VISIBLE_INVALIDAS]),
    )
    db.add(lote)
    db.flush()
    db.add_all([
        VipMasivoRegistro(
            lote_id=lote.id,
            celular=celular,
            celular_local=celular[-10:],
            estado="pendiente",
        )
        for celular in datos["validas"]
    ])
    db.add(AuditLog(
        platform_user_id=user.id,
        usuario=user.usuario,
        action="CREATE",
        entity="servicios.vip_masivo",
        entity_id=str(lote.id),
        detail={"archivo": lote.archivo, "validas": lote.validas, "invalidas": lote.invalidas, "dias": lote.dias, "bienvenida": lote.enviar_bienvenida},
    ))
    db.commit()
    db.refresh(lote)
    return _lote_out(db, lote)


@router.get("/lote/ultimo", response_model=Optional[LoteOut])
def ultimo_lote(db: Session = Depends(get_db), _user=Depends(require_admin)):
    lote = db.execute(select(VipMasivoLote).order_by(VipMasivoLote.id.desc()).limit(1)).scalar_one_or_none()
    return _lote_out(db, lote) if lote else None


@router.get("/lote/{lote_id}", response_model=LoteOut)
def get_lote(lote_id: int, db: Session = Depends(get_db), _user=Depends(require_admin)):
    lote = db.get(VipMasivoLote, lote_id)
    if lote is None:
        raise HTTPException(status_code=404, detail="Lote no encontrado")
    return _lote_out(db, lote)


@router.post("/lote/{lote_id}/procesar", response_model=LoteOut)
def procesar_lote(lote_id: int, db: Session = Depends(get_db), user=Depends(require_admin)):
    lote = db.get(VipMasivoLote, lote_id)
    if lote is None:
        raise HTTPException(status_code=404, detail="Lote no encontrado")
    if lote.estado != "cargado":
        raise HTTPException(status_code=409, detail="Este lote ya se procesó o está en proceso")
    if db.execute(select(VipMasivoLote.id).where(VipMasivoLote.estado == "procesando").limit(1)).first():
        raise HTTPException(status_code=409, detail="Ya hay un envío VIP masivo en proceso")
    faltantes = [
        nombre for nombre, valor in (
            ("WHATSAPP_TEMPLATE_NOTIFICACION_VIP_MASIVO", settings.WHATSAPP_TEMPLATE_NOTIFICACION_VIP_MASIVO or not lote.enviar_bienvenida),
            ("WHATSAPP_TOKEN", settings.WHATSAPP_TOKEN),
            ("WHATSAPP_PHONE_ID", settings.WHATSAPP_PHONE_ID),
        ) if not valor
    ]
    if faltantes:
        raise HTTPException(status_code=503, detail=f"Falta configurar: {', '.join(faltantes)}")

    lote.estado = "procesando"
    db.add(AuditLog(
        platform_user_id=user.id,
        usuario=user.usuario,
        action="UPDATE",
        entity="servicios.vip_masivo",
        entity_id=str(lote.id),
        detail={"procesar": True, "dias": lote.dias},
    ))
    db.commit()
    iniciar_lote(lote.id)
    return _lote_out(db, lote)


class GanadoresOut(BaseModel):
    total: int


def _clientes_masivos_ganadores_activos(db: Session) -> list:
    """Clientes con VIP masivo activo que ya acertaron dentro de su suscripción masiva y sin suscripción normal activa."""
    ahora = datetime.now(timezone.utc)
    ganadores = set(db.execute(
        select(VipMasivoRegistro.cliente_id)
        .join(NumberHistoric, NumberHistoric.id_user == VipMasivoRegistro.cliente_id)
        .join(NumeroAcierto, NumeroAcierto.historic_id == NumberHistoric.id)
        .join(LoteriaResultado, LoteriaResultado.id == NumeroAcierto.resultado_id)
        .where(
            VipMasivoRegistro.cliente_id.is_not(None),
            VipMasivoRegistro.suscripcion_inicio.is_not(None),
            VipMasivoRegistro.suscripcion_fin.is_not(None),
            LoteriaResultado.fecha >= func.date(func.timezone("America/Bogota", VipMasivoRegistro.suscripcion_inicio)),
            LoteriaResultado.fecha <= func.date(func.timezone("America/Bogota", VipMasivoRegistro.suscripcion_fin)),
        )
        .distinct()
    ).scalars().all())
    if not ganadores:
        return []
    activas = db.execute(
        select(Suscripcion.cliente_id, Suscripcion.origen)
        .where(Suscripcion.cliente_id.in_(ganadores), Suscripcion.activa.is_(True), Suscripcion.fin >= ahora)
    ).all()
    con_masiva = {c for c, origen in activas if origen == "vip_masivo"}
    con_normal = {c for c, origen in activas if origen != "vip_masivo"}
    return list(con_masiva - con_normal)


@router.get("/ganadores/preview", response_model=GanadoresOut)
def ganadores_preview(db: Session = Depends(get_db), _user=Depends(require_admin)):
    return GanadoresOut(total=len(_clientes_masivos_ganadores_activos(db)))


@router.post("/ganadores/terminar-vip", response_model=GanadoresOut)
def terminar_vip_ganadores(db: Session = Depends(get_db), user=Depends(require_admin)):
    """Termina el VIP masivo de quienes ya ganaron, igual que un vencimiento normal (vip y cuenta inhabilitados)."""
    ids = _clientes_masivos_ganadores_activos(db)
    if not ids:
        return GanadoresOut(total=0)
    ahora = datetime.now(timezone.utc)
    db.execute(
        update(Suscripcion)
        .where(
            Suscripcion.cliente_id.in_(ids),
            Suscripcion.origen == "vip_masivo",
            Suscripcion.activa.is_(True),
            Suscripcion.fin >= ahora,
        )
        .values(activa=False, fin=ahora)
    )
    db.execute(update(Cliente).where(Cliente.id.in_(ids)).values(vip=False, enabled=False))
    db.add(AuditLog(
        platform_user_id=user.id,
        usuario=user.usuario,
        action="UPDATE",
        entity="servicios.vip_masivo",
        entity_id="terminar_vip_ganadores",
        detail={"total": len(ids)},
    ))
    db.commit()
    return GanadoresOut(total=len(ids))


def _fecha(valor):
    return valor.astimezone(COL_TZ).strftime("%d/%m/%Y %H:%M") if valor else ""


def _tipo_asignacion(registro) -> str:
    if registro.origen_asignacion == "bienvenida":
        return "Por mensaje de bienvenida"
    if registro.origen_asignacion == "automatico":
        return "Automático"
    return "Invitado, sin respuesta" if registro.estado == "invitado" else ""


@router.get("/exportar")
def exportar_registro(db: Session = Depends(get_db), _user=Depends(require_admin)):
    registros = db.execute(
        select(VipMasivoRegistro, VipMasivoLote, Cliente)
        .join(VipMasivoLote, VipMasivoLote.id == VipMasivoRegistro.lote_id)
        .outerjoin(Cliente, Cliente.id == VipMasivoRegistro.cliente_id)
        .order_by(VipMasivoRegistro.created_at, VipMasivoRegistro.id)
    ).all()
    client_ids = {registro.cliente_id for registro, _, _ in registros if registro.cliente_id}
    renovaciones: dict = {}
    if client_ids:
        for cliente_id, creada in db.execute(
            select(Suscripcion.cliente_id, Suscripcion.created_at)
            .where(Suscripcion.cliente_id.in_(client_ids), Suscripcion.origen == "normal")
        ).all():
            renovaciones.setdefault(cliente_id, []).append(creada)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Beneficiarios"
    ws.append([
        "Fecha proceso", "Lote", "Archivo", "Celular", "Nombre", "Días VIP",
        "Estado", "Suscripción desde", "Suscripción hasta", "Renovó por flujo normal", "Fecha renovación normal",
        "Notificación encolada", "Error", "Bienvenida activada en el lote", "Tipo de asignación", "Fecha respuesta",
    ])
    clientes_export = []
    for registro, lote, cliente in registros:
        fechas = [f for f in renovaciones.get(registro.cliente_id, []) if registro.suscripcion_inicio and f > registro.suscripcion_inicio]
        fecha_renovacion = min(fechas) if fechas else None
        ws.append([
            _fecha(registro.created_at), lote.id, lote.archivo, registro.celular,
            cliente.nombre if cliente else registro.nombre or "", lote.dias, registro.estado,
            _fecha(registro.suscripcion_inicio),
            _fecha(registro.suscripcion_fin),
            "Sí" if fecha_renovacion else "No",
            _fecha(fecha_renovacion), "Sí" if registro.notificacion_encolada else "No", registro.error or "",
            "Sí" if lote.enviar_bienvenida else "No",
            _tipo_asignacion(registro), _fecha(registro.respondio_at),
        ])
        if registro.cliente_id and registro.suscripcion_inicio and registro.suscripcion_fin:
            clientes_export.append(registro)

    ws2 = wb.create_sheet("Aciertos")
    ws2.append(["Celular", "Nombre", "Lote", "Fecha del acierto", "Lotería", "Resultado", "Número", "Tipo acierto"])
    if clientes_export:
        aciertos = db.execute(
            select(VipMasivoRegistro.celular, VipMasivoRegistro.nombre, VipMasivoRegistro.lote_id,
                   LoteriaResultado.fecha, LoteriaResultado.loteria, LoteriaResultado.resultado,
                   NumberHistoric.number, NumeroAcierto.tipo)
            .join(NumberHistoric, NumberHistoric.id_user == VipMasivoRegistro.cliente_id)
            .join(NumeroAcierto, NumeroAcierto.historic_id == NumberHistoric.id)
            .join(LoteriaResultado, LoteriaResultado.id == NumeroAcierto.resultado_id)
            .where(
                VipMasivoRegistro.suscripcion_inicio.is_not(None),
                VipMasivoRegistro.suscripcion_fin.is_not(None),
                LoteriaResultado.fecha >= func.date(func.timezone("America/Bogota", VipMasivoRegistro.suscripcion_inicio)),
                LoteriaResultado.fecha <= func.date(func.timezone("America/Bogota", VipMasivoRegistro.suscripcion_fin)),
            )
            .order_by(VipMasivoRegistro.id, LoteriaResultado.fecha, LoteriaResultado.loteria)
        ).all()
        for celular, nombre, lote_id, fecha, loteria, resultado, numero, tipo in aciertos:
            ws2.append([celular, nombre or "", lote_id, fecha.strftime("%d/%m/%Y"), loteria, resultado, numero, tipo])
            ws2.cell(row=ws2.max_row, column=7).number_format = "@"

    salida = io.BytesIO()
    wb.save(salida)
    salida.seek(0)
    nombre = datetime.now(COL_TZ).strftime("vip_masivo_%Y%m%d_%H%M.xlsx")
    return StreamingResponse(
        salida,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={nombre}"},
    )
