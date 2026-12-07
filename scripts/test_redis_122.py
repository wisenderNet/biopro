import os
import socket

s = socket.socket()
s.connect(('host.docker.internal', 6390))

def send_recv(parts):
    msg = f"*{len(parts)}\r\n"
    for p in parts:
        p_bytes = str(p).encode('utf-8')
        msg += f"${len(p_bytes)}\r\n{str(p)}\r\n"
    s.sendall(msg.encode('utf-8'))
    data = b""
    while True:
        chunk = s.recv(4096)
        data += chunk
        if len(chunk) < 4096:
            break
    return data.decode('utf-8', errors='ignore')

send_recv(["AUTH", os.getenv("BIOACCESS_REDIS_PASSWORD", "")])
send_recv(["SELECT", 3])
val_122 = send_recv(["GET", "pers:person:122"])
print("pers:person:122 in DB 3:")
print(val_122)

keys_122 = send_recv(["KEYS", "*122*"])
print("keys matching 122 in DB 3:")
print(keys_122)

keys_dev = send_recv(["KEYS", "*NYU*"])
print("keys matching NYU in DB 3:")
print(keys_dev)

keys_cmd = send_recv(["KEYS", "*cmd*"])
print("keys matching cmd in DB 3:")
print(keys_cmd)

s.close()
