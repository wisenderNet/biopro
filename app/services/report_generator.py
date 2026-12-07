import io
import os
from xml.sax.saxutils import escape as xml_escape
from datetime import datetime, date
from typing import List, Dict, Any, Optional
from sqlalchemy.orm import Session
from sqlalchemy import or_
from sqlalchemy.orm import joinedload

from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

from reportlab.lib.pagesizes import letter, landscape
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.pdfgen import canvas

from app.models.employee import Employee
from app.models.department import Department
from app.models.attendance_record import AttendanceProcessed
from app.models.attendance_raw import AttendanceRaw
from app.models.device import Device
from app.models.sync_history import SyncHistory
from app.models.shift import Shift
from app.services.attendance_engine import AttendanceCalculationEngine
from app.models.attendance_record import AttendanceCorrection
from app.utils import get_ecuador_now

MARCACIONES_LIMIT = 10000


def _hrs(minutes: int) -> str:
    return f"{round((minutes or 0) / 60.0, 1)} hrs" if (minutes or 0) > 0 else "-"


def _ot_split(r) -> dict:
    """Minutos de sobretiempo por columna de reporte (regla de empresa: 25% absorbido en 50%)."""
    ot50 = (r.overtime_50_minutes or 0) + (r.overtime_25_minutes or 0)
    ot100 = r.overtime_100_minutes or 0
    # Las horas al 100% de sábado, domingo y feriado se reportan en la columna "Feriado 100%"
    if r.day_type in ("holiday", "weekend"):
        return {"ot_50": ot50, "ot_100": 0, "holiday": ot100}
    return {"ot_50": ot50, "ot_100": ot100, "holiday": 0}


