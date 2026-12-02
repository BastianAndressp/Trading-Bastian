# Binance Futures Bot — Web Edition

Aplicación web para controlar el motor Python del bot que anteriormente utilizaba Tkinter.

> **IMPORTANTE: modo real.** El motor mantiene la conexión con `https://fapi.binance.com` y opera en Binance USDⓈ-M Futures de producción. No es testnet. Al iniciar puede enviar órdenes con fondos reales.

## Arquitectura

```text
┌──────────────────────────────┐
│ Frontend: Next.js            │
│ Vercel                       │
│ Panel, configuración, logs   │
└──────────────┬───────────────┘
               │ HTTPS + sesión firmada
               ▼
┌──────────────────────────────┐
│ Proxy server-side de Next.js │
│ Guarda el token del backend  │
└──────────────┬───────────────┘
               │ Bearer token privado
               ▼
┌──────────────────────────────┐
│ Backend: FastAPI + Python    │
│ Azure Container Apps         │
│ Motor de trading persistente │
└──────────────┬───────────────┘
               │ REST firmado
               ▼
┌──────────────────────────────┐
│ Binance USDⓈ-M Futures REAL  │
└──────────────────────────────┘
```

- `frontend/`: Next.js 16 + TypeScript. Incluye sesión de acceso con cookie `HttpOnly`, panel de configuración, monitor, estadísticas y registro.
- `backend/`: FastAPI. Conserva el motor Python del bot: entradas EMA/RSI, stop ATR/ROI, TP fijo, trailing stop, salida por cruce EMA, break-even y reversión automática.
- `docker-compose.yml`: levanta frontend y backend en contenedores para desarrollo local.
- `azure/`: espacio para manifiestos y recursos de despliegue.

## Requisitos

- Docker Desktop con Docker Compose.
- Cuenta de Binance Futures y API Key habilitada para lectura y trading de Futures.
- Node.js 22+ solo si se desea ejecutar el frontend fuera de Docker.
- Python 3.12+ solo si se desea ejecutar el backend fuera de Docker.

## Ejecutar localmente

1. Copia `.env.example` como `.env` en la raíz.
2. Reemplaza los tres valores con secretos propios y largos. Puedes generar valores con:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Ejecuta el comando dos veces para `API_ACCESS_TOKEN` y `SESSION_SECRET`. Define una contraseña distinta para `DASHBOARD_PASSWORD`.

3. Levanta ambos servicios:

```bash
docker compose up --build
```

4. Abre `http://localhost:3000` e inicia sesión con `DASHBOARD_PASSWORD`. Los parámetros de la estrategia se guardan en el almacenamiento local del navegador; las credenciales Binance se excluyen.

- Frontend: `http://localhost:3000`
- Backend health check: `http://localhost:8000/health`
- Documentación API: `http://localhost:8000/docs` (sus endpoints de control requieren Bearer token)

Para detener contenedores:

```bash
docker compose down
```

No subas `.env` al repositorio. El `.dockerignore` también excluye ese archivo de las imágenes.

## Despliegue del backend en Azure Container Apps

El bot mantiene un proceso de escaneo continuo. Por ello se despliega como **Container App persistente**, no como Container Apps Job ni como función serverless. La documentación de Azure distingue las aplicaciones de servicio continuo de los Jobs de ejecución finita: https://learn.microsoft.com/azure/architecture/best-practices/background-jobs

1. Inicia sesión en Azure CLI:

```bash
az login
```

2. Desde la raíz del repositorio, crea/despliega la Container App usando el Dockerfile de `backend/`:

```bash
az containerapp up \
  --name futures-bot-api \
  --resource-group rg-futures-bot \
  --location eastus2 \
  --source ./backend \
  --ingress external \
  --target-port 8000
```

3. Configura el token como secreto de Azure (usa el mismo valor que `API_ACCESS_TOKEN` en el `.env` local):

```bash
az containerapp secret set \
  --name futures-bot-api \
  --resource-group rg-futures-bot \
  --secrets api-access-token="TU_API_ACCESS_TOKEN"
```

4. Mantén exactamente una réplica para impedir que dos procesos independientes intenten operar la misma cuenta:

```bash
az containerapp update \
  --name futures-bot-api \
  --resource-group rg-futures-bot \
  --min-replicas 1 \
  --max-replicas 1 \
  --set-env-vars API_ACCESS_TOKEN=secretref:api-access-token APP_ENV=production LOG_BUFFER_SIZE=1000
```

