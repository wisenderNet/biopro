import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()
cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='att_day_card_detail';")
print("Columns in att_day_card_detail:", [r[0] for r in cur.fetchall()])
cur.execute("SELECT * FROM att_day_card_detail LIMIT 3;")
for r in cur.fetchall():
    print(r)
conn.close()
