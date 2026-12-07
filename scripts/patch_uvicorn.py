path = '/usr/local/lib/python3.11/site-packages/uvicorn/protocols/http/httptools_impl.py'
with open(path, 'r') as f:
    c = f.read()
old = 'msg = "Invalid HTTP request received."\n            self.logger.warning(msg)'
new = 'peer = self.transport.get_extra_info("peername") if self.transport else "unknown"\n            msg = f"Invalid HTTP request from {peer}: {data[:80]!r}"\n            self.logger.warning(msg)'
if old in c:
    c = c.replace(old, new)
    with open(path, 'w') as f:
        f.write(c)
    print('Patched successfully!')
else:
    print('Pattern not found')
