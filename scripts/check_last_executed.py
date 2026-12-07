import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()
cur.execute("SELECT cmd_id, sn, content, commit_time, return_time, return_value FROM adms_devcmd WHERE return_value IS NOT NULL ORDER BY cmd_id DESC LIMIT 10;")
for r in cur.fetchall():
    print(r)

print("\nDevice status in acc_device and att_device:")
cur.execute("SELECT sn, dev_alias, ip_address, status FROM acc_device;")
print("acc_device:", cur.fetchall())
cur.execute("SELECT dev_sn, dev_name, ip_address, status, dev_status, update_time FROM att_device;")
print("att_device:", cur.fetchall())

conn.close()
