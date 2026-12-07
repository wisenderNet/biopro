# BioControl ZKTeco SenseFace 2A — v1.0.5

Sistema de control de asistencia para equipos **ZKTeco SenseFace 2A** integrado con **ZKBioAccess**: ingesta de marcaciones (ADMS Push, Pull TCP 4370, repositorio BioAccess y archivos USB/Excel), motor de cálculo con turnos fijos, nocturnos y rotativos, feriados, permisos, horas extra según la política de la empresa, reportes Excel/PDF y respaldos.

La versión en ejecución se muestra en el dashboard, en el login y en el pie de página, y se consulta en `GET /api/system/version`. La fuente única es el archivo [`VERSION`](VERSION).

Stack: Python 3.11 · FastAPI · SQLAlchemy 2 · PostgreSQL 16 · APScheduler · Tailwind CSS (compilado) · Docker Compose. Zona horaria `America/Guayaquil`.

---

## Instalación nueva

```bash
git clone https://github.com/wisenderNet/biopro.git
cd biopro
cp .env.example .env          # complete DB_PASSWORD, BIOACCESS_* y, si quiere, SECRET_KEY y DEFAULT_ADMIN_PASSWORD
docker compose up -d --build
docker compose logs web | grep -i "contraseña inicial"   # si dejó DEFAULT_ADMIN_PASSWORD vacía
```

Abra `http://SERVIDOR:9090`. Si no definió la contraseña del administrador, se genera una aleatoria y se guarda también en `data/initial_admin_password.txt` (bórrelo después de cambiarla).

## Actualizar desde una versión anterior

1. Haga un respaldo antes de actualizar:
   `docker compose exec -T db pg_dump -U bio_user -Fc biometrico_db > respaldo_antes_v1.backup`
2. Conserve su `.env` actual y agregue las variables nuevas de `.env.example` (`DB_PASSWORD` ahora es obligatoria en `docker-compose.yml`).
3. `git pull` (o reemplace los archivos) y `docker compose up -d --build`.
4. Al arrancar, las migraciones automáticas (`app/migrations.py`):
   - agregan la columna `devices.is_enabled`;
   - restauran el historial de turnos que la versión anterior desactivaba al "reemplazar" un turno (se cierran con fecha de fin en lugar de desaparecer).
5. Revise **Dispositivos**: un equipo ADMS que no tenga número de serie registrado aparecerá como *Pendiente de aprobar*.
6. Unos 45 segundos después de arrancar, el sistema recalcula solo una vez el mes anterior y el actual. Cierre los meses ya pagados en **Cierre de Nómina** (idealmente antes de actualizar, para que no se recalculen).

## Configuración principal (`.env`)

| Variable | Uso |
| --- | --- |
| `DB_PASSWORD` | Contraseña de PostgreSQL (obligatoria) |
| `SECRET_KEY` | Firma de sesiones. Vacía = se genera y guarda en `data/.secret_key` |
| `COOKIE_SECURE` | `true` cuando se publique detrás de HTTPS |
| `DEVICE_COMMAND_CHANNEL` | `bioaccess` (el equipo habla ADMS con BioAccess) o `local` (habla con BioControl en `/iclock`) |
| `ADMS_AUTO_REGISTER` | `false` = equipos nuevos quedan pendientes de aprobar |
| `ADMS_ALLOWED_NETWORKS` | Redes permitidas para `/iclock`, ej. `192.168.102.0/24` |
| `BIOACCESS_ACC_VALID_EVENTS` | Códigos `event_no` de `acc_transaction` que cuentan como marcación. **Verifíquelos en su BioAccess** |
| `BACKUP_RETENTION_DAILY` / `_MONTHLY` | Retención de respaldos en `data/backups` |

## Roles

| Rol | Acceso |
| --- | --- |
| `admin` | Todo, incluidos usuarios, configuración, respaldos y cierre de nómina |
| `supervisor` | Lectura y edición en los módulos asignados |
| `operator` | Solo lectura en los módulos asignados |
| `user` | Rol de versiones anteriores; equivale a supervisor |

