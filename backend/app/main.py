from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .controller import controller
from .schemas import StartBotRequest

@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    controller.shutdown(timeout=25.0)


app = FastAPI(
    title="Binance Futures Bot API",
    version="1.0.0",
    description="API privada para controlar el motor de trading Binance USDⓈ-M Futures.",
    lifespan=lifespan,
)

# El panel utiliza un proxy server-side de Next.js. No necesita llamadas CORS desde el navegador.
# Se deja CORS local habilitable para pruebas directas puntuales.
if settings.app_env == "development":
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000"],
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )

bearer = HTTPBearer(auto_error=False)


def require_api_token(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    expected = settings.api_access_token.strip()
    if not expected:
        raise HTTPException(status_code=503, detail="API_ACCESS_TOKEN no está configurado en el servidor.")
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No autorizado.")
    import hmac
    if not hmac.compare_digest(credentials.credentials, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No autorizado.")
    return True


@app.get("/health")
def health():
    return {"ok": True, "service": "binance-futures-bot-api"}


@app.get("/bot/status", dependencies=[Depends(require_api_token)])
def bot_status():
    return controller.status()


@app.post("/bot/start", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(require_api_token)])
def start_bot(payload: StartBotRequest):
    try:
        controller.start(payload.to_engine_config())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"accepted": True, "message": "Bot iniciado. Revisa el estado y el registro de actividad."}


@app.post("/bot/stop", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(require_api_token)])
def stop_bot():
    controller.stop()
    return {"accepted": True, "message": "Solicitud de detención recibida."}


@app.get("/logs", dependencies=[Depends(require_api_token)])
def get_logs(after: int = Query(default=0, ge=0)):
    return controller.logs(after)