def _safe_cell(value):
    """Evita inyección de fórmulas en Excel (=, +, -, @ al inicio de un texto)."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@") and value not in ("-",) and not value.startswith("-:"):
        return "'" + value
    return value

class NumberedCanvas(canvas.Canvas):
    """Canvas para añadir número de página y fecha en el pie de página del PDF."""
    footer_text = "BioControl — Reporte Oficial de Asistencia Biométrico"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_page_number(num_pages)
            super().showPage()
        super().save()

    def draw_page_number(self, page_count):
        self.saveState()
        self.setFont("Helvetica", 8)
        self.setFillColor(colors.HexColor("#64748b"))
        page_text = f"Página {self._pageNumber} de {page_count}"
        self.drawRightString(750, 18, page_text)
        self.drawString(30, 18, str(self.footer_text)[:120])
        self.restoreState()


class ReportGeneratorService:
    DIAS_SEMANA = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]

    @staticmethod
    def _make_record_meta(r) -> Optional[Dict[str, Any]]:
        if not r:
            return None
        emp = getattr(r, "employee", None)
        shift = getattr(r, "shift", None)
        return {
            "id": r.id,
            "employee_id": r.employee_id,
            "employee_last_name": emp.last_name if emp else "",
            "employee_first_name": emp.first_name if emp else "",
            "employee_name": f"{emp.last_name}, {emp.first_name}" if emp else "",
            "employee_pin": emp.biometric_pin if emp else "",
            "date": r.date.strftime("%Y-%m-%d"),
            "first_check_in": r.first_check_in.isoformat() if r.first_check_in else None,
            "last_check_out": r.last_check_out.isoformat() if r.last_check_out else None,
            "shift_id": r.shift_id,
            "shift_name": shift.name if shift else "N/A",
            "shift_entry": shift.entry_time.strftime("%H:%M:%S") if shift and shift.entry_time else None,
            "shift_exit": shift.exit_time.strftime("%H:%M:%S") if shift and shift.exit_time else None,
            "is_overnight": bool(shift.is_overnight) if shift else False,
            "status": r.status
        }

    @classmethod
    def get_report_data(cls, db: Session, report_type: str, start_date: date, end_date: date, employee_id: Optional[int] = None, department_id: Optional[int] = None) -> Dict[str, Any]:
        """Recopila y estructura los datos para cualquiera de los 11 reportes del sistema."""
        
        # Al generar el reporte se recalcula TODO el rango con la configuración vigente (turnos,
        # casilla 100% del perfil, feriados, permisos, marcaciones y jornadas completadas a mano),
        # para no mostrar nunca datos guardados desactualizados. Respeta períodos cerrados.
        if report_type != "sincronizacion_dispositivos":
            today = get_ecuador_now().date()
            calc_end = min(end_date, today)
            if start_date <= calc_end:
                AttendanceCalculationEngine.calculate_range(
                    db, start_date, calc_end, employee_id=employee_id, department_id=department_id)

        # Filtro base para asistencia procesada (solo empleados activos)
        query = db.query(AttendanceProcessed).join(Employee).options(
            joinedload(AttendanceProcessed.employee).joinedload(Employee.department),
            joinedload(AttendanceProcessed.shift)
        ).filter(
            Employee.is_active == True,
            AttendanceProcessed.date >= start_date,
            AttendanceProcessed.date <= end_date
        )
        if employee_id:
            query = query.filter(AttendanceProcessed.employee_id == employee_id)
        if department_id:
            query = query.filter(Employee.department_id == department_id)

        rows = []
        headers = []
        title = ""
        row_metadata = []
        row_minutes = []
        warnings = []

        if report_type == "diario":
            title = f"Reporte Diario de Asistencia ({start_date} al {end_date})"
            headers = ["Fecha", "Día", "Empleado", "Origen / Motivo", "Turno", "Entrada", "Salida", "Alm. Desc.", "Horas Normal", "Ext 25%", "Ext 50%", "Ext 100%", "Feriado 100%", "Total Horas", "Atraso", "Estado"]
            records = query.order_by(
                Employee.last_name.asc(),
                Employee.first_name.asc(),
                AttendanceProcessed.date.asc()
            ).all()
            for r in records:
                emp = r.employee
                ot = _ot_split(r)
                rows.append([
                    r.date.strftime("%Y-%m-%d"),
                    cls.DIAS_SEMANA[r.date.weekday()],
                    f"{emp.last_name}, {emp.first_name}",
                    r.origin_reference or "Día Regular",
                    r.shift.name if r.shift else "N/A",
                    r.first_check_in.strftime("%H:%M:%S") if r.first_check_in else "--:--",
                    r.last_check_out.strftime("%H:%M:%S") if r.last_check_out else "--:--",
                    f"{r.break_minutes or 0} min",
                    f"{round((r.regular_minutes or 0) / 60.0, 1)} hrs",
                    "-",
                    _hrs(ot["ot_50"]),
                    _hrs(ot["ot_100"]),
                    _hrs(ot["holiday"]),
                    f"{round((r.total_worked_minutes or 0) / 60.0, 1)} hrs",
                    f"{r.late_minutes} min" if (r.late_minutes or 0) > 0 else "-",
                    r.status.upper()
                ])
                row_metadata.append(cls._make_record_meta(r))
                row_minutes.append(ot)

        elif report_type == "mensual_empleado":
            title = f"Reporte Mensual por Empleado ({start_date} al {end_date})"
            headers = ["Fecha", "Día", "Empleado", "Origen / Motivo", "Turno", "Entrada", "Salida", "Break Inicio", "Break Fin", "Horas Reg.", "Ext 25%", "Ext 50%", "Ext 100%", "Feriado 100%", "Total Horas", "Atraso (min)", "Estado"]
            records = query.order_by(
                Employee.last_name.asc(),
                Employee.first_name.asc(),
                AttendanceProcessed.date.asc()
            ).all()
            for r in records:
                emp = r.employee
                ot = _ot_split(r)
                rows.append([
                    r.date.strftime("%Y-%m-%d"),
                    cls.DIAS_SEMANA[r.date.weekday()],
                    f"{emp.last_name}, {emp.first_name}",
                    r.origin_reference or "Día Regular",
                    r.shift.name if r.shift else "N/A",
                    r.first_check_in.strftime("%H:%M:%S") if r.first_check_in else "--:--",
                    r.last_check_out.strftime("%H:%M:%S") if r.last_check_out else "--:--",
                    r.break_out.strftime("%H:%M:%S") if r.break_out else "--:--",
                    r.break_in.strftime("%H:%M:%S") if r.break_in else "--:--",
                    f"{round((r.regular_minutes or 0) / 60.0, 1)} hrs",
                    "-",
                    _hrs(ot["ot_50"]),
                    _hrs(ot["ot_100"]),
                    _hrs(ot["holiday"]),
                    f"{round((r.total_worked_minutes or 0) / 60.0, 1)} hrs",
                    r.late_minutes,
                    r.status.upper()
                ])
                row_metadata.append(cls._make_record_meta(r))
                row_minutes.append(ot)

        elif report_type == "consolidado_departamento":
            title = f"Reporte Consolidado por Departamento ({start_date} al {end_date})"
            headers = ["Departamento", "Total Empleados", "Jornadas Prog.", "Asistencias", "Atrasos", "Ausencias", "Horas Trabajadas", "Ext 25%", "Ext 50%", "Ext 100%", "Feriado 100%", "% Asistencia"]
            dept_query = db.query(Department)
            if department_id:
                dept_query = dept_query.filter(Department.id == department_id)
            groups = [(d.name, d.id) for d in dept_query.order_by(Department.name.asc()).all()]
            if not department_id:
                groups.append(("Sin departamento", None))
            worked_status = ("present", "late", "early_departure")
            for d_name, d_id in groups:
                dept_records = db.query(AttendanceProcessed).join(Employee).filter(
                    Employee.is_active == True,
                    Employee.department_id == d_id if d_id is not None else Employee.department_id.is_(None),
                    AttendanceProcessed.date >= start_date,
                    AttendanceProcessed.date <= end_date
                )
                emp_count_q = db.query(Employee).filter(
                    Employee.is_active == True,
                    Employee.department_id == d_id if d_id is not None else Employee.department_id.is_(None))
                if employee_id:
                    dept_records = dept_records.filter(AttendanceProcessed.employee_id == employee_id)
                    emp_count_q = emp_count_q.filter(Employee.id == employee_id)
                dept_records = dept_records.all()
                emp_count = emp_count_q.count()
                if d_id is None and emp_count == 0:
                    continue
                # Jornadas programadas: días laborables (se excluyen descansos, feriados y permisos)
                scheduled = [r for r in dept_records if r.status in worked_status + ("absent", "missing_punch")
                             and r.day_type == "regular"]
                presents = sum(1 for r in scheduled if r.status in worked_status)
                lates = sum(1 for r in dept_records if (r.late_minutes or 0) > 0)
                absents = sum(1 for r in dept_records if r.status == "absent")
                total_mins = sum(r.total_worked_minutes or 0 for r in dept_records)
                ot = {"ot_50": 0, "ot_100": 0, "holiday": 0}
                for r in dept_records:
                    for k, v in _ot_split(r).items():
                        ot[k] += v
                rate = round((presents / len(scheduled) * 100.0), 1) if scheduled else 100.0
                rows.append([
                    d_name, emp_count, len(scheduled), presents, lates, absents,
                    f"{round(total_mins / 60.0, 1)} hrs", "-",
                    _hrs(ot["ot_50"]), _hrs(ot["ot_100"]), _hrs(ot["holiday"]), f"{rate}%"
                ])

        elif report_type == "marcaciones_detalladas":
            title = f"Reporte Detallado de Marcaciones ({start_date} al {end_date})"
            headers = ["Fecha y Hora", "Día", "Empleado", "PIN Biométrico", "Dispositivo", "Uso en el Cálculo", "Etiqueta del Equipo", "Método Verificación", "Origen"]
            q_raw = db.query(AttendanceRaw).outerjoin(Employee, AttendanceRaw.employee_id == Employee.id).filter(
                (Employee.id.is_(None)) | (Employee.is_active == True),
                AttendanceRaw.timestamp >= datetime.combine(start_date, datetime.min.time()),
                AttendanceRaw.timestamp <= datetime.combine(end_date, datetime.max.time())
            )
            if employee_id:
                q_raw = q_raw.filter(AttendanceRaw.employee_id == employee_id)
            if department_id:
                q_raw = q_raw.filter(Employee.department_id == department_id)
            total_raw = q_raw.count()
            records_raw = q_raw.order_by(
                Employee.last_name.asc().nullslast(),
                Employee.first_name.asc().nullslast(),
                AttendanceRaw.user_pin.asc(),
                AttendanceRaw.timestamp.asc()
            ).limit(MARCACIONES_LIMIT).all()
            if total_raw > MARCACIONES_LIMIT:
                warnings.append(f"Se muestran {MARCACIONES_LIMIT} de {total_raw} marcaciones. Reduzca el rango de fechas o filtre por empleado.")

            from app.services.punch_roles import interpret_punches, ROLE_LABELS
            roles = interpret_punches(db, records_raw)
            p_map = {0: "Entrada (Check-In)", 1: "Salida (Check-Out)", 2: "Salida Break", 3: "Entrada Break", 4: "Entrada Extra", 5: "Salida Extra"}
            v_map = {15: "Rostro (SenseFace)", 1: "Huella", 3: "Contraseña", 4: "Tarjeta RFID"}
            for r in records_raw:
                emp = r.employee
                day_name = cls.DIAS_SEMANA[r.timestamp.weekday()]
                rows.append([
                    r.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                    day_name,
                    f"{emp.last_name}, {emp.first_name}" if emp else f"Sin asignar (PIN {r.user_pin})",
                    r.user_pin,
                    r.device.name if r.device else "Carga Archivo/ADMS",
                    ROLE_LABELS[roles.get(r.id, "pending")],
                    p_map.get(r.punch_state, f"Estado {r.punch_state}"),
                    v_map.get(r.verify_type, f"Tipo {r.verify_type}"),
                    r.source
                ])

        elif report_type == "atrasos":
            title = f"Reporte de Atrasos e Impuntualidad ({start_date} al {end_date})"
            headers = ["Fecha", "Día", "Empleado", "Departamento", "Hora Programada", "Hora Entrada", "Minutos Atraso", "Justificación"]
            records = query.filter(AttendanceProcessed.late_minutes > 0).order_by(
                Employee.last_name.asc(),
                Employee.first_name.asc(),
                AttendanceProcessed.date.asc()
            ).all()
            justif = {}
            if records:
                for c in db.query(AttendanceCorrection).filter(
                    AttendanceCorrection.attendance_processed_id.in_([r.id for r in records])
                ).order_by(AttendanceCorrection.created_at.asc()).all():
                    justif[c.attendance_processed_id] = c.reason
            for r in records:
                emp = r.employee
                day_name = cls.DIAS_SEMANA[r.date.weekday()]
                sched_entry = r.shift.entry_time.strftime("%H:%M:%S") if r.shift else "--:--"
                real_entry = r.first_check_in.strftime("%H:%M:%S") if r.first_check_in else "--:--"
                rows.append([
                    r.date.strftime("%Y-%m-%d"),
                    day_name,
                    f"{emp.last_name}, {emp.first_name}",
                    emp.department.name if emp.department else "Sin Asignar",
                    sched_entry,
                    real_entry,
                    f"{r.late_minutes} min",
                    justif.get(r.id) or "No justificado"
                ])

        elif report_type == "salidas_anticipadas":
            title = f"Reporte de Salidas Anticipadas ({start_date} al {end_date})"
            headers = ["Fecha", "Día", "Empleado", "Departamento", "Hora Salida Prog.", "Hora Salida Real", "Minutos Anticipación", "Observaciones"]
            records = query.filter(AttendanceProcessed.early_departure_minutes > 0).order_by(
                Employee.last_name.asc(),
                Employee.first_name.asc(),
                AttendanceProcessed.date.asc()
            ).all()
            for r in records:
                emp = r.employee
                day_name = cls.DIAS_SEMANA[r.date.weekday()]
                sched_exit = r.shift.exit_time.strftime("%H:%M:%S") if r.shift else "--:--"
                real_exit = r.last_check_out.strftime("%H:%M:%S") if r.last_check_out else "--:--"
                rows.append([
                    r.date.strftime("%Y-%m-%d"),
                    day_name,
                    f"{emp.last_name}, {emp.first_name}",
                    emp.department.name if emp.department else "Sin Asignar",
                    sched_exit,
                    real_exit,
                    f"{r.early_departure_minutes} min",
                    r.notes or ""
                ])

        elif report_type == "ausencias_faltas":
            title = f"Reporte de Ausencias y Faltas de Marcación ({start_date} al {end_date})"
            headers = ["Fecha", "Día", "Empleado", "Departamento", "Tipo Incidencia", "Detalles", "Acción Requerida"]
            records = query.filter(AttendanceProcessed.status.in_(["absent", "missing_punch"])).order_by(
                Employee.last_name.asc(),
                Employee.first_name.asc(),
                AttendanceProcessed.date.asc()
            ).all()
            for r in records:
                emp = r.employee
                day_name = cls.DIAS_SEMANA[r.date.weekday()]
                tipo = "Ausencia Injustificada" if r.status == "absent" else "Falta Marcación (Incompleto)"
                rows.append([
                    r.date.strftime("%Y-%m-%d"),
                    day_name,
                    f"{emp.last_name}, {emp.first_name}",
                    emp.department.name if emp.department else "Sin Asignar",
                    tipo,
                    r.notes or "",
                    "Revisión y Aprobación de Supervisor"
                ])
                row_metadata.append(cls._make_record_meta(r))

        elif report_type == "horas_trabajadas":
            title = f"Reporte de Horas Trabajadas y Efectivas ({start_date} al {end_date})"
            headers = ["Empleado", "Departamento", "Días Laborados", "Horas Regulares", "Horas Extras", "Total Horas"]
            emp_q = db.query(Employee).filter(Employee.is_active == True)
            if employee_id:
                emp_q = emp_q.filter(Employee.id == employee_id)
            if department_id:
                emp_q = emp_q.filter(Employee.department_id == department_id)
            employees = emp_q.order_by(Employee.last_name.asc(), Employee.first_name.asc()).all()

            for emp in employees:
                e_records = query.filter(
                    AttendanceProcessed.employee_id == emp.id,
                    AttendanceProcessed.total_worked_minutes > 0
                ).all()
                days_worked = len(e_records)
                if not days_worked and (employee_id is None):
                    all_emp_records = query.filter(AttendanceProcessed.employee_id == emp.id).all()
                    if not all_emp_records:
                        continue
                reg_h = round(sum(r.regular_minutes for r in e_records) / 60.0, 1)
                ot_h = round(sum(sum(_ot_split(r).values()) for r in e_records) / 60.0, 1)
                total_h = round(sum(r.total_worked_minutes for r in e_records) / 60.0, 1)
                rows.append([
                    f"{emp.last_name}, {emp.first_name}",
                    emp.department.name if emp.department else "Sin Asignar",
                    days_worked,
                    f"{reg_h} hrs",
                    f"{ot_h} hrs" if ot_h > 0 else "-",
                    f"{total_h} hrs"
                ])

        elif report_type == "horas_extras":
            title = f"Reporte Detallado de Horas Extras Autorizadas ({start_date} al {end_date})"
            headers = ["Fecha", "Día", "Empleado", "Departamento", "Origen / Motivo", "Hora Salida", "Ext 25% (hrs)", "Ext 50% (hrs)", "Ext 100% (hrs)", "Feriado 100% (hrs)", "Total Horas Extras"]
            records = query.filter(
                or_(
                    AttendanceProcessed.overtime_25_minutes > 0,
                    AttendanceProcessed.overtime_50_minutes > 0,
                    AttendanceProcessed.overtime_100_minutes > 0,
                    AttendanceProcessed.overtime_day_minutes > 0,
                    AttendanceProcessed.overtime_night_minutes > 0
                )
            ).order_by(
                Employee.last_name.asc(),
                Employee.first_name.asc(),
                AttendanceProcessed.date.asc()
            ).all()
            for r in records:
                emp = r.employee
                ot = _ot_split(r)
                if sum(ot.values()) == 0:
                    continue
                rows.append([
                    r.date.strftime("%Y-%m-%d"),
                    cls.DIAS_SEMANA[r.date.weekday()],
                    f"{emp.last_name}, {emp.first_name}",
                    emp.department.name if emp.department else "Sin Asignar",
                    r.origin_reference or "Día Regular",
                    r.last_check_out.strftime("%H:%M:%S") if r.last_check_out else "--:--",
                    "-",
                    _hrs(ot["ot_50"]),
                    _hrs(ot["ot_100"]),
                    _hrs(ot["holiday"]),
                    f"{round(sum(ot.values()) / 60.0, 1)} hrs"
                ])
                row_metadata.append(cls._make_record_meta(r))
                row_minutes.append(ot)

        elif report_type == "incidencias_pendientes":
            title = f"Reporte de Incidencias Pendientes de Revisión ({start_date} al {end_date})"
            headers = ["Fecha", "Día", "Empleado", "Incidencia", "Marcación Entrada", "Marcación Salida", "Estado Actual", "Observación"]
            records = query.filter(
                AttendanceProcessed.is_manually_corrected == False,
                or_(
                    AttendanceProcessed.status.in_(["missing_punch", "absent"]),
                    AttendanceProcessed.late_minutes > 30,
                    AttendanceProcessed.early_departure_minutes > 30
                )
            ).order_by(
                Employee.last_name.asc(),
                Employee.first_name.asc(),
                AttendanceProcessed.date.asc()
            ).all()
            for r in records:
                emp = r.employee
                day_name = cls.DIAS_SEMANA[r.date.weekday()]
                rows.append([
                    r.date.strftime("%Y-%m-%d"),
                    day_name,
                    f"{emp.last_name}, {emp.first_name}",
                    r.status.upper(),
                    r.first_check_in.strftime("%H:%M:%S") if r.first_check_in else "--:--",
                    r.last_check_out.strftime("%H:%M:%S") if r.last_check_out else "--:--",
                    "PENDIENTE REVISIÓN",
                    r.notes or ""
                ])
                row_metadata.append(cls._make_record_meta(r))

        elif report_type == "sincronizacion_dispositivos":
            title = "Reporte de Sincronización y Estado de Dispositivos Biométricos"
            headers = ["ID", "Fecha/Hora Inicio", "Dispositivo", "Tipo Sync", "Estado", "Leídos", "Nuevos", "Duplicados", "Mensaje de Error"]
            syncs = db.query(SyncHistory).order_by(SyncHistory.started_at.desc()).limit(500).all()
            for s in syncs:
                rows.append([
                    s.id,
                    s.started_at.strftime("%Y-%m-%d %H:%M:%S"),
                    s.device.name if s.device else "Carga de Archivo USB/ADMS",
                    s.sync_type.upper(),
                    s.status.upper(),
                    s.records_fetched,
                    s.records_inserted,
                    s.records_duplicated,
                    s.error_message or "Completado exitosamente"
                ])

        company = None
        try:
            from app.models.company_setting import CompanySetting
            cfg = CompanySetting.get_settings(db)
            company = {
                "name": cfg.company_name or "BioControl - SenseFace 2A",
                "tax_id": cfg.tax_id or "",
                "address": cfg.address or "",
                "phone": cfg.phone or "",
                "email": cfg.email or "",
                "logo_url": cfg.logo_url or "",
                "report_header": cfg.report_header or "Departamento de Talento Humano - Control de Asistencia y Nómina",
                "report_footer": cfg.report_footer or "Documento oficial generado por BioControl. Uso confidencial y reservado.",
                "report_signatures": bool(cfg.report_signatures),
                "signature_1_title": cfg.signature_1_title or "Elaborado por (RRHH)",
                "signature_2_title": cfg.signature_2_title or "Revisado por (Jefatura)",
                "signature_3_title": cfg.signature_3_title or "Aprobado por (Gerencia)"
            }
        except Exception:
            company = {
                "name": "BioControl - SenseFace 2A",
                "tax_id": "",
                "address": "",
                "phone": "",
                "email": "",
                "logo_url": "",
                "report_header": "Departamento de Talento Humano",
                "report_footer": "Documento oficial generado por BioControl.",
                "report_signatures": False,
                "signature_1_title": "Elaborado por",
                "signature_2_title": "Revisado por",
                "signature_3_title": "Aprobado por"
            }

        return {
            "title": title,
            "headers": headers,
            "rows": rows,
            "row_metadata": row_metadata,
            "row_minutes": row_minutes,
            "warnings": warnings,
            "start_date": str(start_date),
            "end_date": str(end_date),
            "total_records": len(rows),
            "company": company
        }

    @classmethod
    def export_to_excel(cls, report_data: Dict[str, Any]) -> io.BytesIO:
        """Genera un archivo Excel (.xlsx) profesional con estilos y anchos de columna automáticos."""
        wb = Workbook()
        ws = wb.active
        ws.title = "Reporte"
        ws.views.sheetView[0].showGridLines = True

        # Paleta de colores corporativa
        header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid") # Navy blue
        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        title_font = Font(name="Calibri", size=16, bold=True, color="1E3A8A")
        subtitle_font = Font(name="Calibri", size=10, italic=True, color="64748B")
        regular_font = Font(name="Calibri", size=10)
        border_thin = Border(
            left=Side(style='thin', color='E2E8F0'),
            right=Side(style='thin', color='E2E8F0'),
            top=Side(style='thin', color='E2E8F0'),
            bottom=Side(style='thin', color='E2E8F0')
        )
        zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")

        company = report_data.get("company", {})
        comp_name = company.get("name") or "BioControl - SenseFace 2A"
        tax_str = f" | RUC: {company['tax_id']}" if company.get("tax_id") else ""
        header_sub = f" | {company['report_header']}" if company.get("report_header") else ""

        title_val = f"{comp_name} — {report_data['title']}" if comp_name and comp_name not in report_data["title"] else report_data["title"]

        # Título principal y membrete corporativo
        ws.cell(row=1, column=1, value=_safe_cell(title_val)).font = title_font
        ws.cell(row=2, column=1, value=f"Generado el: {get_ecuador_now().strftime('%Y-%m-%d %H:%M:%S')} | Total Registros: {report_data['total_records']}{header_sub}{tax_str}").font = subtitle_font
        
        headers = report_data["headers"]
        headers_lower = [str(h).lower() for h in headers]
        emp_col_idx = None
        for i, h in enumerate(headers_lower):
            if "empleado" in h:
                emp_col_idx = i
                break

        # Banner para el primer colaborador en fila 3 si el reporte se agrupa por empleado
        if emp_col_idx is not None and report_data.get("rows"):
            first_emp = report_data["rows"][0][emp_col_idx]
            ws.merge_cells(start_row=3, start_column=1, end_row=3, end_column=len(headers))
            b_cell = ws.cell(row=3, column=1, value=_safe_cell(f"COLABORADOR: {first_emp}"))
            b_cell.font = Font(name="Calibri", size=11, bold=True, color="1E3A8A")
            b_cell.fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
            b_cell.alignment = Alignment(horizontal="left", vertical="center")

        start_row = 4

        # Encabezados
        for col_idx, header in enumerate(headers, start=1):
            cell = ws.cell(row=start_row, column=col_idx, value=header)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        # Detección de columnas para resumen de Horas Extras ("Total HE") por empleado

        ext_25_col_idx = next((i for i, h in enumerate(headers_lower) if "25%" in h), None)
        ext_50_col_idx = next((i for i, h in enumerate(headers_lower) if "50%" in h), None)
        ext_100_col_idx = next((i for i, h in enumerate(headers_lower) if "100%" in h and "feriado" not in h), None)
        holiday_col_idx = next((i for i, h in enumerate(headers_lower) if "feriado" in h), None)
        total_col_idx = next((i for i, h in enumerate(headers_lower) if "total hora" in h or "total horas" in h), None)

        normal_col_idx = None
        for i, h in enumerate(headers_lower):
            if "horas normal" in h or "horas reg" in h or "hora salida" in h:
                normal_col_idx = i
                break
        if normal_col_idx is None and ext_25_col_idx is not None and ext_25_col_idx > 0:
            normal_col_idx = ext_25_col_idx - 1

        has_summary = (emp_col_idx is not None and ext_50_col_idx is not None and normal_col_idx is not None)

        status_col_idx = next((i for i, h in enumerate(headers_lower) if h == "estado" or "estado" in h or "incidencia" in h), None)
        entry_col_idx = next((i for i, h in enumerate(headers_lower) if h == "entrada" or "hora entrada" in h), None)
        exit_col_idx = next((i for i, h in enumerate(headers_lower) if h == "salida" or "hora salida" in h), None)

        incomplete_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid") # Amber 100
        incomplete_font = Font(name="Calibri", size=10, bold=True, color="9A3412")
        incomplete_border = Border(
            left=Side(style='medium', color='F59E0B'),
            right=Side(style='thin', color='FDE68A'),
            top=Side(style='thin', color='FDE68A'),
            bottom=Side(style='thin', color='FDE68A')
        )

        def _parse_val(val) -> float:
            if val is None or val == "-":
                return 0.0
            if isinstance(val, (int, float)):
                return float(val)
            s = str(val).replace("hrs", "").replace("hr", "").strip()
            try:
                return float(s)
            except ValueError:
                return 0.0

        def _fmt_sum(val: float):
            r = round(val, 2)
            return int(r) if r == int(r) else r

        summary_font = Font(name="Calibri", size=10, bold=True, color="000000")
        summary_border = Border(
            left=Side(style='thin', color='000000'),
            right=Side(style='thin', color='000000'),
            top=Side(style='thin', color='000000'),
            bottom=Side(style='thin', color='000000')
        )
        yellow_fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")

        row_minutes = report_data.get("row_minutes") or []
        use_minutes = len(row_minutes) == len(report_data["rows"]) and len(row_minutes) > 0

        def _write_summary_row(ws, row_num, sums):
            # Columna normal_col_idx: Etiqueta "Total HE"
            cell_label = ws.cell(row=row_num, column=normal_col_idx + 1, value="Total HE")
            cell_label.font = summary_font
            cell_label.alignment = Alignment(horizontal="center", vertical="center")
            cell_label.border = summary_border

            # Regla de empresa: absorber todo el 25% en 50%. Con minutos exactos se redondea una sola vez.
            if use_minutes:
                sums = {k: v / 60.0 for k, v in sums.items()}
            total_50 = sums["ot_50"] + sums["ot_25"]

            # Columnas de desglose de Horas Extras
            for c_idx, sum_val in [
                (ext_25_col_idx, 0),
                (ext_50_col_idx, total_50),
                (ext_100_col_idx, sums["ot_100"]),
                (holiday_col_idx, sums["holiday"])
            ]:
                if c_idx is not None:
                    c = ws.cell(row=row_num, column=c_idx + 1, value=_fmt_sum(sum_val))
                    c.font = summary_font
                    c.alignment = Alignment(horizontal="center", vertical="center")
                    c.border = summary_border

            # Columna Total Horas (con relleno amarillo brillante FFFF00)
            if total_col_idx is not None:
                tot = total_50 + sums["ot_100"] + sums["holiday"]
                c_tot = ws.cell(row=row_num, column=total_col_idx + 1, value=_fmt_sum(tot))
                c_tot.font = summary_font
                c_tot.alignment = Alignment(horizontal="center", vertical="center")
                c_tot.fill = yellow_fill
                c_tot.border = summary_border

        # Filas de datos
        current_row = start_row + 1
        current_emp = None
        emp_sums = {"ot_25": 0.0, "ot_50": 0.0, "ot_100": 0.0, "holiday": 0.0}

        for row_i, row_data in enumerate(report_data["rows"]):
            emp_val = row_data[emp_col_idx] if emp_col_idx is not None and emp_col_idx < len(row_data) else None
            if has_summary and current_emp is not None and emp_val != current_emp:
                _write_summary_row(ws, current_row, emp_sums)
                current_row += 1
                emp_sums = {"ot_25": 0.0, "ot_50": 0.0, "ot_100": 0.0, "holiday": 0.0}

                # Fila de separación y nuevo encabezado para el siguiente colaborador
                current_row += 1
                ws.merge_cells(start_row=current_row, start_column=1, end_row=current_row, end_column=len(headers))
                banner_cell = ws.cell(row=current_row, column=1, value=_safe_cell(f"COLABORADOR: {emp_val}"))
                banner_cell.font = Font(name="Calibri", size=11, bold=True, color="1E3A8A")
                banner_cell.fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
                banner_cell.alignment = Alignment(horizontal="left", vertical="center")
                current_row += 1

                for col_idx, header in enumerate(headers, start=1):
                    cell = ws.cell(row=current_row, column=col_idx, value=header)
                    is_holiday = "feriado" in str(header).lower()
                    cell.fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid") if is_holiday else header_fill
                    cell.font = Font(name="Calibri", size=10, bold=True, color="9A3412" if is_holiday else "FFFFFF")
                    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                current_row += 1

            current_emp = emp_val

            if has_summary and use_minutes:
                mins = row_minutes[row_i]
                emp_sums["ot_50"] += mins.get("ot_50", 0)
                emp_sums["ot_100"] += mins.get("ot_100", 0)
                emp_sums["holiday"] += mins.get("holiday", 0)
            elif has_summary:
                if ext_25_col_idx is not None and ext_25_col_idx < len(row_data):
                    emp_sums["ot_25"] += _parse_val(row_data[ext_25_col_idx])
                if ext_50_col_idx is not None and ext_50_col_idx < len(row_data):
                    emp_sums["ot_50"] += _parse_val(row_data[ext_50_col_idx])
                if ext_100_col_idx is not None and ext_100_col_idx < len(row_data):
                    emp_sums["ot_100"] += _parse_val(row_data[ext_100_col_idx])
                if holiday_col_idx is not None and holiday_col_idx < len(row_data):
                    emp_sums["holiday"] += _parse_val(row_data[holiday_col_idx])

            # Detección de marcación incompleta (solo 1 registrada y no se pueden calcular horas)
            is_incomplete = False
            if status_col_idx is not None and status_col_idx < len(row_data):
                st = str(row_data[status_col_idx]).upper()
                if st in ("MISSING_PUNCH", "INCOMPLETO") or "FALTA MARCACIÓN" in st:
                    is_incomplete = True
            if not is_incomplete and entry_col_idx is not None and exit_col_idx is not None and entry_col_idx < len(row_data) and exit_col_idx < len(row_data):
                e_val = str(row_data[entry_col_idx]).strip()
                s_val = str(row_data[exit_col_idx]).strip()
                has_in = bool(e_val and e_val not in ("--:--", "-"))
                has_out = bool(s_val and s_val not in ("--:--", "-"))
                if (has_in and not has_out) or (not has_in and has_out):
                    is_incomplete = True

            use_zebra = (current_row % 2 == 0)
            for col_idx, val in enumerate(row_data, start=1):
                # Absorción estricta de 25% a 50% en las celdas de Excel
                c_0 = col_idx - 1
                if ext_25_col_idx is not None and c_0 == ext_25_col_idx:
                    val = "-"
                elif ext_50_col_idx is not None and c_0 == ext_50_col_idx:
                    raw_50 = _parse_val(val)
                    raw_25 = _parse_val(row_data[ext_25_col_idx]) if ext_25_col_idx < len(row_data) else 0.0
                    merged_50 = raw_50 + raw_25
                    val = f"{round(merged_50, 1)} hrs" if merged_50 > 0 else "-"

                cell = ws.cell(row=current_row, column=col_idx, value=_safe_cell(val))
                cell.font = regular_font
                if is_incomplete:
                    cell.fill = incomplete_fill
                    cell.border = incomplete_border
                    if status_col_idx is not None and (col_idx - 1) == status_col_idx:
                        cell.font = incomplete_font
                else:
                    cell.border = border_thin
                    if use_zebra:
                        cell.fill = zebra_fill
                if isinstance(val, (int, float)):
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                elif str(val).strip() == "-":
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                else:
                    cell.alignment = Alignment(horizontal="left", vertical="center")
            current_row += 1

        if has_summary and current_emp is not None:
            _write_summary_row(ws, current_row, emp_sums)
            current_row += 1

        # Bloque de firmas si está habilitado en configuración corporativa
        if company.get("report_signatures"):
            last_r = ws.max_row + 3
            sig1 = company.get("signature_1_title") or "Elaborado por (RRHH)"
            sig2 = company.get("signature_2_title") or "Revisado por (Jefatura)"
            sig3 = company.get("signature_3_title") or "Aprobado por (Gerencia)"

            c1 = 2
            c2 = max(3, len(headers) // 2)
            c3 = max(4, len(headers) - 2)

            for col_pos, sig_title in [(c1, sig1), (c2, sig2), (c3, sig3)]:
                ws.cell(row=last_r, column=col_pos, value="____________________________").alignment = Alignment(horizontal="center")
                lbl = ws.cell(row=last_r + 1, column=col_pos, value=sig_title)
                lbl.font = Font(name="Calibri", size=10, bold=True, color="1E3A8A")
                lbl.alignment = Alignment(horizontal="center")

        # Ajuste dinámico de ancho de columnas
        for col in ws.columns:
            max_len = 0
            col_letter = get_column_letter(col[0].column)
            for cell in col:
                val_str = str(cell.value or "")
                if len(val_str) > max_len:
                    max_len = len(val_str)
            ws.column_dimensions[col_letter].width = max(max_len + 3, 12)

        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        return output

    @classmethod
    def export_to_pdf(cls, report_data: Dict[str, Any]) -> io.BytesIO:
        """Genera un archivo PDF profesional apaisado (Landscape) con paginación y diseño corporativo."""
        output = io.BytesIO()
        doc = SimpleDocTemplate(
            output,
            pagesize=landscape(letter),
            rightMargin=30,
            leftMargin=30,
            topMargin=30,
            bottomMargin=40
        )

        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            name="ReportTitle",
            parent=styles["Heading1"],
            fontSize=15,
            leading=18,
            textColor=colors.HexColor("#1e3a8a"),
            fontName="Helvetica-Bold",
            spaceAfter=4
        )
        meta_style = ParagraphStyle(
            name="ReportMeta",
            parent=styles["Normal"],
            fontSize=9,
            leading=12,
            textColor=colors.HexColor("#64748b"),
            spaceAfter=12
        )
        cell_style = ParagraphStyle(
            name="TableCell",
            parent=styles["Normal"],
            fontSize=8,
            leading=10,
            textColor=colors.HexColor("#1e293b")
        )
        header_cell_style = ParagraphStyle(
            name="TableHeaderCell",
            parent=styles["Normal"],
            fontSize=8,
            leading=10,
            textColor=colors.white,
            fontName="Helvetica-Bold",
            alignment=1
        )

        company = report_data.get("company", {})
        esc = lambda v: xml_escape(str(v if v is not None else ""))
        comp_name = esc(company.get("name") or "BioControl - SenseFace 2A")
        tax_str = f" &nbsp;|&nbsp; RUC: {esc(company['tax_id'])}" if company.get("tax_id") else ""
        header_sub = esc(company.get("report_header") or "Departamento de Talento Humano - Control de Asistencia y Nómina")
        NumberedCanvas.footer_text = company.get("report_footer") or f"{company.get('name') or 'BioControl'} — Reporte Oficial de Asistencia"

        # Verificar si existe logotipo válido en el sistema
        logo_path = None
        if company.get("logo_url"):
            rel = company["logo_url"].lstrip("/")
            if rel.startswith("static/"):
                rel = rel[len("static/"):]
            candidate_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", rel)
            if os.path.exists(candidate_path) and not candidate_path.lower().endswith(".svg"):
                logo_path = candidate_path

        company_style = ParagraphStyle(
            name="ReportCompanyName",
            parent=styles["Normal"],
            fontSize=13,
            leading=16,
            textColor=colors.HexColor("#1e3a8a"),
            fontName="Helvetica-Bold"
        )
        company_sub_style = ParagraphStyle(
            name="ReportCompanySub",
            parent=styles["Normal"],
            fontSize=8,
            leading=11,
            textColor=colors.HexColor("#475569")
        )

        elements = []
        info_flowables = [
            Paragraph(f"<b>{comp_name}</b>{tax_str}", company_style),
            Paragraph(header_sub, company_sub_style),
            Spacer(1, 3),
            Paragraph(esc(report_data["title"]), title_style),
            Paragraph(f"Generado: {get_ecuador_now().strftime('%d/%m/%Y %H:%M:%S')} &nbsp;|&nbsp; Rango: {esc(report_data['start_date'])} al {esc(report_data['end_date'])} &nbsp;|&nbsp; Total registros: {report_data['total_records']}", meta_style)
        ]
        for w in report_data.get("warnings") or []:
            info_flowables.append(Paragraph(f"<b>Aviso:</b> {esc(w)}", meta_style))

        if logo_path:
            try:
                # Ancho total disponible aprox 732 puntos en apaisado
                img = Image(logo_path, width=80, height=40, kind='proportional')
                header_table = Table([[img, info_flowables]], colWidths=[90, 642])
                header_table.setStyle(TableStyle([
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 0),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                    ('TOPPADDING', (0, 0), (-1, -1), 0),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(header_table)
            except Exception:
                elements.extend(info_flowables)
        else:
            elements.extend(info_flowables)

        # Construir tabla
        headers = [Paragraph(esc(h), header_cell_style) for h in report_data["headers"]]
        table_data = [headers]

        for row in report_data["rows"]:
            wrapped_row = [Paragraph(esc(val), cell_style) for val in row]
            table_data.append(wrapped_row)

        col_count = len(report_data["headers"])
        # Ancho total disponible aprox 732 puntos en carta apaisada con márgenes 30
        col_width = 732.0 / col_count

        headers_lower = [str(h).lower() for h in report_data.get("headers", [])]
        status_col = next((i for i, h in enumerate(headers_lower) if "estado" in h or "incidencia" in h), None)
        entry_col = next((i for i, h in enumerate(headers_lower) if h == "entrada"), None)
        exit_col = next((i for i, h in enumerate(headers_lower) if h == "salida"), None)

        table_styles = [
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1e3a8a')),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('LEFTPADDING', (0, 0), (-1, -1), 3),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#e2e8f0')),
        ]

        # Resaltar filas incompletas en PDF
        for r_i, r_data in enumerate(report_data["rows"], start=1):
            is_inc = False
            if status_col is not None and status_col < len(r_data):
                st = str(r_data[status_col]).upper()
                if st in ("MISSING_PUNCH", "INCOMPLETO") or "FALTA MARCACIÓN" in st:
                    is_inc = True
            if not is_inc and entry_col is not None and exit_col is not None and entry_col < len(r_data) and exit_col < len(r_data):
                e_v = str(r_data[entry_col]).strip()
                s_v = str(r_data[exit_col]).strip()
                has_in = bool(e_v and e_v not in ("--:--", "-"))
                has_out = bool(s_v and s_v not in ("--:--", "-"))
                if (has_in and not has_out) or (not has_in and has_out):
                    is_inc = True

            if is_inc:
                table_styles.append(('BACKGROUND', (0, r_i), (-1, r_i), colors.HexColor('#fef3c7')))

        t = Table(table_data, colWidths=[col_width] * col_count, repeatRows=1)
        t.setStyle(TableStyle(table_styles))

        elements.append(t)

        # Bloque de firmas oficial si está habilitado
        if company.get("report_signatures"):
            elements.append(Spacer(1, 24))
            sig1 = company.get("signature_1_title") or "Elaborado por (RRHH)"
            sig2 = company.get("signature_2_title") or "Revisado por (Jefatura)"
            sig3 = company.get("signature_3_title") or "Aprobado por (Gerencia)"

            sig_style = ParagraphStyle(
                name="SignatureText",
                parent=styles["Normal"],
                fontSize=8,
                alignment=1,
                textColor=colors.HexColor("#334155")
            )
            sig_table_data = [
                [
                    Paragraph("________________________________________", sig_style),
                    Paragraph("________________________________________", sig_style),
                    Paragraph("________________________________________", sig_style)
                ],
                [
                    Paragraph(f"<b>{esc(sig1)}</b>", sig_style),
                    Paragraph(f"<b>{esc(sig2)}</b>", sig_style),
                    Paragraph(f"<b>{esc(sig3)}</b>", sig_style)
                ]
            ]
            sig_col_w = 732.0 / 3.0
            sig_table = Table(sig_table_data, colWidths=[sig_col_w, sig_col_w, sig_col_w])
            sig_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 2),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
            ]))
            elements.append(sig_table)

        doc.build(elements, canvasmaker=NumberedCanvas)
        output.seek(0)
        return output
