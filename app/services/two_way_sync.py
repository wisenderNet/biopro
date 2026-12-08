"""
Sincronización doble vía entre BioControl y ZKBioAccess / SenseFace 2A.

Canal de comandos hacia el equipo (DEVICE_COMMAND_CHANNEL):
  - "bioaccess" (por defecto): el SenseFace 2A está conectado por ADMS al servidor BioAccess. El
    comando se registra en adms_devcmd y se entrega en la cola Redis ADMS_COMMON_CMD:<SN>.
  - "local": el equipo está conectado por ADMS directamente a BioControl (/iclock). El comando
    se guarda en device_commands y se entrega en el siguiente heartbeat.
Un equipo solo habla con UN servidor ADMS, por eso cada comando se envía por un único canal.
"""
import json
import logging
import re
import uuid
from datetime import datetime, timedelta
from typing import Dict, Any, Optional

import psycopg2
from sqlalchemy.orm import Session

from app.config import settings
from app.models.employee import Employee
from app.models.department import Department
from app.models.device import Device
from app.models.device_command import DeviceCommand
from app.services.biometric_import_service import BiometricImportService

logger = logging.getLogger(__name__)

ADMS_CMD_LOCK_KEY = 724001  # pg_advisory_xact_lock para numerar comandos sin colisiones
BLOCK_PREFIX = "BAJA - "    # marca en el nombre del usuario del equipo cuando el empleado está dado de baja


def blocked_name(first_name: str, last_name: str) -> str:
    return sanitize_device_text(f"{BLOCK_PREFIX}{first_name} {last_name}", 40)


BIOMETRIC_TABLES = ("pers_biotemplate", "pers_biophoto")


def block_commands(pin: str, name: str) -> list:
    """Órdenes de baja segura para el equipo (canal BioAccess), en orden.

    El SenseFace no siempre acepta borrar solo las plantillas, por eso el paso que garantiza el
    borrado es eliminar el usuario (se van todas sus huellas, rostros y foto) y volver a crearlo
    vacío como "BAJA - ...", con el mismo PIN, sin privilegio, tarjeta ni clave.
    """
    return [
        f"DATA DELETE biodata Pin={pin}\r\n",
        f"DATA DELETE templatev10 Pin={pin}\r\n",
        f"DATA DELETE biophoto PIN={pin}\r\n",
        f"DATA DELETE userpic Pin={pin}\r\n",
        f"DATA DELETE user Pin={pin}\r\n",
        (f"DATA UPDATE user CardNo=\tPin={pin}\tPassword=\tGroup=0\tStartTime=0"
         f"\tEndTime=0\tName={name}\tPrivilege=0\r\n"),
    ]


def _json_safe(value):
    import base64
    from decimal import Decimal
    if isinstance(value, datetime):
        return {"__dt__": value.isoformat()}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"__b64__": base64.b64encode(bytes(value)).decode()}
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, "isoformat"):
        return {"__dt__": value.isoformat()}
    return value


def _json_restore(value):
    import base64
    if isinstance(value, dict) and "__dt__" in value:
        return value["__dt__"]
    if isinstance(value, dict) and "__b64__" in value:
        return psycopg2.Binary(base64.b64decode(value["__b64__"]))
    return value


def _first(row: Dict[str, Any], *names, default=""):
    for n in names:
        if n in row and row[n] not in (None, ""):
            return row[n]
    return default


