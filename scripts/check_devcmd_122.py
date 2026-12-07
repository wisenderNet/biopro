import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()
cur.execute("SELECT cmd_id, sn, content, commit_time, return_time, return_value FROM adms_devcmd WHERE content LIKE '%122%' ORDER BY cmd_id DESC LIMIT 5;")
for r in cur.fetchall():
    print(r)

print("\nLast 5 overall commands in adms_devcmd:")
cur.execute("SELECT cmd_id, sn, content, commit_time, return_time, return_value FROM adms_devcmd ORDER BY cmd_id DESC LIMIT 5;")
for r in cur.fetchall():
    print(r)

conn.close()
