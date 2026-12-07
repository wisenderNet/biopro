import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()
cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND (table_name LIKE 'acc_%' OR table_name LIKE 'adms_%');")
tables = [r[0] for r in cur.fetchall()]
print("acc/adms tables:", tables)

for t in ['acc_device', 'adms_device', 'acc_level_person', 'acc_person']:
    if t in tables:
        cur.execute(f"SELECT count(*) FROM {t};")
        print(f"{t} count: {cur.fetchone()[0]}")

conn.close()
