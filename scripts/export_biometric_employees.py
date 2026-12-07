import psycopg2
import csv
import os
from app.config import settings

def export():
    conn = psycopg2.connect(
        host=settings.BIOACCESS_DB_HOST,
        port=settings.BIOACCESS_DB_PORT,
        dbname=settings.BIOACCESS_DB_NAME,
        user=settings.BIOACCESS_DB_USER,
        password=settings.BIOACCESS_DB_PASSWORD,
        connect_timeout=settings.BIOACCESS_DB_CONNECT_TIMEOUT
    )
    cur = conn.cursor()

    # Departamentos
    cur.execute("SELECT id, code, name FROM auth_department;")
    depts = {r[0]: r[2] for r in cur.fetchall()}

    # Biometría
    cur.execute("SELECT person_pin, bio_type, count(*) FROM pers_biotemplate GROUP BY person_pin, bio_type;")
    templates = {}
    for pin, b_type, cnt in cur.fetchall():
        pin_str = str(pin).strip()
        if pin_str not in templates:
            templates[pin_str] = {'rostro': 0, 'huella': 0}
        if b_type == 9:
            templates[pin_str]['rostro'] += cnt
        elif b_type == 1:
            templates[pin_str]['huella'] += cnt

    # Personas
    cur.execute("""
        SELECT pin, name, last_name, gender, id_card_physical_no, auth_dept_id, create_time, update_time
        FROM pers_person
        ORDER BY CAST(pin AS INTEGER) ASC;
    """)
    rows = cur.fetchall()

    out_path = "/app/data/empleados_zkteco_biometrico.csv"
    with open(out_path, mode="w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow([
            "PIN_Biometrico", 
            "Nombre_Completo", 
            "Nombres", 
            "Apellidos", 
            "Departamento", 
            "Genero", 
            "Rostros_Enrolados", 
            "Huellas_Enroladas", 
            "Tarjeta_Fisica", 
            "Fecha_Registro_Biometrico", 
            "Ultima_Modificacion"
        ])
        for r in rows:
            pin = str(r[0]).strip()
            first_name = (r[1] or "").strip()
            last_name = (r[2] or "").strip()
            full_name = f"{first_name} {last_name}".strip()
            gender = r[3] or ""
            card = r[4] or ""
            dept = depts.get(r[5], "Sin Asignar")
            bio = templates.get(pin, {'rostro': 0, 'huella': 0})
            created = r[6].strftime("%Y-%m-%d %H:%M:%S") if r[6] else ""
            updated = r[7].strftime("%Y-%m-%d %H:%M:%S") if r[7] else ""
            
            writer.writerow([
                pin,
                full_name,
                first_name,
                last_name,
                dept,
                gender,
                bio['rostro'],
                bio['huella'],
                card,
                created,
                updated
            ])
            
    print(f"Exportacion completada con exito. Total empleados: {len(rows)}")

if __name__ == "__main__":
    export()
