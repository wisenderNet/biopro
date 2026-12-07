import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()
cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND (table_name LIKE '%att%' OR table_name LIKE '%log%' OR table_name LIKE '%trans%');")
print([r[0] for r in cur.fetchall()])
conn.close()
