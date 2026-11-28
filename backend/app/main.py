from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.routers import auth
from app.routers import numerologia
from app.routers import admin_auth
from app.routers import admin_clientes
from app.routers import admin_usuarios
from app.routers import admin_audit
from app.routers import admin_historico
from app.routers import admin_suscripciones
from app.routers import admin_loterias
from app.routers import admin_dashboard
from app.routers import admin_banners
from app.routers import admin_contactos
from app.routers import admin_vip
from app.routers import admin_live
from app.routers import banners
from app.routers import public_loterias
from app.routers import aliados
from app.routers import admin_rifas
from app.routers import rifas
from app.routers import admin_transacciones
from app.routers import admin_comprobantes
from app.routers import admin_servicios
from app.routers import admin_tabla_numerologica
from app.routers import admin_rifa_enumerada
from app.routers import admin_vip_masivo
from app.services import rifa_enumerada
from app.services import rifa_enumerada_solicitudes
from app.services import vip_masivo
from app.services import vip_masivo_solicitudes
from app.core import scheduler
from app.core import notification_worker


@asynccontextmanager
async def lifespan(app: FastAPI):
    scheduler.start()
    notification_worker.start()
    rifa_enumerada.reanudar_lotes()
    rifa_enumerada_solicitudes.start()
    rifa_enumerada_solicitudes.reanudar_entregas()
    vip_masivo.reanudar_lotes()
    vip_masivo_solicitudes.start()
    yield
    scheduler.stop()
    notification_worker.stop()
    rifa_enumerada_solicitudes.stop()
    vip_masivo_solicitudes.stop()


app = FastAPI(title="Mauricio Velez API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(numerologia.router)
app.include_router(admin_auth.router)
app.include_router(admin_clientes.router)
app.include_router(admin_usuarios.router)
app.include_router(admin_audit.router)
app.include_router(admin_historico.router)
app.include_router(admin_suscripciones.router)
app.include_router(admin_loterias.router)
app.include_router(admin_dashboard.router)
app.include_router(admin_banners.router)
app.include_router(admin_banners.public_router)
app.include_router(admin_contactos.router)
app.include_router(admin_vip.router)
app.include_router(admin_live.router)
app.include_router(banners.router)
app.include_router(public_loterias.router)
app.include_router(aliados.router)
app.include_router(admin_rifas.router)
app.include_router(rifas.router)
app.include_router(admin_transacciones.router)
app.include_router(admin_comprobantes.router)
app.include_router(admin_servicios.router)
app.include_router(admin_tabla_numerologica.router)
app.include_router(admin_tabla_numerologica.public_router)
app.include_router(admin_rifa_enumerada.router)
app.include_router(admin_vip_masivo.router)


@app.get("/health")
def health():
    return {"status": "ok"}
