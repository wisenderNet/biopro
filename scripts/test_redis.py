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

print("AUTH:", repr(send_recv(["AUTH", os.getenv("BIOACCESS_REDIS_PASSWORD", "")])))
for db_num in range(16):
    send_recv(["SELECT", db_num])
    keys = send_recv(["KEYS", "*"])
    if keys != '*0\r\n':
        print(f"DB {db_num}:", repr(keys[:200]))

s.close()
