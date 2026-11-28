import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class VipMasivoLote(Base):
    __tablename__ = "vip_masivo_lotes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    usuario: Mapped[str] = mapped_column(String(100), nullable=False)
    archivo: Mapped[str] = mapped_column(String(200), nullable=False)
    dias: Mapped[int] = mapped_column(Integer, nullable=False)
    enviar_bienvenida: Mapped[bool] = mapped_column(default=True, nullable=False)
    estado: Mapped[str] = mapped_column(String(12), nullable=False, default="cargado")
    total_filas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    validas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    invalidas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicadas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    invalidas_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class VipMasivoRegistro(Base):
    __tablename__ = "vip_masivo_registros"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lote_id: Mapped[int] = mapped_column(ForeignKey("vip_masivo_lotes.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    celular: Mapped[str] = mapped_column(String(15), nullable=False)
    celular_local: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    nombre: Mapped[str | None] = mapped_column(String(150), nullable=True)
    cliente_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    suscripcion_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("suscripciones.id", ondelete="SET NULL"), nullable=True, index=True)
    suscripcion_inicio: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    suscripcion_fin: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    estado: Mapped[str] = mapped_column(String(24), nullable=False, default="pendiente")
    notificacion_encolada: Mapped[bool] = mapped_column(default=False, nullable=False)
    origen_asignacion: Mapped[str | None] = mapped_column(String(12), nullable=True)  # automatico | bienvenida
    respondio_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)

    __table_args__ = (UniqueConstraint("lote_id", "celular_local", name="uq_vip_masivo_lote_celular"),)
