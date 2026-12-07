from datetime import date
from app.database import SessionLocal
from app.services.attendance_engine import AttendanceCalculationEngine
from app.models.attendance_record import AttendanceProcessed
from app.models.shift import Shift, EmployeeShift
from sqlalchemy import extract, or_

db = SessionLocal()
ranges = [
    (date(2026, 8, 1), date(2026, 8, 31)),
    (date(2026, 9, 1), date(2026, 9, 30)),
    (date(2026, 10, 1), date(2026, 10, 31)),
    (date(2026, 11, 1), date(2026, 11, 25))
]

for start_d, end_d in ranges:
    label = str(start_d)[:7]
    print(f"Recalculando {start_d} al {end_d}...")
    res = AttendanceCalculationEngine.calculate_range(db, start_d, end_d, force_recalculate=True)
    print(f"Completado {label}: {res['days_processed']} jornadas procesadas.")

planta_emps = [r[0] for r in db.query(EmployeeShift.employee_id).join(Shift).filter(
    EmployeeShift.is_active == True,
    or_(Shift.code == 'jornada_diurna_planta', Shift.name.ilike('%Jornada Diurna Planta%'))
).distinct().all()]

all_weekend = db.query(AttendanceProcessed).filter(
    AttendanceProcessed.employee_id.in_(planta_emps),
    extract('isodow', AttendanceProcessed.date).in_([6, 7]),
    AttendanceProcessed.first_check_in.isnot(None),
    AttendanceProcessed.last_check_out.isnot(None)
).all()

same_day_weekend = [r for r in all_weekend if r.first_check_in.date() == r.date and r.last_check_out.date() == r.date]
bad = [r for r in same_day_weekend if r.regular_minutes > 0 or r.overtime_100_minutes != r.total_worked_minutes]

print("=== RESULTADO FINAL GLOBAL ===")
print("Total jornadas fin de semana (sabado/domingo) planta con entrada y salida mismo dia:", len(same_day_weekend))
print("Registros con horas normales > 0 o que NO esten al 100% en columna Ext 100%:", len(bad))

db.close()
