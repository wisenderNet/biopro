import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()
cur.execute("SELECT column_name, data_type FROM information_schema.columns WHERE table_name='acc_person';")
print("acc_person columns:", cur.fetchall())

cur.execute("SELECT * FROM acc_person LIMIT 3;")
cols = [d[0] for d in cur.description]
for r in cur.fetchall():
    print(dict(zip(cols, r)))

conn.close()
