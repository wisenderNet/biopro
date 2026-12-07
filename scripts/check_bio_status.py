import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()
cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND (table_name LIKE '%bio%' OR table_name LIKE '%finger%' OR table_name LIKE '%face%' OR table_name LIKE '%template%' OR table_name LIKE '%pers%');")
print("Tables in BioAccess:", [r[0] for r in cur.fetchall()])

cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='pers_person';")
cols = [r[0] for r in cur.fetchall()]
print("pers_person relevant columns:", [c for c in cols if any(k in c.lower() for k in ['finger', 'face', 'bio', 'photo', 'template', 'card'])])

# Check biometric tables
for t in ['pers_biophoto', 'pers_fingertemplate', 'pers_facetemplate', 'bio_template', 'bio_data', 'pers_person']:
    try:
        cur.execute(f"SELECT count(*) FROM {t};")
        print(f"Count {t}:", cur.fetchone()[0])
    except Exception as e:
        conn.rollback()

conn.close()
