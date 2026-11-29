"""ดึงรายการวิดีโอทั้งหมดของช่อง YouTube Walailak Channel แล้วเขียนเป็น videos.json

ใช้ yt-dlp อ่านรายการแบบ flat (ไม่ต้องใช้ API key) จากแท็บ videos และ streams
แล้วเสริมวันที่เผยแพร่จาก RSS ของช่อง (มีเฉพาะ 15 คลิปล่าสุด)
รายการเดิมใน videos.json จะถูกรวมไว้ เพื่อไม่ให้ข้อมูลหายถ้ารอบไหนดึงไม่สำเร็จ
"""
import json, subprocess, sys, urllib.request, xml.etree.ElementTree as ET, datetime, pathlib

CHANNEL = "https://www.youtube.com/@WalailakChannel"
CHANNEL_ID = "UCM5BsQ-Ant4d1FjPnPm2FRw"
OUT = pathlib.Path(__file__).resolve().parent.parent / "videos.json"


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
    main()
