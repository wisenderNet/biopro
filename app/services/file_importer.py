import csv
import io
import pandas as pd
from datetime import datetime
from typing import Dict, Any, List, Optional
from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.models.attendance_raw import AttendanceRaw
from app.models.employee import Employee
from app.models.department import Department
from app.models.sync_history import SyncHistory
from app.schemas.employee import EmployeeImportResult
from app.services.punch_store import PunchInput, store_punches
from app.utils import get_ecuador_now

MAX_IMPORT_BYTES = 20 * 1024 * 1024

class FileImporterService:
    @staticmethod
    def _parse_ts(value) -> Optional[datetime]:
        if isinstance(value, datetime):
            return value
        if hasattr(value, "to_pydatetime"):
            try:
                return value.to_pydatetime()
            except Exception:
                return None
        if isinstance(value, str):
            for fmt in ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M"):
                try:
                    return datetime.strptime(value.strip(), fmt)
                except ValueError:
                    pass
        return None

    @classmethod
    def import_attlog_file(cls, db: Session, file_content: bytes, filename: str) -> Dict[str, Any]:
        """
        Importa marcaciones exportadas por USB (attlog.dat / .txt, separadas por tabulación o coma)
        o desde Excel/CSV con columnas: PIN, Fecha y hora, [Verificación], [Estado].
        """
        if len(file_content) > MAX_IMPORT_BYTES:
            raise HTTPException(status_code=413, detail="El archivo supera el tamaño máximo de 20 MB.")

        history = SyncHistory(started_at=get_ecuador_now(), sync_type="file", status="running")
        db.add(history)
        db.flush()

        punches: List[PunchInput] = []
        total_rows = 0
        skipped = 0

        if filename.endswith(".xlsx") or filename.endswith(".xls"):
            df = pd.read_excel(io.BytesIO(file_content))
            for _, row in df.iterrows():
                total_rows += 1
                pin = str(row.iloc[0]).strip()
                if pin.endswith(".0"):
                    pin = pin[:-2]
                ts = cls._parse_ts(row.iloc[1])
                if not pin or not ts:
                    skipped += 1
                    continue
                verify = int(row.iloc[2]) if len(row) > 2 and str(row.iloc[2]).isdigit() else 15
                state = int(row.iloc[3]) if len(row) > 3 and str(row.iloc[3]).isdigit() else 0
                punches.append(PunchInput(user_pin=pin, timestamp=ts, punch_state=state, verify_type=verify,
                                          source="usb_import", raw_line=f"EXCEL|{pin}|{ts}|{state}"))
        else:
            text_data = file_content.decode("utf-8", errors="ignore")
            for line in text_data.strip().splitlines():
                clean_line = line.strip()
                if not clean_line:
                    continue
                total_rows += 1
                parts = clean_line.split("\t") if "\t" in clean_line else clean_line.split(",")
                if len(parts) < 2:
                    skipped += 1
                    continue
                pin = parts[0].strip()
                ts = cls._parse_ts(parts[1].strip())
                if not pin or not ts:
                    skipped += 1
                    continue
                # attlog.dat (USB): PIN, FECHA, VERIFICACIÓN, ESTADO, WORKCODE
                verify = int(parts[2].strip()) if len(parts) > 2 and parts[2].strip().isdigit() else 15
                state = int(parts[3].strip()) if len(parts) > 3 and parts[3].strip().isdigit() else 0
                punches.append(PunchInput(user_pin=pin, timestamp=ts, punch_state=state, verify_type=verify,
                                          source="usb_import", raw_line=clean_line))

        res = store_punches(db, punches, sync_history_id=history.id)

        history.finished_at = get_ecuador_now()
        history.records_fetched = total_rows
        history.records_inserted = res.inserted
        history.records_duplicated = res.duplicated
        history.status = "success"
        db.commit()

        if res.inserted:
            from app.services.attendance_engine import AttendanceCalculationEngine
            AttendanceCalculationEngine.calculate_for_punches(db, res.pins_dates)

        return {
            "total_rows": total_rows,
            "inserted": res.inserted,
            "duplicated": res.duplicated,
            "skipped": skipped,
            "message": f"Archivo procesado: {res.inserted} marcaciones nuevas importadas, {res.duplicated} duplicados omitidos"
                       + (f", {skipped} filas no válidas." if skipped else ".")
        }

    @staticmethod
    def import_employees_file(db: Session, file_content: bytes, filename: str) -> EmployeeImportResult:
        """
        Importa empleados desde Excel o CSV.
        Columnas esperadas: Codigo, PIN_Biometrico, Nombres, Apellidos, Cedula, Departamento, Cargo, Email, Telefono
        """
        total = 0
        imported = 0
        updated = 0
        errors = []

        if filename.endswith(".xlsx") or filename.endswith(".xls"):
            df = pd.read_excel(io.BytesIO(file_content))
            rows = df.to_dict(orient="records")
        else:
            text = file_content.decode("utf-8", errors="ignore")
            reader = csv.DictReader(io.StringIO(text))
            rows = list(reader)

        # Mapa de departamentos existentes por código y nombre
        dept_map = {d.code.upper(): d.id for d in db.query(Department).all()}
        dept_map.update({d.name.upper(): d.id for d in db.query(Department).all()})

        for row in rows:
            total += 1
            # Normalizar nombres de columnas ignorando mayúsculas/espacios
            norm = {k.strip().lower(): str(v).strip() for k, v in row.items() if k and v is not None}
            
            code = norm.get("codigo") or norm.get("code") or norm.get("employee_code")
            pin = norm.get("pin") or norm.get("pin_biometrico") or norm.get("biometric_pin") or code
            first_name = norm.get("nombres") or norm.get("nombre") or norm.get("first_name")
            last_name = norm.get("apellidos") or norm.get("apellido") or norm.get("last_name") or ""
            doc_id = norm.get("cedula") or norm.get("dni") or norm.get("document_id")
            dept_name = norm.get("departamento") or norm.get("department")
            position = norm.get("cargo") or norm.get("position")
            email = norm.get("email") or norm.get("correo")
            phone = norm.get("telefono") or norm.get("phone")

            if not code or not first_name:
                errors.append(f"Fila {total}: Falta Código o Nombre.")
                continue

            dept_id = None
            if dept_name and dept_name.upper() in dept_map:
                dept_id = dept_map[dept_name.upper()]
            elif dept_name:
                # Crear departamento si no existe, con código único
                base_code = (dept_name[:16].upper().replace(" ", "_")) or "DEP"
                code_try, n = base_code, 1
                while db.query(Department.id).filter(Department.code == code_try).first():
                    n += 1
                    code_try = f"{base_code[:16]}_{n}"
                new_d = Department(code=code_try, name=dept_name[:100])
                db.add(new_d)
                db.flush()
                dept_map[dept_name.upper()] = new_d.id
                dept_id = new_d.id

            # Buscar empleado existente por código o PIN. El PIN de un empleado existente no se
            # cambia (debe coincidir con el registrado en el equipo).
            try:
                with db.begin_nested():
                    emp = db.query(Employee).filter(
                        (Employee.employee_code == code) | (Employee.biometric_pin == pin)
                    ).first()
                    if doc_id:
                        owner = db.query(Employee.id).filter(Employee.document_id == doc_id).first()
                        if owner and (emp is None or owner[0] != emp.id):
                            errors.append(f"Fila {total}: la cédula {doc_id} ya pertenece a otro empleado; se omitió la cédula.")
                            doc_id = None
                    if emp:
                        if emp.biometric_pin != pin:
                            errors.append(f"Fila {total}: el código {code} ya tiene el PIN {emp.biometric_pin}; el PIN {pin} se ignoró.")
                        emp.first_name = first_name[:100]
                        emp.last_name = last_name[:100]
                        if doc_id: emp.document_id = doc_id
                        if dept_id: emp.department_id = dept_id
                        if position: emp.position = position[:100]
                        if email: emp.email = email[:100]
                        if phone: emp.phone = phone[:50]
                        if emp.is_active or emp.deactivated_at is None:
                            emp.is_active = True
                        else:
                            errors.append(f"Fila {total}: {emp.full_name} (PIN {emp.biometric_pin}) está dado de baja; "
                                          "se actualizaron sus datos pero no se reactivó. Reactívelo desde Empleados.")
                        db.flush()
                        updated += 1
                    else:
                        db.add(Employee(
                            employee_code=code[:50], biometric_pin=pin[:50], first_name=first_name[:100],
                            last_name=last_name[:100], document_id=doc_id, department_id=dept_id,
                            position=position, email=email, phone=phone, is_active=True
                        ))
                        db.flush()
                        imported += 1
            except Exception as e:
                errors.append(f"Fila {total}: no se pudo importar ({e.__class__.__name__}).")

        db.commit()
        return EmployeeImportResult(
            total_processed=total,
            imported_count=imported,
            updated_count=updated,
            errors=errors
        )
