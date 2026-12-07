import os
import sys
from datetime import date
from sqlalchemy import or_

from app.database import SessionLocal
from app.models.employee import Employee
from app.models.holiday import Holiday
from app.models.attendance_record import AttendanceProcessed
from app.services.attendance_engine import AttendanceCalculationEngine

def recalc_all_holidays():
    db = SessionLocal()
    try:
        # Obtener todos los feriados
        holidays = db.query(Holiday).all()
        print(f"Total feriados registrados en BD: {len(holidays)}")
        for h in holidays:
            print(f" - Feriado: {h.name} ({h.date})")

        # Buscar registros de asistencia en fechas de feriado que tengan marcaciones
        recalculated_count = 0
        for h in holidays:
            records = db.query(AttendanceProcessed).filter(
                AttendanceProcessed.date == h.date,
                AttendanceProcessed.first_check_in.isnot(None),
                AttendanceProcessed.last_check_out.isnot(None)
            ).all()
            print(f"\nProcesando feriado '{h.name}' ({h.date}): {len(records)} registros con marcación completa...")
            for r in records:
                emp = r.employee
                prev_reg = r.regular_minutes
                prev_ot100 = r.overtime_100_minutes
                
                new_rec = AttendanceCalculationEngine.process_day(db, emp, h.date, force_recalculate=True)
                recalculated_count += 1
                if prev_reg > 0 or prev_ot100 != new_rec.overtime_100_minutes:
                    print(f"  [ACTUALIZADO] {emp.last_name}, {emp.first_name} ({emp.employee_code}): "
                          f"Normal: {prev_reg/60:.1f}h -> {new_rec.regular_minutes/60:.1f}h | "
                          f"Feriado 100%: {prev_ot100/60:.1f}h -> {new_rec.overtime_100_minutes/60:.1f}h | "
                          f"Total: {new_rec.total_worked_minutes/60:.1f}h")

        db.commit()
        print(f"\nTOTAL REGISTROS DE FERIADOS RECALCULADOS EXITOSAMENTE: {recalculated_count}")

        # Verificación específica de Luis Miguel Anastacio
        print("\n--- VERIFICACIÓN ESPECÍFICA: LUIS MIGUEL ANASTACIO ---")
        luis = db.query(Employee).filter(
            or_(
                Employee.last_name.ilike("%Anastacio%"),
                Employee.first_name.ilike("%Anastacio%")
            )
        ).first()
        if luis:
            for check_date in [date(2026, 11, 2), date(2026, 11, 3)]:
                rec = db.query(AttendanceProcessed).filter(
                    AttendanceProcessed.employee_id == luis.id,
                    AttendanceProcessed.date == check_date
                ).first()
                if rec:
                    print(f"Fecha: {rec.date} ({rec.day_type}) | Origen: {rec.origin_reference}")
                    print(f"  Entrada: {rec.first_check_in} | Salida: {rec.last_check_out}")
                    print(f"  Horas Normal: {rec.regular_minutes/60.0:.1f} hrs")
                    print(f"  Ext 25%: {rec.overtime_25_minutes/60.0:.1f} hrs")
                    print(f"  Ext 50%: {rec.overtime_50_minutes/60.0:.1f} hrs")
                    print(f"  Ext 100%: {rec.overtime_100_minutes/60.0:.1f} hrs (Columna Feriado 100%)")
                    print(f"  Total Horas: {rec.total_worked_minutes/60.0:.1f} hrs")
                    print(f"  Atraso: {rec.late_minutes} min | Estado: {rec.status}")
                else:
                    print(f"No hay registro para {check_date}")
        else:
            print("No se encontró a Anastacio")

    finally:
        db.close()

if __name__ == "__main__":
    recalc_all_holidays()