Un usuario nuevo sin módulos indicados solo ve el Dashboard. Contraseñas: mínimo 10 caracteres; 5 intentos fallidos bloquean el acceso 15 minutos.

## Reglas del motor de asistencia

- **Vigencia de turnos:** cada asignación tiene `effective_from` / `effective_to`. Reemplazar o quitar un turno cierra la asignación anterior; nunca se reescriben fechas pasadas.
- **Turnos nocturnos y rotativos:** la jornada nocturna del día anterior se resuelve siempre antes de calcular un día, así la salida de las 08:00 no se toma como entrada de un turno diurno. Un turno cuya salida es anterior a su entrada se marca nocturno automáticamente.
- **Horas extra de lunes a viernes:** 8 h normales y el excedente a **Ext 50%**, igual tenga o no marcada la casilla del perfil. Un día libre trabajado entre semana también se calcula así.
- **Sábado, domingo y feriado** (el día lo define la hora de **entrada**; una noche de sábado a domingo cuenta como sábado):
  - Casilla *Genera Horas Extras al 100% en Feriados y Fines de Semana* **activada**: todas las horas del día al 100% (ej. 9 h trabajadas = 9 h al 100%), sin atraso ni salida anticipada.
  - Casilla **desactivada**: 8 h normales y solo el excedente al 100% (ej. 10 h = 8 normales + 2 al 100%).
  - En reportes, todas las horas al 100% de sábado, domingo y feriado van en la columna **Feriado 100%**.
- **Reportes:** Entrada y Salida muestran fecha y hora (útil en jornadas nocturnas que terminan al día siguiente).
- **Atrasos y salidas anticipadas:** solo en días laborables programados (no en feriados ni días libres).
- **Permisos y vacaciones:** un día con permiso aprobado no genera ausencia, atraso ni horas.
- **Correcciones manuales:** usan las mismas reglas que el cálculo automático y no se sobrescriben al recalcular.
- **Cierre de nómina:** un período cerrado no se recalcula ni se corrige hasta reabrirlo.
- **Totales de reportes:** se calculan desde minutos exactos y se redondean una sola vez.

> Validar con el asesor laboral: el sistema no calcula el recargo nocturno del 25 % (art. 49 del Código del Trabajo) ni separa al 100 % las horas suplementarias entre 00:00 y 06:00 (art. 55).

## Respaldos

- Diario a la hora configurada (por defecto 21:00) en `data/backups/*.backup`, con retención automática; opcionalmente se suben a S3 y se notifica por webhook.
- Se listan y descargan en **Seguridad & Backups**.
- Restaurar:
  `docker compose exec -T db pg_restore -U bio_user -d biometrico_db --clean --if-exists < data/backups/ARCHIVO.backup`
- La exportación JSON es parcial (catálogos y marcaciones crudas); para restaurar todo use el `.backup`.

## Desarrollo

```bash
pip install -r requirements.txt
PYTHONPATH=. pytest tests            # 119 pruebas
npm install && npm run build:css     # tras cambiar clases Tailwind en templates o app.js
```

- Tras cambiar código Python en `app/`, reinicie el contenedor `biometrico_app` (Uvicorn corre sin `--reload`).
- La caché de `app.js` y `app.css` se invalida sola: el parámetro `?v=` usa la versión y la fecha de modificación de `app.js`.
- Para publicar una versión: actualice `VERSION`, `RELEASE_DATE` en `app/version.py` y `CHANGELOG.md`, y cree el tag `vX.Y.Z`.

## Estructura

```
app/
  routers/        API (auth, employees, shifts, attendance, leaves, reports, adms, devices, system, settings)
  services/       attendance_engine, punch_store, biometric_import_service, two_way_sync,
                  zkteco_adms, zkteco_connector, report_generator, backup_service, shift_assignment
  models/         SQLAlchemy (incluye payroll_periods)
  migrations.py   Migraciones idempotentes al arrancar
  templates/      index.html (SPA)
  static/         js/app.js, css/app.css
scripts/          init_db.py, utilidades de diagnóstico de BioAccess
tests/            Pruebas automáticas (pytest)
```