5. Obtén el dominio público del backend:

```bash
az containerapp show \
  --name futures-bot-api \
  --resource-group rg-futures-bot \
  --query properties.configuration.ingress.fqdn \
  --output tsv
```

El valor se utilizará como `https://<fqdn>` en `BACKEND_API_URL` dentro de Vercel.

> El backend mantiene el estado, los logs y las estadísticas en memoria. No escales horizontalmente: `min-replicas=1` y `max-replicas=1`. Comprueba también que la app use una sola revisión activa antes de operar con dinero real.

## Despliegue del frontend en Vercel

1. Sube el repositorio a GitHub.
2. En Vercel importa el repositorio y define **Root Directory** como `frontend/`.
3. Configura estas variables en Vercel (Production y Preview según corresponda):

| Variable | Valor |
|---|---|
| `BACKEND_API_URL` | `https://<fqdn-de-azure>` |
| `BACKEND_API_TOKEN` | El mismo secreto configurado como `API_ACCESS_TOKEN` en Azure |
| `DASHBOARD_PASSWORD` | Contraseña privada para entrar al panel |
| `SESSION_SECRET` | Secreto aleatorio de al menos 32 caracteres |

4. Despliega. Vercel detecta Next.js desde la carpeta `frontend/`.

**No uses el prefijo `NEXT_PUBLIC_` para estos secretos.** Las llamadas al backend pasan por rutas server-side de Next.js; el token del backend y la contraseña no se entregan al JavaScript del navegador.

Documentación oficial: https://vercel.com/docs/frameworks/full-stack/nextjs

## Seguridad de Binance

- Crea una API Key dedicada al bot.
- Habilita solo permisos de lectura y trading de Futures que el bot necesite.
- Deshabilita retiros y transferencias si Binance lo permite para esa clave.
- No incluyas nunca las credenciales en el frontend, Git, imágenes Docker o capturas.
- El formulario envía las credenciales por HTTPS al backend; el servidor las conserva en memoria mientras corre el motor. No se guardan en disco ni en base de datos.
- La contraseña del panel protege el acceso de usuario; `API_ACCESS_TOKEN` protege las rutas internas del backend.
- Configura contraseñas y secretos únicos, no reutilices los valores de ejemplo.

## Consideraciones importantes del motor

1. **Una instancia activa:** el controlador es un singleton en memoria. Mantén una réplica en Azure. Más de una réplica puede provocar decisiones y órdenes duplicadas.
2. **Reinicio del contenedor:** estado, logs y estadísticas de la sesión se pierden al reiniciar. El bot no se inicia automáticamente después de un reinicio; vuelve a iniciar sesión y verifica manualmente las posiciones y órdenes existentes en Binance antes de iniciar.
3. **Protección en Binance:** los Stop Loss y salidas condicionales que el motor ya envió permanecen en Binance aunque el backend se detenga. La salida por cruce EMA y el break-even necesitan que el proceso siga activo.
4. **Posiciones preexistentes:** el motor no adopta automáticamente posiciones existentes después de reiniciarse. Comprueba la cuenta antes de iniciar.
5. **Sin persistencia histórica:** las estadísticas y los logs se conservan solo en la memoria de la instancia y se reinician al reiniciar el servicio. El siguiente paso recomendado es añadir una base de datos y un registro duradero de órdenes/posiciones.
6. **No es un entorno de pruebas:** no se ha agregado selector testnet. El endpoint del motor continúa siendo Binance Futures de producción.

## Estructura

```text
binance-futures-web/
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── schemas.py
│   │   ├── config.py
│   │   ├── controller.py
│   │   └── trading_engine.py
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/
│   ├── src/app/
│   │   ├── api/auth/...
│   │   ├── api/backend/[...path]/route.ts
│   │   ├── page.tsx
│   │   └── globals.css
│   ├── Dockerfile
│   └── package.json
├── azure/
├── docker-compose.yml
└── .env.example
```

## Verificaciones realizadas en esta entrega

- Compilación sintáctica del motor y módulos Python.
- Revisión de que se separó la interfaz Tkinter del motor.
- No se han ejecutado órdenes reales ni se ha conectado a una cuenta Binance.
- No se ha desplegado en Azure ni Vercel desde esta sesión.
