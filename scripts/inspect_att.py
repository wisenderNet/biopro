import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()
cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='att_transaction';")
print("att_transaction cols:", [r[0] for r in cur.fetchall()])
cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='acc_transaction';")
print("acc_transaction cols:", [r[0] for r in cur.fetchall()])
conn.close()
