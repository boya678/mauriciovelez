"""
Servicio compartido de asignación de números.
Usado por: auth.py (primer número free), admin_clientes.py (primer número vip),
           scheduler.py (cron nocturno de reasignación).
"""
import logging
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from app.models.numbers import Number
from app.models.numbers_historic import NumberHistoric
from app.models.numbers_users import NumberUser

# Valores de fallback si la tabla parametros no tiene el dato
VIGENCIA_FREE = 10  # días
VIGENCIA_VIP = 3    # días
_EPOCH_DEFAULT = date(2026, 1, 1)

logger = logging.getLogger(__name__)


def _get_ciclo_param(db: Session, num_type: str) -> tuple[int, date]:
    """Devuelve (vigencia_días, epoch) leyendo la tabla parametros."""
    from app.models.parametro import Parametro

    vigencia_default = VIGENCIA_VIP if num_type == "vip" else VIGENCIA_FREE

    p_vig = db.get(Parametro, f"vigencia_{num_type}")
    vigencia = int(p_vig.valor) if p_vig else vigencia_default

    p_epoch = db.get(Parametro, "epoch_numeros")
    epoch = date.fromisoformat(p_epoch.valor) if p_epoch else _EPOCH_DEFAULT

    return vigencia, epoch


def calc_valid_until(vigencia: int, epoch: date, today: date) -> date:
    """Calcula el fin del ciclo actual: epoch + (ciclo+1)*vigencia."""
    days_since = (today - epoch).days
    cycle = days_since // vigencia
    return epoch + timedelta(days=(cycle + 1) * vigencia)


def notificar_nuevo_numero_vip(celular: str, numero: str, valid_until: date) -> None:
    """Encola notificación WhatsApp VIP de nuevo número."""
    from app.services.notification_queue import push
    push("nuevo_numero_vip", celular, {"numero": numero, "valid_until": valid_until})


def notificar_nuevo_numero_free(celular: str, numero: str, valid_until: date) -> None:
    """Encola notificación WhatsApp free de nuevo número."""
    from app.services.notification_queue import push
    push("nuevo_numero_free", celular, {"numero": numero, "valid_until": valid_until})


def notificar_codigo_asignado(celular: str, tipo_cliente: int, codigo_vip: str) -> None:
    """Encola notificación WhatsApp con el código asignado (tipo 1 = VIP, tipo 3 = Embajador)."""
    from app.services.notification_queue import push
    push("codigo_cliente", celular, {"tipo_cliente": tipo_cliente, "codigo_vip": codigo_vip})


def assign_number(
    db: Session, id_user: uuid.UUID, num_type: str, vigencia_dias: int | None = None,
) -> NumberUser:
    """
    Asigna un número del pool al usuario para el tipo dado respetando ciclos fijos.
    - El valid_until es siempre el fin del ciclo global (epoch + N*vigencia).
    - Borra la asignación anterior del mismo tipo.
    - Tipo 'relampago' (pago): vigencia_dias corridos desde hoy, sin borrar los anteriores.
    - Selecciona el siguiente número disponible en orden secuencial (order_index ASC).
    - Si el pool está vacío, resetea todos a disponibles y vuelve desde el inicio.
    - Registra en numbers_historic.
    - Hace flush pero NO commit (responsabilidad del llamador).
    """
    today = datetime.now(ZoneInfo("America/Bogota")).date()
    # Evita que dos transacciones tomen el mismo número del pool (se libera al commit).
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(7311001)"))
    if num_type == "relampago":
        valid_until = today + timedelta(days=max(1, vigencia_dias or 1) - 1)
    else:
        vigencia, epoch = _get_ciclo_param(db, num_type)
        valid_until = calc_valid_until(vigencia, epoch, today)

        # Eliminar asignación anterior del mismo tipo
        db.execute(
            delete(NumberUser).where(
                NumberUser.id_user == id_user,
                NumberUser.type == num_type,
            )
        )
        db.flush()

    # Obtener el siguiente número disponible en orden secuencial
    selected = db.execute(
        select(Number)
        .where(Number.assigned.is_(False))
        .order_by(Number.order_index.asc())
        .limit(1)
    ).scalar_one_or_none()

    if selected is None:
        # Resetear pool completo y volver desde el inicio
        db.execute(update(Number).values(assigned=False))
        db.flush()
        selected = db.execute(
            select(Number)
            .where(Number.assigned.is_(False))
            .order_by(Number.order_index.asc())
            .limit(1)
        ).scalar_one_or_none()

    # Marcar el número del pool como ocupado
    selected.assigned = True
    final_number = selected.number  # ya son 4 dígitos directamente del Excel

    assignment = NumberUser(
        number=final_number,
        id_user=id_user,
        date_assigned=today,
        valid_until=valid_until,
        type=num_type,
    )
    db.add(assignment)

    # Histórico
    db.add(NumberHistoric(number=final_number, id_user=id_user, date=today, type=num_type))

    db.flush()
    return assignment
