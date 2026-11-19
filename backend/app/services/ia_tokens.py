import logging

from app.core.config import settings
from app.database import SessionLocal
from app.models.ia_token_uso import IaTokenUso

logger = logging.getLogger(__name__)


def registrar_uso(response, origen: str) -> None:
    """Guarda los tokens de la respuesta de Azure OpenAI; nunca interrumpe el análisis."""
    try:
        uso = getattr(response, "usage", None)
        if uso is None:
            return
        db = SessionLocal()
        try:
            db.add(IaTokenUso(
                origen=origen[:30],
                modelo=(settings.AZURE_OPENAI_DEPLOYMENT or "")[:100],
                tokens_in=uso.prompt_tokens or 0,
                tokens_out=uso.completion_tokens or 0,
                tokens_total=uso.total_tokens or 0,
            ))
            db.commit()
        finally:
            db.close()
    except Exception:
        logger.warning("No se pudo registrar el uso de tokens de la IA", exc_info=True)
