import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()
cur.execute("SELECT * FROM adms_devcmd ORDER BY cmd_id DESC LIMIT 10;")
cols = [d[0] for d in cur.description]
for r in cur.fetchall():
    d = dict(zip(cols, r))
    print(f"cmd_id: {d['cmd_id']}, sn: {d['sn']}, content: {repr(d['content'])}, return_value: {d['return_value']}, return_time: {d['return_time']}")

conn.close()