def biodata_upload_command(pin: str, row: Dict[str, Any]) -> Optional[str]:
    """Comando PUSH para devolver al equipo una plantilla guardada en BioAccess (pers_biotemplate)."""
    tmp = _first(row, "template", "tmp", "template_data")
    if isinstance(tmp, dict):
        tmp = None
    if not tmp:
        return None
    tmp = re.sub(r"\s+", "", str(tmp))
    return (f"DATA UPDATE biodata Pin={pin}\tNo={_first(row, 'template_no', 'finger_id', default=0)}"
            f"\tIndex={_first(row, 'template_no_index', 'template_index', default=0)}"
            f"\tValid={_first(row, 'valid_type', 'valid', default=1)}\tDuress={_first(row, 'duress', default=0)}"
            f"\tType={_first(row, 'bio_type', default=1)}\tMajorVer={_first(row, 'major_ver', 'version', default=0)}"
            f"\tMinorVer={_first(row, 'minor_ver', default=0)}\tFormat={_first(row, 'format', default=0)}"
            f"\tTmp={tmp}\r\n")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def command_channel() -> str:
    ch = (getattr(settings, "DEVICE_COMMAND_CHANNEL", "") or "bioaccess").strip().lower()
    return ch if ch in ("bioaccess", "local") else "bioaccess"


def sanitize_device_text(value: Optional[str], max_len: int = 40) -> str:
    """Quita tabuladores, saltos de línea y caracteres de control: el protocolo los usa como separadores."""
    clean = _CONTROL_CHARS.sub(" ", value or "")
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean[:max_len]


def sanitize_pin(pin) -> str:
    p = sanitize_device_text(str(pin or ""), 24).replace(" ", "")
    if not p or not re.fullmatch(r"[A-Za-z0-9_-]+", p):
        raise ValueError(f"PIN no válido para el equipo: '{pin}'")
    return p


def get_bioaccess_db_conn(timeout: Optional[int] = None):
    return psycopg2.connect(
        host=settings.BIOACCESS_DB_HOST,
        port=settings.BIOACCESS_DB_PORT,
        dbname=settings.BIOACCESS_DB_NAME,
        user=settings.BIOACCESS_DB_USER,
        password=settings.BIOACCESS_DB_PASSWORD,
        connect_timeout=timeout or settings.BIOACCESS_DB_CONNECT_TIMEOUT
    )


def get_bioaccess_redis_client():
    import redis
    return redis.Redis(
        host=settings.BIOACCESS_REDIS_HOST,
        port=settings.BIOACCESS_REDIS_PORT,
        db=settings.BIOACCESS_REDIS_DB,
        password=settings.BIOACCESS_REDIS_PASSWORD or None,
        protocol=2,
        decode_responses=True,
        socket_timeout=settings.BIOACCESS_REDIS_TIMEOUT
    )


