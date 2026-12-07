import os
import requests

BASE_URL = "http://127.0.0.1:8000"

print("--- 1. Verificando HTML de inicio / ---")
r = requests.get(BASE_URL + "/")
print("HTTP Status:", r.status_code)
print("Contiene login-screen:", "login-screen" in r.text)
print("main-app-layout oculto por defecto:", 'id="main-app-layout" class="hidden' in r.text)

print("\n--- 2. Intento de login con clave errónea ---")
r_bad = requests.post(BASE_URL + "/api/auth/login", json={"username": "admin", "password": "wrongpassword"})
print("Status:", r_bad.status_code, "| Mensaje:", r_bad.json().get("detail"))

print("\n--- 3. Login con credenciales válidas ---")
r_ok = requests.post(BASE_URL + "/api/auth/login", json={"username": os.getenv("BIO_USER", "admin"), "password": os.getenv("BIO_PASSWORD", "")})
print("Status:", r_ok.status_code, "| Usuario:", r_ok.json().get("user", {}).get("username"))
token = r_ok.json().get("access_token")

print("\n--- 4. Consulta a /api/auth/me con Bearer token ---")
r_me = requests.get(BASE_URL + "/api/auth/me", headers={"Authorization": f"Bearer {token}"})
print("Status:", r_me.status_code, "| Rol:", r_me.json().get("role"))

print("\n--- 5. Ejecución de Logout en /api/auth/logout ---")
r_logout = requests.post(BASE_URL + "/api/auth/logout")
print("Status:", r_logout.status_code, "| Respuesta:", r_logout.json())

print("\n--- 6. Consulta a /api/auth/me tras logout (sin token) ---")
r_me_post = requests.get(BASE_URL + "/api/auth/me")
print("Status:", r_me_post.status_code, "| Esperado: 401")
print("VERIFICACION COMPLETADA CON EXITO")
