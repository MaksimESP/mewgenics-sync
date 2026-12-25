import os
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "function.zip")

if os.path.exists(OUT):
    os.remove(OUT)

with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
    # package.json
    zf.write(os.path.join(ROOT, "package.json"), arcname="package.json")

    # dist/**/*.js
    dist_dir = os.path.join(ROOT, "dist")
    for dirpath, _, filenames in os.walk(dist_dir):
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, ROOT).replace("\\", "/")
            zf.write(full, arcname=rel)

    # public/index.html
    html = os.path.join(ROOT, "public", "index.html")
    if os.path.isfile(html):
        zf.write(html, arcname="public/index.html")

size = os.path.getsize(OUT)
print(f"Packed {OUT} ({size} bytes)")
with zipfile.ZipFile(OUT, "r") as zf:
    for name in zf.namelist():
        assert "\\" not in name, f"Backslash in zip entry: {name}"
        print(f"  - {name}")
