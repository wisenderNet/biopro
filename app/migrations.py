"""
Migraciones ligeras e idempotentes para bases de datos existentes.

`Base.metadata.create_all` crea tablas nuevas pero no agrega columnas a tablas que ya
existen. Este módulo agrega las columnas nuevas de la versión 1.0.0 y ejecuta una única
vez las correcciones de datos necesarias. Es seguro ejecutarlo en cada arranque.
"""
import logging
from datetime import date, datetime, timedelta
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

logger = logging.getLogger("biocontrol.migrations")

# (tabla, columna, DDL de PostgreSQL, DDL de SQLite)
NEW_COLUMNS = [
    ("devices", "is_enabled", "BOOLEAN NOT NULL DEFAULT TRUE", "BOOLEAN NOT NULL DEFAULT 1"),
    ("employees", "deactivated_at", "TIMESTAMP NULL", "DATETIME NULL"),
    ("employees", "device_blocked", "BOOLEAN NOT NULL DEFAULT FALSE", "BOOLEAN NOT NULL DEFAULT 0"),
]


def _add_missing_columns(engine: Engine) -> None:
    insp = inspect(engine)
    dialect = engine.dialect.name
    existing_tables = set(insp.get_table_names())
    with engine.begin() as conn:
        for table, column, ddl_pg, ddl_sqlite in NEW_COLUMNS:
            if table not in existing_tables:
                continue
            cols = {c["name"] for c in insp.get_columns(table)}
            if column in cols:
                continue
            ddl = ddl_pg if dialect == "postgresql" else ddl_sqlite
            conn.execute(text(f'ALTER TABLE {table} ADD COLUMN {column} {ddl}'))
            logger.info(f"Migración: columna {table}.{column} agregada.")


def _as_date(value):
    """SQLite devuelve fechas como texto en consultas crudas; PostgreSQL como date."""
    if value is None or isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    return date.fromisoformat(str(value)[:10])


def _flag_done(conn, key: str) -> bool:
    row = conn.execute(text("SELECT value FROM system_settings WHERE key = :k"), {"k": key}).first()
    return bool(row and row[0] == "done")


def _set_flag(conn, key: str, description: str) -> None:
    exists = conn.execute(text("SELECT id FROM system_settings WHERE key = :k"), {"k": key}).first()
    if exists:
        conn.execute(text("UPDATE system_settings SET value = 'done' WHERE key = :k"), {"k": key})
    else:
        conn.execute(
            text("INSERT INTO system_settings (key, value, description) VALUES (:k, 'done', :d)"),
            {"k": key, "d": description[:250]}
        )


def _restore_shift_history(engine: Engine) -> None:
    """
    Hasta la versión anterior, "reemplazar turno" desactivaba (is_active=False) la asignación
    previa sin fecha de fin, y el motor terminaba aplicando el turno nuevo a fechas pasadas.
    Esta corrección única reactiva esas asignaciones cerrándolas el día anterior al inicio del
    turno que las reemplazó, para que el historial vuelva a calcularse con su turno original.
    """
    key = "migration_1_0_0_shift_history"
    insp = inspect(engine)
    if "employee_shifts" not in insp.get_table_names() or "system_settings" not in insp.get_table_names():
        return
    with engine.begin() as conn:
        if _flag_done(conn, key):
            return
        rows = conn.execute(text(
            "SELECT id, employee_id, effective_from, effective_to, is_active FROM employee_shifts"
        )).fetchall()
        by_emp: dict[int, list] = {}
        for r in rows:
            by_emp.setdefault(r[1], []).append((r[0], r[1], _as_date(r[2]), _as_date(r[3]), bool(r[4])))
        restored = 0
        for emp_id, items in by_emp.items():
            actives = [r for r in items if r[4]]
            if not actives:
                continue
            for old in items:
                if old[4] or old[3] is not None:
                    continue
                later = [a[2] for a in actives if a[2] and old[2] and a[2] > old[2]]
                if not later:
                    continue
                close_on = min(later) - timedelta(days=1)
                conn.execute(
                    text("UPDATE employee_shifts SET is_active = :t, effective_to = :d WHERE id = :i"),
                    {"t": True, "d": close_on, "i": old[0]}
                )
                restored += 1
        _set_flag(conn, key, "Historial de turnos reemplazados restaurado (v1.0.0)")
        if restored:
            logger.info(f"Migración: {restored} asignaciones de turno históricas restauradas con fecha de cierre.")


def _backfill_deactivated_at(engine: Engine) -> None:
    """v1.0.6: fecha de baja de los empleados ya inactivos, tomada de la última baja en auditoría."""
    key = "migration_v106_deactivated_at"
    tables = set(inspect(engine).get_table_names())
    if not {"employees", "audit_logs", "system_settings"} <= tables:
        return
    with engine.begin() as conn:
        if _flag_done(conn, key):
            return
        rows = conn.execute(text("""
            SELECT e.id, MAX(a.created_at) FROM employees e
            JOIN audit_logs a ON a.entity = 'employee' AND a.action = 'DEACTIVATE' AND a.entity_id = CAST(e.id AS VARCHAR)
            WHERE e.is_active = :f AND e.deactivated_at IS NULL
            GROUP BY e.id
        """), {"f": False}).fetchall()
        for emp_id, utc_dt in rows:
            if utc_dt is None:
                continue
            if not isinstance(utc_dt, datetime):
                utc_dt = datetime.fromisoformat(str(utc_dt)[:19])
            # auditoría en UTC; las marcaciones están en hora local de Ecuador (UTC-5)
            conn.execute(text("UPDATE employees SET deactivated_at = :d WHERE id = :i"),
                         {"d": utc_dt - timedelta(hours=5), "i": emp_id})
        _set_flag(conn, key, "Fecha de baja de empleados inactivos completada (v1.0.6)")
        if rows:
            logger.info(f"Migración v1.0.6: fecha de baja registrada para {len(rows)} empleados inactivos.")


def run_migrations(engine: Engine) -> None:
    _add_missing_columns(engine)
    _restore_shift_history(engine)
    _backfill_deactivated_at(engine)
