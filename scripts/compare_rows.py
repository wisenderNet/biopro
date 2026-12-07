import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()
cur.execute("SELECT * FROM adms_devcmd WHERE cmd_id = 1753;")
cols = [d[0] for d in cur.description]
print("Row 1753:")
print(dict(zip(cols, cur.fetchone())))

cur.execute("SELECT * FROM adms_devcmd WHERE cmd_id = 1754;")
print("\nRow 1754 (our insert):")
print(dict(zip(cols, cur.fetchone())))

conn.close()
