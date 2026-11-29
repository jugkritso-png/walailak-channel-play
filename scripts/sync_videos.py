"""ดึงรายการวิดีโอทั้งหมดของช่อง YouTube Walailak Channel แล้วเขียนเป็น videos.json

ใช้ yt-dlp อ่านรายการแบบ flat (ไม่ต้องใช้ API key) จากแท็บ videos และ streams
แล้วเสริมวันที่เผยแพร่จาก RSS ของช่อง (มีเฉพาะ 15 คลิปล่าสุด)
รายการเดิมใน videos.json จะถูกรวมไว้ เพื่อไม่ให้ข้อมูลหายถ้ารอบไหนดึงไม่สำเร็จ
"""
import json, subprocess, sys, urllib.request, xml.etree.ElementTree as ET, datetime, pathlib
from concurrent.futures import ThreadPoolExecutor

CHANNEL = "https://www.youtube.com/@WalailakChannel"
CHANNEL_ID = "UCM5BsQ-Ant4d1FjPnPm2FRw"
OUT = pathlib.Path(__file__).resolve().parent.parent / "videos.json"
LIVE_OUT = pathlib.Path(__file__).resolve().parent.parent / "live.json"
DATE_BATCH = 200  # จำนวนคลิปที่เติมวันที่เผยแพร่ต่อรอบ (ทยอยเติมจนครบ)
TZ = datetime.timezone(datetime.timedelta(hours=7))


def upload_date(vid):
    """วันที่เผยแพร่ของคลิปเดียว (YYYY-MM-DD) หรือ '' ถ้าดึงไม่ได้"""
    try:
        r = subprocess.run(["yt-dlp", "--skip-download", "--no-warnings", "--print", "%(upload_date)s",
                            f"https://www.youtube.com/watch?v={vid}"], capture_output=True, text=True, timeout=60)
        d = r.stdout.strip().splitlines()[-1] if r.returncode == 0 and r.stdout.strip() else ""
        return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 and d.isdigit() else ""
    except Exception:  # noqa: BLE001
        return ""


def live_main():
    """งานเบา: ตรวจว่ามีถ่ายทอดสด/นัดถ่ายทอดสดอยู่ไหม แล้วเขียน live.json"""
    try:
        r = subprocess.run(["yt-dlp", "--flat-playlist", "-J", "--no-warnings", "--playlist-end", "15",
                            f"{CHANNEL}/streams"], capture_output=True, text=True, timeout=180)
        entries = [e for e in (json.loads(r.stdout).get("entries") or []) if e] if r.returncode == 0 else None
    except Exception as e:  # noqa: BLE001
        print(f"live error: {e}", file=sys.stderr)
        entries = None
    if entries is None:
        print("could not read streams tab; keeping live.json", file=sys.stderr)
        return
    items = [{"id": e["id"], "title": e.get("title") or "", "status": e.get("live_status")}
             for e in entries if e.get("live_status") in ("is_live", "is_upcoming")]
    old = None
    if LIVE_OUT.exists():
        try:
            old = json.loads(LIVE_OUT.read_text("utf-8")).get("items")
        except Exception:  # noqa: BLE001
            old = None
    if old == items:
        print("live status unchanged")
        return
    LIVE_OUT.write_text(json.dumps({"checked": datetime.datetime.now(TZ).strftime("%Y-%m-%d %H:%M"),
                                    "items": items}, ensure_ascii=False, indent=1), "utf-8")
    print(f"live.json: {len(items)} item(s)")


def flat(tab):
    try:
        r = subprocess.run(["yt-dlp", "--flat-playlist", "-J", "--no-warnings", f"{CHANNEL}/{tab}"],
                           capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            print(f"[{tab}] yt-dlp failed: {r.stderr[-400:]}", file=sys.stderr)
            return []
        return [e for e in json.loads(r.stdout).get("entries") or [] if e and e.get("id")]
    except Exception as e:  # noqa: BLE001
        print(f"[{tab}] error: {e}", file=sys.stderr)
        return []


def playlists():
    """รายการ playlist ของช่อง และวิดีโอในแต่ละ playlist (ตามลำดับใน playlist)"""
    out = []
    for p in flat("playlists"):
        pid = p.get("id") or ""
        if not pid.startswith("PL") and not pid.startswith("OL"):
            continue
        try:
            r = subprocess.run(["yt-dlp", "--flat-playlist", "-J", "--no-warnings",
                                f"https://www.youtube.com/playlist?list={pid}"],
                               capture_output=True, text=True, timeout=300)
            ids = [e["id"] for e in (json.loads(r.stdout).get("entries") or []) if e and e.get("id")] if r.returncode == 0 else []
        except Exception as e:  # noqa: BLE001
            print(f"playlist {pid} error: {e}", file=sys.stderr)
            ids = []
        if ids:
            out.append({"id": pid, "title": p.get("title") or "", "videos": ids})
    return out


def rss():
    try:
        url = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}"
        xml = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read()
        ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
              "m": "http://search.yahoo.com/mrss/"}
        out = []
        for e in ET.fromstring(xml).findall("a:entry", ns):
            vid = e.findtext("yt:videoId", namespaces=ns)
            desc = e.find("m:group/m:description", ns)
            out.append({"id": vid, "title": e.findtext("a:title", namespaces=ns),
                        "published": (e.findtext("a:published", namespaces=ns) or "")[:10],
                        "desc": (desc.text or "") if desc is not None else ""})
        return out
    except Exception as e:  # noqa: BLE001
        print(f"rss error: {e}", file=sys.stderr)
        return []


