import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()
cur.execute("SELECT column_name, data_type FROM information_schema.columns WHERE table_name='pers_person';")
for col, dt in cur.fetchall():
    print(f"  {col}: {dt}")

cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND (table_name LIKE '%dept%' OR table_name LIKE '%depart%' OR table_name LIKE '%area%');")
print("\nRelated tables:", [r[0] for r in cur.fetchall()])
conn.close()