class TwoWaySyncService:
    @staticmethod
    def _resolve_bioaccess_department(cur, dept_code: Optional[str], dept_name: Optional[str]):
        clean_code = (dept_code or "").strip()
        clean_name = (dept_name or "").strip()
        if not clean_code and not clean_name:
            return None
        if clean_code:
            cur.execute("SELECT id, code, name FROM auth_department WHERE code = %s LIMIT 1;", (clean_code,))
            row = cur.fetchone()
            if row:
                return row
        if clean_name:
            cur.execute("SELECT id, code, name FROM auth_department WHERE LOWER(TRIM(name)) = LOWER(TRIM(%s)) LIMIT 1;", (clean_name,))
            row = cur.fetchone()
            if row:
                return row
        new_id = uuid.uuid4().hex
        new_code = clean_code or f"DEP-{new_id[:6].upper()}"
        new_name = clean_name or new_code
        now = datetime.now()
        cur.execute("""
            INSERT INTO auth_department (id, op_version, code, name, sort, create_time, update_time)
            VALUES (%s, 0, %s, %s, 99, %s, %s);
        """, (new_id, new_code, new_name, now, now))
        return (new_id, new_code, new_name)

    @staticmethod
    def _current_privilege(cur, pin: str) -> Optional[int]:
        """Lee el privilegio actual del usuario en BioAccess para no degradar administradores del equipo."""
        for sql in (
            "SELECT ap.super_auth FROM acc_person ap JOIN pers_person pp ON ap.pers_person_id = pp.id WHERE pp.pin = %s LIMIT 1;",
            "SELECT super_auth FROM acc_person WHERE pin = %s LIMIT 1;",
        ):
            try:
                cur.execute("SAVEPOINT priv_probe;")
                cur.execute(sql, (pin,))
                row = cur.fetchone()
                cur.execute("RELEASE SAVEPOINT priv_probe;")
                if row and row[0] is not None:
                    return 14 if int(row[0]) not in (0,) else 0
                return None
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT priv_probe;")
        return None

    @staticmethod
    def _next_cmd_id(cur) -> int:
        cur.execute("SELECT pg_advisory_xact_lock(%s);", (ADMS_CMD_LOCK_KEY,))
        cur.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM adms_cmd_id;")
        next_id = cur.fetchone()[0]
        cur.execute("INSERT INTO adms_cmd_id (id) VALUES (%s);", (next_id,))
        return next_id

    @classmethod
    def _push_to_bioaccess_db(
        cls,
        pin: str,
        first_name: str,
        last_name: str,
        sn: Optional[str] = None,
        is_active: bool = True,
        dept_code: Optional[str] = None,
        dept_name: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Actualiza la persona en BioAccess (nombre, estado, departamento) y envía al equipo el
        comando de actualización por el canal de BioAccess (adms_devcmd + Redis).
        Devuelve {"ok": bool, "person_exists": bool, "error": str|None}.
        """
        result = {"ok": False, "person_exists": False, "error": None, "cmd_id": None}
        try:
            safe_pin = sanitize_pin(pin)
        except ValueError as e:
            result["error"] = str(e)
            return result

        target_sn = sanitize_device_text(sn or settings.DEFAULT_DEVICE_SN, 64)
        clean_first = sanitize_device_text(first_name, 50)
        clean_last = sanitize_device_text(last_name, 50)
        full_name = sanitize_device_text(f"{clean_first} {clean_last}", 40)

        conn = None
        try:
            conn = get_bioaccess_db_conn()
            cur = conn.cursor()
            bio_dept = cls._resolve_bioaccess_department(cur, dept_code, dept_name)
            status_val = 0 if is_active else 1

            if bio_dept:
                cur.execute("""
                    UPDATE pers_person SET name = %s, last_name = %s, status = %s, auth_dept_id = %s, update_time = NOW()
                    WHERE pin = %s;
                """, (clean_first, clean_last, status_val, bio_dept[0], safe_pin))
            else:
                cur.execute("""
                    UPDATE pers_person SET name = %s, last_name = %s, status = %s, update_time = NOW()
                    WHERE pin = %s;
                """, (clean_first, clean_last, status_val, safe_pin))
            result["person_exists"] = cur.rowcount > 0

            privilege = cls._current_privilege(cur, safe_pin) if result["person_exists"] else None
            next_cmd_id = cls._next_cmd_id(cur)
            # Sin el campo Privilege el equipo conserva el privilegio actual; solo se envía si se conoce.
            priv_part = f"\tPrivilege={privilege}" if privilege is not None else ""
            content = (f"DATA UPDATE user CardNo=\tPin={safe_pin}\tPassword=\tGroup=0\tStartTime=0\tEndTime=0"
                       f"\tName={full_name}{priv_part}\r\n")
            now = datetime.now()
            cur.execute("""
                INSERT INTO adms_devcmd (id, cmd_id, sn, content, commit_time, create_time, app_name, is_imme, op_version)
                VALUES (%s, %s, %s, %s, %s, %s, 'acc', false, 1);
            """, (uuid.uuid4().hex, next_cmd_id, target_sn, content, now, now))
            conn.commit()
            result["cmd_id"] = next_cmd_id
            result["ok"] = True

            try:
                r = get_bioaccess_redis_client()
                cache_person = r.get(f"pers:person:{safe_pin}")
                if cache_person:
                    try:
                        p_data = json.loads(cache_person)
                        p_data["name"] = clean_first
                        p_data["lastName"] = clean_last
                        if bio_dept:
                            p_data["deptId"], p_data["deptCode"], p_data["deptName"] = bio_dept[0], bio_dept[1], bio_dept[2]
                        r.set(f"pers:person:{safe_pin}", json.dumps(p_data, separators=(',', ':')))
                    except Exception:
                        pass
                r.rpush(f"ADMS_COMMON_CMD:{target_sn}", f"C:{next_cmd_id}:{content}")
            except Exception as re_err:
                logger.warning(f"Aviso actualizando Redis BioAccess para PIN {safe_pin}: {re_err}")
                result["error"] = f"Comando registrado en BioAccess pero no en Redis: {re_err}"

            logger.info(f"Actualización enviada a BioAccess para PIN {safe_pin} ({full_name}) - CMD {next_cmd_id}")
        except Exception as e:
            result["error"] = f"No se pudo actualizar BioAccess: {e}"
            logger.error(f"Error al enviar actualización a BioAccess DB: {e}")
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass
        return result


    # ------------------------------------------------------------------
    # Baja segura: el usuario y su PIN se quedan en el equipo, sin huellas ni rostro
    # ------------------------------------------------------------------
    @classmethod
    def _bio_send(cls, cur, sn: str, content: str, queue: list) -> int:
        next_cmd_id = cls._next_cmd_id(cur)
        now = datetime.now()
        cur.execute("""
            INSERT INTO adms_devcmd (id, cmd_id, sn, content, commit_time, create_time, app_name, is_imme, op_version)
            VALUES (%s, %s, %s, %s, %s, %s, 'acc', false, 1);
        """, (uuid.uuid4().hex, next_cmd_id, sn, content, now, now))
        queue.append(f"C:{next_cmd_id}:{content}")
        return next_cmd_id

    @staticmethod
    def _flush_redis(sn: str, queue: list, pin: str, person_name: Optional[str] = None) -> Optional[str]:
        try:
            r = get_bioaccess_redis_client()
            if person_name is not None:
                cache_person = r.get(f"pers:person:{pin}")
                if cache_person:
                    try:
                        p_data = json.loads(cache_person)
                        p_data["name"] = person_name
                        r.set(f"pers:person:{pin}", json.dumps(p_data, separators=(',', ':')))
                    except Exception:
                        pass
            for item in queue:
                r.rpush(f"ADMS_COMMON_CMD:{sn}", item)
            return None
        except Exception as re_err:
            logger.warning(f"Aviso actualizando Redis BioAccess para PIN {pin}: {re_err}")
            return f"Comandos registrados en BioAccess pero no en Redis: {re_err}"

    @classmethod
    def queue_employee_block(cls, db: Session, employee: Employee, device_id: Optional[int] = None) -> Dict[str, Any]:
        """
        Baja segura: deja al usuario en el equipo con su PIN (para que el equipo no lo reasigne a otra
        persona), le cambia el nombre a "BAJA - ...", le quita privilegio, tarjeta y clave, y borra sus
        huellas, rostro y foto del equipo y de BioAccess. Las plantillas se guardan para reactivarlo.
        """
        from app.models.biometric_backup import BiometricTemplateBackup
        device = cls._target_device(db, device_id)
        sn = sanitize_device_text(device.serial_number if (device and device.serial_number) else settings.DEFAULT_DEVICE_SN, 64)
        try:
            safe_pin = sanitize_pin(employee.biometric_pin)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        name = blocked_name(employee.first_name, employee.last_name)

        if command_channel() == "local":
            texts = [
                ("DELETE_FP", f"DATA DELETE FINGERTMP PIN={safe_pin}"),
                ("DELETE_BIODATA", f"DATA DELETE BIODATA Pin={safe_pin}"),
                ("DELETE_PHOTO", f"DATA DELETE BIOPHOTO PIN={safe_pin}"),
                # Borrar el usuario elimina con certeza todas sus huellas y rostros en el equipo;
                # enseguida se vuelve a crear vacío para que el PIN siga ocupado.
                ("DELETE_USER", f"DATA DELETE USERINFO PIN={safe_pin}"),
                ("BLOCK_USER", f"DATA UPDATE USERINFO PIN={safe_pin}\tName={name}\tPri=0\tPasswd=\tCard=\tGrp=1\tTZ=0"),
            ]
            for ctype, text_ in texts:
                db.add(DeviceCommand(device_id=device.id if device else None, serial_number=sn,
                                     command_type=ctype, command_text=text_, status="pending"))
            db.commit()
            return {"ok": True, "channel": "local", "templates_saved": 0, "error": None}

        conn = None
        added: list = []
        result = {"ok": False, "channel": "bioaccess", "templates_saved": 0, "error": None}
        try:
            conn = get_bioaccess_db_conn()
            cur = conn.cursor()
            # Copia y borrado en BioAccess de plantillas (huella/rostro/palma) y fotos de rostro, para que
            # BioAccess no se las vuelva a enviar al equipo en su propia sincronización.
            saved = 0
            for table in BIOMETRIC_TABLES:
                try:
                    cur.execute("SAVEPOINT tpl_backup;")
                    cur.execute(f"SELECT * FROM {table} WHERE person_pin = %s;", (safe_pin,))
                    cols = [d[0] for d in (cur.description or [])]
                    rows = cur.fetchall() or []
                    if rows:
                        cur.execute(f"DELETE FROM {table} WHERE person_pin = %s;", (safe_pin,))
                    cur.execute("RELEASE SAVEPOINT tpl_backup;")
                except Exception as e:
                    cur.execute("ROLLBACK TO SAVEPOINT tpl_backup;")
                    logger.warning(f"No se pudo leer {table} del PIN {safe_pin}: {e}")
                    continue
                for row in rows:
                    data = {c: _json_safe(v) for c, v in zip(cols, row)}
                    b = BiometricTemplateBackup(employee_id=employee.id, biometric_pin=safe_pin, source_table=table,
                                                row_data=json.dumps(data, ensure_ascii=False))
                    db.add(b)
                    added.append(b)
                saved += len(rows)

            first = sanitize_device_text(f"{BLOCK_PREFIX}{employee.first_name}", 50)
            # status 0: BioAccess mantiene al usuario en el equipo; el PIN queda ocupado
            cur.execute("UPDATE pers_person SET name = %s, status = 0, update_time = NOW() WHERE pin = %s;",
                        (first, safe_pin))
            queue: list = []
            for content in block_commands(safe_pin, name):
                cls._bio_send(cur, sn, content, queue)
            conn.commit()
            employee.has_fingerprint = False
            employee.has_face = False
            db.commit()
            result.update(ok=True, templates_saved=saved)
            result["error"] = cls._flush_redis(sn, queue, safe_pin, first)
            logger.info(f"Baja segura enviada para PIN {safe_pin}: {saved} plantillas/fotos guardadas")
        except Exception as e:
            for b in added:  # no tocar los demás cambios pendientes del llamador
                try:
                    db.expunge(b)
                except Exception:
                    pass
            result["error"] = f"No se pudo aplicar la baja en BioAccess: {e}"
            logger.error(result["error"])
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass
        return result

    @staticmethod
    def device_command_results(pin: Optional[str] = None, limit: int = 30) -> Dict[str, Any]:
        """Últimas órdenes enviadas al equipo por BioAccess y lo que respondió (0 = correcto)."""
        conn = None
        try:
            conn = get_bioaccess_db_conn()
            cur = conn.cursor()
            if pin:
                safe_pin = sanitize_pin(pin)
                cur.execute("""
                    SELECT cmd_id, sn, content, commit_time, return_time, return_value FROM adms_devcmd
                    WHERE content ~* %s ORDER BY cmd_id DESC LIMIT %s;
                """, (f"pin={re.escape(safe_pin)}([^0-9A-Za-z_-]|$)", limit))
            else:
                cur.execute("""
                    SELECT cmd_id, sn, content, commit_time, return_time, return_value FROM adms_devcmd
                    ORDER BY cmd_id DESC LIMIT %s;
                """, (limit,))
            items = []
            for cmd_id, sn, content, commit_time, return_time, return_value in cur.fetchall():
                rv = None if return_value is None else str(return_value).strip()
                status = "pendiente" if rv in (None, "") else ("correcto" if rv == "0" else "rechazado")
                items.append({"cmd_id": cmd_id, "sn": sn, "content": (content or "").strip().replace("\t", "  "),
                              "sent": commit_time.isoformat() if hasattr(commit_time, "isoformat") else commit_time,
                              "answered": return_time.isoformat() if hasattr(return_time, "isoformat") else return_time,
                              "return_value": rv, "status": status})
            return {"ok": True, "items": items}
        except Exception as e:
            return {"ok": False, "items": [], "error": f"No se pudo leer BioAccess: {e}"}
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

    @classmethod
    def queue_employee_unblock(cls, db: Session, employee: Employee, device_id: Optional[int] = None) -> Dict[str, Any]:
        """Reactivación: devuelve las plantillas guardadas a BioAccess y al equipo, y restaura el nombre."""
        from app.models.biometric_backup import BiometricTemplateBackup
        backups = db.query(BiometricTemplateBackup).filter(
            BiometricTemplateBackup.employee_id == employee.id).order_by(BiometricTemplateBackup.id.asc()).all()
        restored = 0
        error = None
        if command_channel() != "local" and backups:
            device = cls._target_device(db, device_id)
            sn = sanitize_device_text(device.serial_number if (device and device.serial_number) else settings.DEFAULT_DEVICE_SN, 64)
            safe_pin = sanitize_pin(employee.biometric_pin)
            conn = None
            try:
                conn = get_bioaccess_db_conn()
                cur = conn.cursor()
                queue: list = []
                for b in backups:
                    data = json.loads(b.row_data)
                    cols = list(data.keys())
                    table = b.source_table if b.source_table in BIOMETRIC_TABLES else "pers_biotemplate"
                    try:
                        cur.execute("SAVEPOINT tpl_restore;")
                        cur.execute(
                            f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
                            "ON CONFLICT DO NOTHING;", [_json_restore(data[c]) for c in cols])
                        cur.execute("RELEASE SAVEPOINT tpl_restore;")
                    except Exception as e:
                        cur.execute("ROLLBACK TO SAVEPOINT tpl_restore;")
                        logger.warning(f"No se pudo devolver una plantilla del PIN {safe_pin} a BioAccess: {e}")
                    cmd = biodata_upload_command(safe_pin, data) if table == "pers_biotemplate" else None
                    if cmd:
                        cls._bio_send(cur, sn, cmd, queue)
                        restored += 1
                conn.commit()
                error = cls._flush_redis(sn, queue, safe_pin)
                for b in backups:
                    db.delete(b)
                db.commit()
            except Exception as e:
                error = f"No se pudieron devolver las huellas al equipo: {e}"
                logger.error(error)
                if conn:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
            finally:
                if conn:
                    try:
                        conn.close()
                    except Exception:
                        pass
        res = cls.queue_employee_update(db, employee, device_id)
        res["templates_restored"] = restored
        res["needs_enrollment"] = restored == 0
        if error:
            res["error"] = error if not res.get("error") else f"{res['error']} | {error}"
        return res

    @staticmethod
    def _target_device(db: Session, device_id: Optional[int] = None) -> Optional[Device]:
        if device_id:
            return db.query(Device).filter(Device.id == device_id).first()
        return (db.query(Device).filter(Device.connection_type == "adms", Device.is_enabled == True)
                .order_by(Device.id.asc()).first() or db.query(Device).order_by(Device.id.asc()).first())

    @classmethod
    def queue_employee_update(cls, db: Session, employee: Employee, device_id: Optional[int] = None) -> Dict[str, Any]:
        """Envía al equipo los datos del empleado por el canal configurado. Un inactivo se da de baja."""
        from app.services.baja_review import is_archived_pin
        if is_archived_pin(employee.biometric_pin):
            # Ficha de archivo (su PIN pasó a otra persona): no existe en el equipo, no se envía nada
            return {"ok": True, "channel": "none", "archived": True, "error": None}
        if not employee.is_active:
            return cls.queue_employee_block(db, employee, device_id)

        device = cls._target_device(db, device_id)
        sn = device.serial_number if (device and device.serial_number) else settings.DEFAULT_DEVICE_SN
        dept = db.query(Department).filter(Department.id == employee.department_id).first() if employee.department_id else None

        if command_channel() == "local":
            safe_pin = sanitize_pin(employee.biometric_pin)
            name = sanitize_device_text(f"{employee.first_name} {employee.last_name}", 40)
            cmd = DeviceCommand(
                device_id=device.id if device else None, serial_number=sn, command_type="UPDATE_USER",
                command_text=f"DATA UPDATE USERINFO PIN={safe_pin}\tName={name}\tPasswd=\tCard=\tGrp=1\tTZ=0",
                status="pending"
            )
            db.add(cmd)
            db.commit()
            return {"ok": True, "channel": "local", "command_id": cmd.id, "error": None}

        res = cls._push_to_bioaccess_db(
            employee.biometric_pin, employee.first_name, employee.last_name, sn,
            is_active=employee.is_active,
            dept_code=dept.code if dept else None,
            dept_name=dept.name if dept else None
        )
        res["channel"] = "bioaccess"
        return res

    @classmethod
    def queue_employee_delete(cls, db: Session, employee_pin: str, device_id: Optional[int] = None) -> Dict[str, Any]:
        """Desactiva al empleado en BioAccess y lo elimina del equipo."""
        device = cls._target_device(db, device_id)
        sn = sanitize_device_text(device.serial_number if (device and device.serial_number) else settings.DEFAULT_DEVICE_SN, 64)
        try:
            safe_pin = sanitize_pin(employee_pin)
        except ValueError as e:
            return {"ok": False, "error": str(e)}

        if command_channel() == "local":
            cmd = DeviceCommand(device_id=device.id if device else None, serial_number=sn, command_type="DELETE_USER",
                                command_text=f"DATA DELETE USERINFO PIN={safe_pin}", status="pending")
            db.add(cmd)
            db.commit()
            return {"ok": True, "channel": "local", "command_id": cmd.id, "error": None}

        conn = None
        try:
            conn = get_bioaccess_db_conn()
            cur = conn.cursor()
            cur.execute("UPDATE pers_person SET status = 1, update_time = NOW() WHERE pin = %s;", (safe_pin,))
            next_cmd_id = cls._next_cmd_id(cur)
            content = f"DATA DELETE user Pin={safe_pin}\r\n"
            cur.execute("""
                INSERT INTO adms_devcmd (id, cmd_id, sn, content, commit_time, create_time, app_name, is_imme, op_version)
                VALUES (%s, %s, %s, %s, NOW(), NOW(), 'acc', false, 1);
            """, (uuid.uuid4().hex, next_cmd_id, sn, content))
            conn.commit()
            try:
                get_bioaccess_redis_client().rpush(f"ADMS_COMMON_CMD:{sn}", f"C:{next_cmd_id}:{content}")
            except Exception as re_err:
                logger.warning(f"Aviso actualizando Redis BioAccess en baja PIN {safe_pin}: {re_err}")
            return {"ok": True, "channel": "bioaccess", "cmd_id": next_cmd_id, "error": None}
        except Exception as e:
            logger.warning(f"Error al enviar baja a BioAccess: {e}")
            return {"ok": False, "channel": "bioaccess", "error": f"No se pudo dar de baja en BioAccess: {e}"}
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

    @classmethod
    def sync_two_way(cls, db: Session, device_id: Optional[int] = None) -> Dict[str, Any]:
        """
        1. Subida: envía al equipo/BioAccess los empleados activos cuyos datos difieren.
           Un empleado que aún no existe en BioAccess se envía al equipo una sola vez cada 24 h
           (BioAccess lo registra cuando el equipo reporta el usuario o cuando se enrola).
        2. Descarga: importa altas, plantillas biométricas y marcaciones desde BioAccess.
        """
        from app.models.system_setting import SystemSetting

        device = cls._target_device(db, device_id)
        sn = device.serial_number if (device and device.serial_number) else settings.DEFAULT_DEVICE_SN
        active_employees = db.query(Employee).filter(Employee.is_active == True).all()

        bio_map: Dict[str, tuple] = {}
        read_error = None
        conn = None
        try:
            conn = get_bioaccess_db_conn()
            cur = conn.cursor()
            cur.execute("SELECT id, code, name FROM auth_department;")
            bio_depts = {r[0]: ((r[1] or '').strip(), (r[2] or '').strip()) for r in cur.fetchall()}
            cur.execute("SELECT pin, name, last_name, auth_dept_id, status FROM pers_person;")
            for r in cur.fetchall():
                bio_map[str(r[0]).strip()] = ((r[1] or '').strip(), (r[2] or '').strip(),
                                              bio_depts.get(r[3], (None, None)), r[4] == 0)
        except Exception as e:
            read_error = f"No se pudo leer BioAccess para comparar: {e}"
            logger.warning(read_error)
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

        uploaded, skipped_recent, errors = 0, 0, []
        if read_error is None:
            for emp in active_employees:
                pin = str(emp.biometric_pin).strip()
                first = sanitize_device_text(emp.first_name, 50)
                last = sanitize_device_text(emp.last_name, 50)
                d_code = (emp.department.code or "").strip() if emp.department else None
                d_name = (emp.department.name or "").strip() if emp.department else None

                bio = bio_map.get(pin)
                if bio is None:
                    key = f"twoway_missing_person_{pin}"
                    marker = db.query(SystemSetting).filter(SystemSetting.key == key).first()
                    if marker and marker.value:
                        try:
                            if datetime.fromisoformat(marker.value) > datetime.utcnow() - timedelta(hours=24):
                                skipped_recent += 1
                                continue
                        except ValueError:
                            pass
                    needs = True
                else:
                    b_first, b_last, (b_code, b_name), b_active = bio
                    dept_changed = bool((d_code and d_code != b_code) or (d_name and d_name.lower() != (b_name or "").lower()))
                    needs = b_first != first or b_last != last or dept_changed or b_active != bool(emp.is_active)

                if not needs:
                    continue
                res = cls._push_to_bioaccess_db(emp.biometric_pin, emp.first_name, emp.last_name, sn,
                                                is_active=emp.is_active, dept_code=d_code, dept_name=d_name)
                if res.get("ok"):
                    uploaded += 1
                    if not res.get("person_exists"):
                        key = f"twoway_missing_person_{pin}"
                        marker = db.query(SystemSetting).filter(SystemSetting.key == key).first()
                        if not marker:
                            marker = SystemSetting(key=key, description="Empleado aún no registrado en BioAccess")
                            db.add(marker)
                        marker.value = datetime.utcnow().isoformat()
                        db.commit()
                else:
                    errors.append(f"PIN {pin}: {res.get('error')}")

        try:
            download = BiometricImportService.sync_from_biometric(db)
        except RuntimeError as e:
            download = {"total_employees": 0, "punches_synced": 0, "departments_synced": 0}
            errors.append(str(e))

        if read_error:
            errors.insert(0, read_error)

        status = "success" if not errors else ("partial" if uploaded or download.get("total_employees") else "error")
        return {
            "status": status,
            "downloaded": {
                "departments": download.get("departments_synced", 0),
                "total_employees": download.get("total_employees", 0),
                "punches_synced": download.get("punches_synced", 0)
            },
            "uploaded": {
                "queued_commands": uploaded,
                "skipped_pending_enrollment": skipped_recent,
                "total_active_employees": len(active_employees)
            },
            "errors": errors[:50],
            "message": (f"Doble vía: {uploaded} empleados enviados al SenseFace 2A, "
                        f"{download.get('total_employees', 0)} verificados en el sistema"
                        + (f", {len(errors)} con error." if errors else "."))
        }
