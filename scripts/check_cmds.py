import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()
cur.execute("SELECT cmd_id, sn, content, return_value, return_time FROM adms_devcmd WHERE cmd_id >= 1754 LIMIT 5;")
for r in cur.fetchall():
    print(r)
conn.close()
