# CI del backend (`tenant`)

El workflow está en `.github/workflows/ci-cd.yml`. Corre en pull requests y en pushes a **`test`** y **`main`**.

GitHub no despliega. Render está conectado al repositorio y publica producción cuando el cambio llega a **`main`**. No hacen falta `RENDER_API_KEY`, `RENDER_SERVICE_ID`, `RENDER_DEPLOY_HOOK_URL` ni `PRODUCTION_URL` en GitHub Actions.

## Qué hace

En cada corrida, con Python 3.12 y caché de pip:

- `pip install -r requirements.txt`
- `makemigrations --check --dry-run` para frenar si falta una migración en el código
- `manage.py test` con `config.settings.development`. Django crea una base SQLite de prueba y le aplica las migraciones. No usa la base de producción.

Las migraciones de producción las aplica Render en el `buildCommand` y el `preDeployCommand` de `render.yaml`. GitHub no recibe `DATABASE_URL` ni claves de Mercado Pago. Las variables de la app (base de datos, Redis, `SECRET_KEY`, correo, Mercado Pago) se quedan en el panel de Render.

El servicio de Render debe seguir la rama `main`, con Auto-Deploy activo. Un push a `test` solo ejecuta las pruebas.

## Probarlo

1. Abre un pull request hacia `main` o hacia `test`.
2. O haz push a `test` o `main`.
3. O en Actions → CI → Run workflow.

Para ver producción: `https://missingdigitalback.onrender.com/healthz` responde `{"status":"healthy"}` después de que Render termine el deploy de `main`.
