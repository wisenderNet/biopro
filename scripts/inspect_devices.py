import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()
cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='att_device';")
print("att_device columns:", [r[0] for r in cur.fetchall()])
cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='acc_device';")
print("acc_device columns:", [r[0] for r in cur.fetchall()])

# Query all records from acc_device
cur.execute("SELECT * FROM acc_device LIMIT 10;")
cols = [desc[0] for desc in cur.description]
for row in cur.fetchall():
    print("\nacc_device row:")
    for c, v in zip(cols, row):
        if c in ('id', 'alias', 'dev_alias', 'ip_address', 'sn', 'status', 'device_name', 'model', 'product_model', 'mac'):
            print(f"  {c}: {v}")

# Query all distinct device SN or names in acc_transaction
cur.execute("SELECT DISTINCT dev_alias, dev_sn FROM acc_transaction;")
print("\nDevices in acc_transaction:", cur.fetchall())

# Query all distinct device SN or names in att_transaction
cur.execute("SELECT DISTINCT device_name, device_sn FROM att_transaction;")
print("Devices in att_transaction:", cur.fetchall())

conn.close()