def main():
    old = {}
    if OUT.exists():
        try:
            old = {v["id"]: v for v in json.loads(OUT.read_text("utf-8"))["videos"]}
        except Exception:  # noqa: BLE001
            old = {}
    vids, streams, feed = flat("videos"), flat("streams"), rss()
    live_ids = {e["id"] for e in streams}
    feed_by = {f["id"]: f for f in feed}
    listing = []
    seen = set()
    # รวมแท็บ videos + streams ตามลำดับ (ใหม่ก่อน) โดยสลับกันตามวันที่ที่รู้ ถ้าไม่รู้ใช้ลำดับเดิม
    for e in vids + streams:
        if e["id"] in seen:
            continue
        seen.add(e["id"])
        listing.append(e)
    result = []
    if listing:
        for i, e in enumerate(listing):
            prev = old.get(e["id"], {})
            f = feed_by.get(e["id"], {})
            result.append({
                "id": e["id"],
                "title": e.get("title") or prev.get("title") or f.get("title") or "",
                "desc": (f.get("desc") or e.get("description") or prev.get("desc") or "")[:400],
                "duration": int(e.get("duration") or prev.get("duration") or 0),
                "views": int(e.get("view_count") or prev.get("views") or 0),
                "published": f.get("published") or prev.get("published") or "",
                "live": e["id"] in live_ids or prev.get("live", False),
                "date_tried": prev.get("date_tried", False),
            })
    else:
        # ดึงรายการเต็มไม่ได้: ใช้ของเดิม + เพิ่มคลิปใหม่จาก RSS
        result = list(old.values())
        known = {v["id"] for v in result}
        for f in reversed(feed):
            if f["id"] not in known:
                result.insert(0, {"id": f["id"], "title": f["title"], "desc": f["desc"][:400], "duration": 0,
                                  "views": 0, "published": f["published"], "live": False})
        for v in result:
            if v["id"] in feed_by:
                v["published"] = v.get("published") or feed_by[v["id"]]["published"]
    # ทยอยเติมวันที่เผยแพร่ให้คลิปที่ยังไม่มี (รอบละ DATE_BATCH คลิป)
    todo = [v for v in result if not v.get("published") and not v.get("date_tried")][:DATE_BATCH]
    if todo:
        with ThreadPoolExecutor(6) as ex:
            dates = list(ex.map(lambda v: upload_date(v["id"]), todo))
        got = 0
        for v, d in zip(todo, dates):
            if d:
                v["published"] = d
                got += 1
            v["date_tried"] = True
        print(f"dates: filled {got}/{len(todo)}")
        if todo and got == 0:  # น่าจะโดน YouTube บล็อกชั่วคราว: ให้ลองใหม่รอบหน้า
            for v in todo:
                v["date_tried"] = False
    # เรียงใหม่ก่อน: คลิปที่รู้วันที่เรียงตามวันที่ ที่เหลือคงลำดับของช่อง
    order = {v["id"]: i for i, v in enumerate(result)}
    result.sort(key=lambda v: (v["published"] or "0000", -order[v["id"]]), reverse=True)
    if not result:
        print("no videos found; keeping existing file", file=sys.stderr)
        return
    pls = playlists()
    if not pls and OUT.exists():
        try:
            pls = json.loads(OUT.read_text("utf-8")).get("playlists") or []
        except Exception:  # noqa: BLE001
            pls = []
    known = {v["id"] for v in result}
    for p in pls:
        p["videos"] = [i for i in p["videos"] if i in known]
    pls = [p for p in pls if p["videos"]]
    data = {"channel": "Walailak Channel", "source": CHANNEL,
            "updated": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).strftime("%Y-%m-%d %H:%M"),
            "count": len(result), "playlists": pls, "videos": result}
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    print(f"wrote {len(result)} videos, {len(pls)} playlists (videos tab {len(vids)}, streams {len(streams)}, rss {len(feed)})")


if __name__ == "__main__":
    live_main() if "--live" in sys.argv else main()
