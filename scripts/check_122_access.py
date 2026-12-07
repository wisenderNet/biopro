import psycopg2

conn = psycopg2.connect(host='host.docker.internal', port=5442, dbname='biosecurity-boot', user='root', password='')
cur = conn.cursor()

# Get person_id for pin 122
cur.execute("SELECT id, pin, name, last_name FROM pers_person WHERE pin='122';")
person_row = cur.fetchone()
print("pers_person 122:", person_row)
p_id = person_row[0]

# Check acc_person for person_id
cur.execute("SELECT * FROM acc_person WHERE pers_person_id = %s;", (p_id,))
print("acc_person:", cur.fetchall())

# Check acc_level_person for person_id
cur.execute("SELECT * FROM acc_level_person WHERE person_id = %s;", (p_id,))
print("acc_level_person:", cur.fetchall())

conn.close()
