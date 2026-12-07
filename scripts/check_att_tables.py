import psycopg2

for dbn in ['biosecurity-boot', 'postgres']:
    try:
        conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname=dbn, user='root', password='')
        cur = conn.cursor()
        print(f"=== DB: {dbn} ===")
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_name LIKE '%att%' OR table_name LIKE '%log%' OR table_name LIKE '%trans%';")
        tabs = [r[0] for r in cur.fetchall()]
        print("Tables:", tabs)
        for t in tabs:
            try:
                cur.execute(f"SELECT count(*) FROM {t};")
                cnt = cur.fetchone()[0]
                if cnt > 0:
                    print(f"  {t}: {cnt} rows")
            except Exception as e:
                pass
        conn.close()
    except Exception as e:
        print(f"Error connecting to {dbn}: {e}")
