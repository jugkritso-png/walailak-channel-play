"""สร้างหน้าแชร์ของแต่ละคลิป (v/<id>.html) ที่มี Open Graph tags

เมื่อแชร์ลิงก์ไปยัง LINE / Facebook / Messenger / X จะเห็นภาพปกและชื่อคลิป
แล้วเมื่อกดลิงก์ หน้าแชร์จะพาเข้าแอปและเปิดคลิปนั้นทันที
"""
import html, json, os, pathlib, re

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_SITE = "https://jugkritso-png.github.io/walailak-channel-play/"

TPL = """<!DOCTYPE html>
<html lang="th"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} | Walailak Channel Play</title>
<meta name="description" content="{desc}">
<link rel="canonical" href="{url}">
<meta property="og:type" content="video.other">
<meta property="og:site_name" content="Walailak Channel Play">
<meta property="og:locale" content="th_TH">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="https://i.ytimg.com/vi/{id}/hqdefault.jpg">
<meta property="og:image:secure_url" content="https://i.ytimg.com/vi/{id}/hqdefault.jpg">
<meta property="og:image:width" content="480">
<meta property="og:image:height" content="360">
<meta property="og:image:alt" content="{title}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{title}">
<meta name="twitter:description" content="{desc}">
<meta name="twitter:image" content="https://i.ytimg.com/vi/{id}/hqdefault.jpg">
<meta name="theme-color" content="#000000">
<meta http-equiv="refresh" content="0;url={app}">
<script>location.replace({app_js}+location.hash)</script>
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#000;color:#fff;font:16px system-ui,sans-serif;text-align:center}}a{{color:#f37321}}</style>
</head><body><p>กำลังเปิด <a href="{app}">{title}</a> บน Walailak Channel Play…</p></body></html>
"""


def site_url():
    """ที่อยู่เว็บที่ใช้ในลิงก์แชร์ ตามลำดับ: ตั้งในหลังบ้าน → โดเมนที่ผูกกับ GitHub Pages (ไฟล์ CNAME)
    → ที่อยู่ github.io ของ repo นี้ (ดูจาก GitHub Actions) → ค่าเริ่มต้น"""
    try:
        s = (json.loads((ROOT / "config.json").read_text("utf-8")).get("site") or "").strip()
    except Exception:  # noqa: BLE001
        s = ""
    if not s and (ROOT / "CNAME").exists():
        d = (ROOT / "CNAME").read_text("utf-8").strip().splitlines()[0].strip() if (ROOT / "CNAME").read_text("utf-8").strip() else ""
        s = f"https://{d}/" if d else ""
    if not s and os.environ.get("GITHUB_REPOSITORY"):
        owner, repo = os.environ["GITHUB_REPOSITORY"].split("/", 1)
        s = f"https://{owner.lower()}.github.io/" if repo.lower() == f"{owner.lower()}.github.io" else f"https://{owner.lower()}.github.io/{repo}/"
    s = s or os.environ.get("SITE_URL", "") or DEFAULT_SITE
    if not re.match(r"^https?://", s):
        s = "https://" + s
    return s if s.endswith("/") else s + "/"


def first_line(desc, title):
    for line in (desc or "").splitlines():
        t = line.strip()
        if t and not re.match(r"^(https?:|#|\d{1,2}:\d{2})", t):
            return t[:200]
    return "รับชมบน Walailak Channel Play · สื่อวิทยุโทรทัศน์ออนไลน์ มหาวิทยาลัยวลัยลักษณ์"


def write_share_pages(videos):
    site, out = site_url(), ROOT / "v"
    out.mkdir(exist_ok=True)
    keep = set()
    try:  # ชื่อคลิปที่แก้ไว้ในหลังบ้าน (config.json → clips) ใช้กับลิงก์แชร์ด้วย
        clips = json.loads((ROOT / "config.json").read_text("utf-8")).get("clips") or {}
    except Exception:  # noqa: BLE001
        clips = {}
    for v in videos:
        if (clips.get(v.get("id")) or {}).get("title"):
            v = {**v, "title": clips[v["id"]]["title"]}
        vid = v.get("id") or ""
        if not re.fullmatch(r"[\w-]{11}", vid):
            continue
        title = html.escape(v.get("title") or "Walailak Channel", quote=True)
        page = TPL.format(id=vid, title=title, desc=html.escape(first_line(v.get("desc"), v.get("title")), quote=True),
                          url=f"{site}v/{vid}", app=f"../?v={vid}", app_js=json.dumps(f"../?v={vid}"))
        f = out / f"{vid}.html"
        keep.add(f.name)
        if not f.exists() or f.read_text("utf-8") != page:
            f.write_text(page, "utf-8")
    for f in out.glob("*.html"):
        if f.name not in keep:
            f.unlink()
    return len(keep)


if __name__ == "__main__":
    data = json.loads((ROOT / "videos.json").read_text("utf-8"))
    print(f"share pages: {write_share_pages(data['videos'])}")
