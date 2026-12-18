# CI/CD del backend (`tenant`)

El workflow está en `.github/workflows/ci-cd.yml`. La rama de producción es **`main`**. El servicio es **Render** (`https://missingdigitalback.onrender.com`).

Un push a `test` no despliega. El deploy corre al hacer push a `main`, o al lanzar el workflow a mano con la casilla **Desplegar a producción**.

## Qué hace

1. **CI** (pull request hacia `main`, push a `main`, o ejecución manual), con Python 3.12 y caché de pip:
   - `pip install -r requirements.txt`
   - `makemigrations --check --dry-run` para frenar si falta una migración en el código
   - `manage.py test` con `config.settings.development`. Django crea una base SQLite de prueba y le aplica las migraciones. No usa la base de producción.
2. Si el check o cualquier prueba falla, el job de deploy no arranca.
3. **CD**, solo si CI pasó:
   - Hace POST al deploy hook de Render.
   - Espera a que ese deploy quede `live` (máximo 20 minutos).
   - Comprueba `GET /healthz` y exige `{"status":"healthy"}`.

Las migraciones de producción las aplica Render en el `buildCommand` y el `preDeployCommand` de `render.yaml`. GitHub no recibe `DATABASE_URL` ni claves de Mercado Pago.

En Render, desactiva **Auto-Deploy** del servicio. Si sigue activo, Render publica el push antes de que terminen las pruebas. El servicio debe seguir la rama `main`. Las variables de la app (base de datos, Redis, `SECRET_KEY`, correo, Mercado Pago) se quedan en el panel de Render, como ya están en `render.yaml`.

## Secretos (Settings → Secrets and variables → Actions)

| Nombre | Tipo | Dónde se obtiene |
|---|---|---|
| `RENDER_DEPLOY_HOOK_URL` | Secret | Render → servicio → Settings → Deploy Hook. La URL incluye una clave: no la pegues en el código ni en los logs |
| `RENDER_API_KEY` | Secret | Render → Account Settings → API Keys. Solo se usa para leer el estado del deploy |

## Variables

| Nombre | Valor |
|---|---|
| `RENDER_SERVICE_ID` | El id `srv-…` del servicio (está en la URL del dashboard de Render) |
| `PRODUCTION_URL` | `https://missingdigitalback.onrender.com` |

Crea el environment **`production`** en GitHub (Settings → Environments). Para que el merge a `main` despliegue solo, ese environment no debe exigir revisores. En «Deployment branches» incluye `main`. Los secretos `RENDER_DEPLOY_HOOK_URL` y `RENDER_API_KEY`, y las variables `RENDER_SERVICE_ID` y `PRODUCTION_URL`, pueden vivir en el repositorio o en ese environment. Si falta uno, el job se detiene y GitHub no marca el deployment como exitoso.

## Probarlo sin publicar

1. Abre un pull request hacia `main`. Solo corre CI.
2. O en Actions → CI/CD → Run workflow, con la casilla de deploy desmarcada.

El primer deploy real es el merge a `main`, cuando el hook y la API key ya existen y Auto-Deploy está apagado. Si faltan secretos, el workflow se detiene antes de llamar a Render.

Para ver que quedó sano: el job termina en verde y `https://missingdigitalback.onrender.com/healthz` responde `{"status":"healthy"}`. En Render, el deploy de ese commit debe figurar como **Live**.
