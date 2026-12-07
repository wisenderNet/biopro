import zipfile

with zipfile.ZipFile("C:\\Program Files\\BioAccess\\service\\zkbiosecurity\\lib\\jar\\zkbiosecurity-adms-distributor-3.0.2-RELEASE.jar") as z:
    b = z.read("com/zkteco/zkbiosecurity/adms/cache/AdmsCacheManager.class")

# Search for putCommCmdCache
idx = b.find(b"putCommCmdCache")
print("Found putCommCmdCache at:", idx)
chunk = b[idx:idx+400]
print(chunk)
