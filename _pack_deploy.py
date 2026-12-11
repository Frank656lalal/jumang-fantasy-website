import hashlib, json, os, sys, zipfile
from datetime import datetime, timezone, timedelta

SITE = r"D:\Work Buddy\workbuddy work space\范特西网页\preview-fusion"
OUT = r"D:\Work Buddy\workbuddy work space\范特西网页\JFFL_W14_腾讯云部署包_20261211_下载直链.zip"

FILES = """app.js
build-info.json
dual-sync.js
fusion.js
index.html
match-card.js
pbp-chart.js
playoffs.js
seat-status.js
skin-classic.css
skin-friend.css
style.css
theme.css
weekly-report.js
win-trend.js
周报长图.png""".split("\n")

DIRS = ["assets", "data"]

def collect():
    rel = []
    for f in FILES:
        rel.append(f)
    for d in DIRS:
        base = os.path.join(SITE, d)
        for root, _, names in os.walk(base):
            for n in sorted(names):
                full = os.path.join(root, n)
                rel.append(os.path.relpath(full, SITE).replace("\\", "/"))
    return sorted(set(rel))

def main():
    rel = collect()
    missing = [r for r in rel if not os.path.isfile(os.path.join(SITE, r))]
    if missing:
        print("MISSING:", missing); sys.exit(1)
    # 拒绝任何 Cookie / 凭据泄露
    bad = []
    for r in rel:
        if r.lower().endswith((".json", ".js", ".html", ".css", ".txt", ".py", ".env")):
            with open(os.path.join(SITE, r), "rb") as fh:
                b = fh.read()
            for pat in (b"espn_s2", b"SWID=", b"cookie", b"Cookie"):
                if pat in b:
                    bad.append(f"{r}:{pat.decode()}")
    if bad:
        print("CREDENTIAL_RISK:", bad); sys.exit(2)
    if os.path.exists(OUT):
        os.remove(OUT)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for r in rel:
            z.write(os.path.join(SITE, r), r)
    h = hashlib.sha256(open(OUT, "rb").read()).hexdigest()
    size = os.path.getsize(OUT)
    with zipfile.ZipFile(OUT) as z:
        names = z.namelist()
        crc_ok = z.testzip() is None
    print(json.dumps({"entries": len(names), "bytes": size, "sha256": h,
                      "crc_ok": crc_ok, "out": os.path.basename(OUT)}, ensure_ascii=False))
    for key in ("index.html", "pbp-chart.js", "fusion.js", "data/pbp-snapshot.json",
                "data/pbp-manifest.json", "skin-friend.css", "skin-classic.css", "周报长图.png"):
        print("  ", "OK " if key in names else "MISS", key)

main()
