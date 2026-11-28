import logging
import uuid

from sqlalchemy.exc import IntegrityError

from app.database import SessionLocal
from app.models.comprobante_aviso import ComprobanteAviso
from app.services.notification_queue import push

logger = logging.getLogger(__name__)

# Una sola línea por razón: Meta no admite saltos de línea en el parámetro de una plantilla.
RAZONES = {
    "no_es_comprobante": "La imagen no parece un comprobante de pago. Si es un pago, envía la captura completa del comprobante.",
    "destino_invalido": "No pudimos confirmar que el pago se hizo a nuestra cuenta autorizada. Verifica el destino o escribe que deseas hablar con un asesor.",
    "monto_incorrecto": "Comprobante válido, pero no corresponde a los montos de las campañas activas y no pudimos procesarlo automáticamente. Escribe que deseas hablar con un asesor.",
    "sin_numero": "No se ve el número de comprobante. Envía la foto de nuevo con el número legible.",
    "ya_procesado": "Este comprobante ya fue procesado anteriormente.",
    "sin_boletas": "Comprobante válido, pero no encontramos boletas por pagar en tu número. Escribe que deseas hablar con un asesor.",
    "requiere_asesor": "Comprobante válido, pero no pudimos procesarlo automáticamente. Escribe que deseas hablar con un asesor.",
}


def _avisar(message_id: uuid.UUID, tipo: str, tipo_cola: str, celular_wp: str, params: dict, detalle: str) -> bool:
    """Encola el aviso una sola vez por transacción y resultado. Nunca interrumpe el proceso del pago."""
    try:
        db = SessionLocal()
        try:
            db.add(ComprobanteAviso(message_id=message_id, tipo=tipo, detalle=detalle[:300]))
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                return False  # ya se avisó este resultado

            if push(tipo_cola, celular_wp, params):
                return True
            # Redis no aceptó el aviso: se libera para poder reintentarlo.
            db.query(ComprobanteAviso).filter_by(message_id=message_id, tipo=tipo).delete()
            db.commit()
            return False
        finally:
            db.close()
    except Exception:
        logger.warning("No se pudo avisar el comprobante %s (%s)", message_id, tipo, exc_info=True)
        return False


def avisar_procesado(message_id: uuid.UUID, celular_wp: str, proceso: str) -> bool:
    return _avisar(message_id, "procesado", "comprobante_procesado", celular_wp, {"proceso": proceso}, proceso)


def avisar_no_valido(message_id: uuid.UUID, celular_wp: str, clave: str) -> bool:
    razon = RAZONES.get(clave, RAZONES["requiere_asesor"])
    return _avisar(message_id, "no_valido", "comprobante_no_valido", celular_wp, {"razon": razon}, clave)
