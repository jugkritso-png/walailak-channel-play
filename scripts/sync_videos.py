"""ดึงรายการวิดีโอทั้งหมดของช่อง YouTube Walailak Channel แล้วเขียนเป็น videos.json

ใช้ yt-dlp อ่านรายการแบบ flat (ไม่ต้องใช้ API key) จากแท็บ videos และ streams
แล้วเสริมวันที่เผยแพร่จาก RSS ของช่อง (มีเฉพาะ 15 คลิปล่าสุด)
รายการเดิมใน videos.json จะถูกรวมไว้ เพื่อไม่ให้ข้อมูลหายถ้ารอบไหนดึงไม่สำเร็จ
"""
import hashlib, json, os, re, subprocess, sys, urllib.error, urllib.parse, urllib.request, xml.etree.ElementTree as ET, datetime, pathlib
from concurrent.futures import ThreadPoolExecutor

CHANNEL = "https://www.youtube.com/@WalailakChannel"
CHANNEL_ID = "UCM5BsQ-Ant4d1FjPnPm2FRw"
OUT = pathlib.Path(__file__).resolve().parent.parent / "videos.json"
LIVE_OUT = pathlib.Path(__file__).resolve().parent.parent / "live.json"
CFG = pathlib.Path(__file__).resolve().parent.parent / "config.json"
EXTRA_LIMIT = 400  # จำนวนคลิปล่าสุดสูงสุดต่อช่องที่เพิ่มจากหลังบ้าน
DATE_BATCH = 250  # จำนวนคลิปที่เติมรายละเอียดต่อรอบ (ทยอยเติมจนครบ)
API_KEY = os.environ.get("YOUTUBE_API_KEY", "").strip()
TZ = datetime.timezone(datetime.timedelta(hours=7))


def details(vid):
    """รายละเอียดของคลิปเดียวด้วย yt-dlp: คำอธิบาย วันที่ ยอดถูกใจ แท็ก บท (chapters)"""
    try:
        r = subprocess.run(["yt-dlp", "--skip-download", "--no-warnings",
                            "--extractor-args", "youtube:player_client=tv_embedded,web_embedded,mweb,default",
                            "-O", "%(.{description,upload_date,like_count,tags,chapters,view_count,duration})j",
                            f"https://www.youtube.com/watch?v={vid}"], capture_output=True, text=True, timeout=90)
        if r.returncode != 0 or not r.stdout.strip():
            return None
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return None


API_STATE = {"state": "unused" if API_KEY else "none", "error": ""}
API_GONE = set()  # คลิปที่ API บอกว่าเป็นส่วนตัว หรือไม่พบแล้ว (ถูกลบ/ปิด)


def api_details(ids):
    """รายละเอียดผ่าน YouTube Data API (ถ้าตั้ง YOUTUBE_API_KEY ไว้) ครั้งละ 50 คลิป"""
    out = {}
    for i in range(0, len(ids), 50):
        q = urllib.parse.urlencode({"part": "snippet,statistics,contentDetails,status", "id": ",".join(ids[i:i + 50]), "key": API_KEY})
        try:
            data = json.loads(urllib.request.urlopen(f"https://www.googleapis.com/youtube/v3/videos?{q}", timeout=30).read())
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            try:
                msg = json.loads(e.read()).get("error", {}).get("message", msg)  # HTTPError: เหตุผลจาก Google
            except Exception:  # noqa: BLE001
                pass
            print(f"api error: {msg}", file=sys.stderr)
            API_STATE.update(state="error", error=msg[:200])
            break
        API_STATE.update(state="ok", error="")
        got = {it["id"] for it in data.get("items", [])}
        API_GONE.update(x for x in ids[i:i + 50] if x not in got)
        for it in data.get("items", []):
            if (it.get("status") or {}).get("privacyStatus") == "private":
                API_GONE.add(it["id"])
                continue
            sn, st = it.get("snippet", {}), it.get("statistics", {})
            out[it["id"]] = {"description": sn.get("description", ""), "upload_date": (sn.get("publishedAt") or "")[:10].replace("-", ""),
                             "like_count": int(st.get("likeCount", 0) or 0), "view_count": int(st.get("viewCount", 0) or 0),
                             "tags": sn.get("tags") or [], "chapters": None,
                             "lang": (sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or "").split("-")[0].lower()}
    return out


def apply_details(v, d):
    if not d:
        return False
    desc = (d.get("description") or "").strip()
    if desc:
        v["desc"] = desc[:3000]
    ud = str(d.get("upload_date") or "")
    if len(ud) == 8 and ud.isdigit():
        v["published"] = f"{ud[:4]}-{ud[4:6]}-{ud[6:8]}"
    if d.get("like_count") is not None:
        v["likes"] = int(d.get("like_count") or 0)
    if d.get("view_count"):
        v["views"] = int(d["view_count"])
    if d.get("lang"):
        v["lang"] = d["lang"]  # ภาษาเสียงจาก YouTube (th, en, …) ใช้แสดงป้ายภาษาเฉพาะเมื่อรู้จริง
    tags = [t for t in (d.get("tags") or []) if t][:12]
    if tags:
        v["tags"] = tags
    ch = d.get("chapters") or []
    if ch:
        v["chapters"] = [{"t": c.get("title", ""), "s": int(c.get("start_time") or 0)} for c in ch][:40]
    v["detailed"] = True
    return True


YT_ID = re.compile(r"(?:v=|youtu\.be/|/live/|/embed/|^)([\w-]{11})(?:[?&#]|$)")


def manual_live_id():
    """คลิป YouTube ที่ผู้ดูแลวางไว้ในหลังบ้าน (config.json → live) ถ้าเปิดอยู่"""
    try:
        live = json.loads(CFG.read_text("utf-8")).get("live") or {}
    except Exception:  # noqa: BLE001
        return ""
    if not live.get("on"):
        return ""
    m = YT_ID.search(str(live.get("url") or "").strip())
    return m.group(1) if m else ""


def live_status_of(vid):
    """สถานะไลฟ์ของคลิปเดียว: ใช้ YouTube Data API ถ้ามี key ไม่งั้นลอง yt-dlp (อาจถูกบล็อกบน Actions) คืน None ถ้าไม่รู้"""
    if API_KEY:
        q = urllib.parse.urlencode({"part": "snippet,liveStreamingDetails", "id": vid, "key": API_KEY})
        try:
            items = json.loads(urllib.request.urlopen(f"https://www.googleapis.com/youtube/v3/videos?{q}", timeout=30).read()).get("items") or []
            if not items:
                return "gone"
            it = items[0]
            lsd, lbc = it.get("liveStreamingDetails") or {}, (it.get("snippet") or {}).get("liveBroadcastContent")
            if lsd.get("actualEndTime"):
                return "was_live"
            return {"live": "is_live", "upcoming": "is_upcoming"}.get(lbc, "was_live" if lsd else "not_live")
        except Exception as e:  # noqa: BLE001
            print(f"api live status error: {e}", file=sys.stderr)
    try:
        r = subprocess.run(["yt-dlp", "-J", "--no-warnings", "--skip-download", "--no-playlist", f"https://www.youtube.com/watch?v={vid}"],
                           capture_output=True, text=True, timeout=120)
        if r.returncode == 0:
            return json.loads(r.stdout).get("live_status")
        print(f"yt-dlp live status failed for {vid}: {r.stderr[-200:]}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"live status error: {e}", file=sys.stderr)
    return None


def live_main():
    """งานเบา: ตรวจว่ามีถ่ายทอดสด/นัดถ่ายทอดสดอยู่ไหม และไลฟ์ไหนจบแล้ว แล้วเขียน live.json"""
    try:
        r = subprocess.run(["yt-dlp", "--flat-playlist", "-J", "--no-warnings", "--playlist-end", "15",
                            f"{CHANNEL}/streams"], capture_output=True, text=True, timeout=180)
        entries = [e for e in (json.loads(r.stdout).get("entries") or []) if e] if r.returncode == 0 else None
    except Exception as e:  # noqa: BLE001
        print(f"live error: {e}", file=sys.stderr)
        entries = None
    old = {}
    if LIVE_OUT.exists():
        try:
            old = json.loads(LIVE_OUT.read_text("utf-8"))
        except Exception:  # noqa: BLE001
            old = {}
    if entries is None:
        print("could not read streams tab; keeping channel live items", file=sys.stderr)
        items = old.get("items") or []
        status = {}
    else:
        items = [{"id": e["id"], "title": e.get("title") or "", "status": e.get("live_status")}
                 for e in entries if e.get("live_status") in ("is_live", "is_upcoming")]
        status = {e["id"]: e.get("live_status") for e in entries if e.get("id")}
    # ไลฟ์ที่จบแล้ว: จากแท็บไลฟ์ของช่อง + ลิงก์ที่วางไว้ในหลังบ้าน (อาจเป็นไลฟ์ของช่องอื่น)
    ended = [i for i in (old.get("ended") or []) if isinstance(i, str)]
    ended += [i for i, st in status.items() if st in ("was_live", "post_live")]
    mid = manual_live_id()
    manual = None
    if mid:
        st = status.get(mid) or live_status_of(mid)
        manual = {"id": mid, "status": st}
        print(f"manual live {mid}: {st}")
        if st in ("was_live", "post_live", "not_live", "gone"):
            ended.append(mid)
        elif st in ("is_live", "is_upcoming") and mid in ended:
            ended = [i for i in ended if i != mid]
    seen = set()
    ended = [i for i in ended if not (i in seen or seen.add(i))][-30:]
    new = {"items": items, "ended": ended, "manual": manual}
    if all(old.get(k) == v for k, v in new.items()):
        print("live status unchanged")
        return
    LIVE_OUT.write_text(json.dumps({"checked": datetime.datetime.now(TZ).strftime("%Y-%m-%d %H:%M"), **new},
                                   ensure_ascii=False, indent=1), "utf-8")
    print(f"live.json: {len(items)} live item(s), {len(ended)} ended")


UNAVAILABLE = {"private", "needs_auth", "subscriber_only", "premium_only"}
HIDDEN_TITLE = re.compile(r"^\[(private|deleted|unavailable) video\]$", re.I)


def usable(e):
    """ไม่เอาคลิปส่วนตัว/ถูกลบ/ต้องเป็นสมาชิก (yt-dlp บอกผ่าน availability หรือชื่อแบบ [Private video])"""
    return e.get("availability") not in UNAVAILABLE and not HIDDEN_TITLE.match((e.get("title") or "").strip())


def oembed_code(vid):
    """ถามระบบฝังวิดีโอของ YouTube: 200 = ดูได้, 401/403 = ส่วนตัวหรือปิดการฝัง, 404 = ถูกลบ, None = ตรวจไม่ได้"""
    u = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(f"https://www.youtube.com/watch?v={vid}", safe="")
    try:
        urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=15).read()
        return 200
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:  # noqa: BLE001
        return None


def check_playable(result, old_raw, limit=2500):
    """ตรวจคลิปที่ยังไม่เคยตรวจหรือตรวจนานกว่า 7 วัน (ครั้งละไม่เกิน limit) คืน (ชุดที่ต้องซ่อน, บันทึกการตรวจ)"""
    today = datetime.date.today()
    checked = dict(old_raw.get("checked") or {})       # id -> วันที่ตรวจแล้วดูได้
    blocked = dict(old_raw.get("blocked") or {})       # id -> [รหัส, วันที่ตรวจ, ชื่อคลิป]
    for vid, b in blocked.items():                     # ข้อมูลเก่ายังไม่มีชื่อ: เติมจากรายการรอบนี้
        if len(b) < 3:
            blocked[vid] = [*b[:2], next((v.get("title", "") for v in result if v["id"] == vid), "")[:200]]
    def due(vid):
        d = checked.get(vid) or (blocked.get(vid) or [0, ""])[1]
        try:  # คลิปที่ซ่อนอยู่ตรวจซ้ำทุกวัน (แก้ที่ YouTube แล้วกลับมาเร็ว) คลิปปกติตรวจซ้ำทุก 7 วัน
            return (today - datetime.date.fromisoformat(d)).days >= (1 if vid in blocked else 7)
        except Exception:  # noqa: BLE001
            return True
    todo = [v["id"] for v in result if due(v["id"])][:limit]
    with ThreadPoolExecutor(12) as ex:
        codes = dict(zip(todo, ex.map(oembed_code, todo)))
    bad_now = 0
    titles = {v["id"]: v.get("title", "") for v in result}
    for vid, c in codes.items():
        if c == 200:
            checked[vid] = today.isoformat()
            blocked.pop(vid, None)
        elif c in (401, 403, 404):
            blocked[vid] = [c, today.isoformat(), titles.get(vid, "")[:200]]
            checked.pop(vid, None)
            bad_now += 1
    known = {v["id"] for v in result}
    checked = {k: d for k, d in checked.items() if k in known}
    blocked = {k: b for k, b in blocked.items() if k in known}
    print(f"playable check: {len(todo)} checked, {bad_now} not playable · hidden total {len(blocked)}")
    return set(blocked), {"checked": checked, "blocked": blocked}


def write_app_json(data):
    """ไฟล์ย่อสำหรับแอป (app.json): ตัดข้อมูลที่แอปไม่ใช้และช่องว่าง ให้โหลดเร็วบนเน็ตมือถือ"""
    def slim(v):
        o = {k: v[k] for k in ("id", "title", "duration", "views", "published", "desc", "likes", "ch", "tags", "chapters", "lang") if v.get(k)}
        if v.get("live"):
            o["live"] = 1
        if v.get("short"):
            o["short"] = 1
        return o
    app = {"updated": data["updated"], "source": data.get("source"), "channel": data.get("channel_card"), "channels": data.get("channel_cards") or {},
           "playlists": data["playlists"], "videos": [slim(v) for v in data["videos"]]}
    (OUT.parent / "app.json").write_text(json.dumps(app, ensure_ascii=False, separators=(",", ":")), "utf-8")


def channel_card(head, url=""):
    """ข้อมูลช่องจากหัวรายการของ yt-dlp: ชื่อ, รูปไอคอนช่อง (avatar), ผู้ติดตาม, ลิงก์"""
    if not head:
        return None
    thumbs = head.get("thumbnails") or []
    av = [t for t in thumbs if "avatar" in str(t.get("id", ""))] or [t for t in thumbs if "yt3." in str(t.get("url", "")) and (t.get("width") or 0) == (t.get("height") or 0)]
    av.sort(key=lambda t: (str(t.get("id")) == "avatar_uncropped", t.get("width") or 0), reverse=True)
    avatar = av[0]["url"] if av else ""
    if avatar.startswith("//"):
        avatar = "https:" + avatar
    avatar = re.sub(r"=s0(?=$|-)", "=s176", avatar)  # ขนาดพอดีไอคอน ไม่ต้องโหลดภาพเต็ม
    return {"name": head.get("channel") or head.get("uploader") or "", "avatar": avatar,
            "subs": int(head.get("channel_follower_count") or 0),
            "url": head.get("channel_url") or head.get("uploader_url") or url}


def flat_full(url, limit=None):
    """อ่านรายการแบบ flat จาก URL ใดๆ คืน (ข้อมูลหัวรายการ, entries) หรือ (None, []) ถ้าไม่สำเร็จ"""
    cmd = ["yt-dlp", "--flat-playlist", "-J", "--no-warnings"] + (["--playlist-end", str(limit)] if limit else []) + [url]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            print(f"[{url}] yt-dlp failed: {r.stderr[-400:]}", file=sys.stderr)
            return None, []
        j = json.loads(r.stdout)
        return j, [e for e in j.get("entries") or [] if e and e.get("id") and usable(e)]
    except Exception as e:  # noqa: BLE001
        print(f"[{url}] error: {e}", file=sys.stderr)
        return None, []


CHANNEL_HEADS = {}
EXTRA_CARDS = {}  # ชื่อช่องเพิ่มเติม -> ข้อมูลช่อง


def flat(tab):
    head, ents = flat_full(f"{CHANNEL}/{tab}")
    if head:
        CHANNEL_HEADS[tab] = head
    return ents


def load_sources():
    """แหล่งวิดีโอเพิ่มเติมที่ตั้งจากหลังบ้าน (config.json → sources)"""
    try:
        src = json.loads(CFG.read_text("utf-8")).get("sources") or {}
    except Exception:  # noqa: BLE001
        src = {}
    chs = [c for c in (src.get("channels") or []) if c.get("url")]
    pls = [p for p in (src.get("playlists") or []) if p.get("url")]
    return chs, pls


def channel_url(u):
    u = u.strip()
    if u.startswith("@"):
        return "https://www.youtube.com/" + u
    if re.fullmatch(r"UC[\w-]{22}", u):
        return "https://www.youtube.com/channel/" + u
    m = re.search(r"youtube\.com/(@[^/?#]+|channel/UC[\w-]{22}|c/[^/?#]+|user/[^/?#]+)", u)
    return "https://www.youtube.com/" + m.group(1) if m else None


def playlist_id(u):
    u = u.strip()
    m = re.search(r"[?&]list=([\w-]+)", u)
    if m:
        return m.group(1)
    return u if re.fullmatch(r"(PL|OL|UU|FL|RD)[\w-]{10,}", u) else None


def sources_hash():
    chs, pls = load_sources()
    try:
        from share_pages import site_url
        site = site_url()
    except Exception:  # noqa: BLE001
        site = ""
    key = json.dumps([[c["url"] for c in chs], [p["url"] for p in pls], [c.get("name") for c in chs], [p.get("name") for p in pls], site])
    return hashlib.sha1(key.encode() + pathlib.Path(__file__).read_bytes()).hexdigest()[:12]


def playlists():
    """รายการ playlist ของช่อง และวิดีโอในแต่ละ playlist (ตามลำดับใน playlist)"""
    out = []
    for p in flat("playlists"):
        pid = p.get("id") or ""
        if not pid.startswith("PL") and not pid.startswith("OL"):
            continue
        ids = [e["id"] for e in flat_full(f"https://www.youtube.com/playlist?list={pid}")[1]]
        if ids:
            out.append({"id": pid, "title": p.get("title") or "", "videos": ids})
    return out


def rss(channel_id=CHANNEL_ID):
    try:
        url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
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
    old, old_raw = {}, {}
    if OUT.exists():
        try:
            old_raw = json.loads(OUT.read_text("utf-8"))
            old = {v["id"]: v for v in old_raw["videos"]}
        except Exception:  # noqa: BLE001
            old, old_raw = {}, {}
    vids, streams, shorts, feed = flat("videos"), flat("streams"), flat("shorts"), rss()
    live_ids = {e["id"] for e in streams}
    short_ids = {e["id"] for e in shorts}  # แท็บ Shorts ของช่อง (คลิปแนวตั้ง)
    print(f"tabs: videos {len(vids)} · streams {len(streams)} · shorts {len(shorts)}")
    feed_by = {f["id"]: f for f in feed}
    listing = []
    seen = set()
    # รวมแท็บ videos + streams ตามลำดับ (ใหม่ก่อน) โดยสลับกันตามวันที่ที่รู้ ถ้าไม่รู้ใช้ลำดับเดิม
    for e in vids + streams + shorts:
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
                "desc": (prev.get("desc") if prev.get("detailed") else (f.get("desc") or e.get("description") or prev.get("desc") or ""))[:3000],
                "duration": int(e.get("duration") or prev.get("duration") or 0),
                "views": int(e.get("view_count") or prev.get("views") or 0),
                "published": f.get("published") or prev.get("published") or "",
                "live": e["id"] in live_ids or prev.get("live", False),
                **({"short": True} if e["id"] in short_ids or prev.get("short") else {}),
                "date_tried": prev.get("date_tried", False),
                **{k: prev[k] for k in ("likes", "tags", "chapters", "detailed", "lang") if k in prev},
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
    # ---- แหล่งวิดีโอเพิ่มเติมจากหลังบ้าน: ช่องอื่น และ playlist ใดๆ ----
    extra_pls, status = [], {}
    ids_now = {v["id"] for v in result}
    def add_video(e, ch_name, feed_by_x=None):
        if not e or not e.get("id") or e["id"] in ids_now:
            return
        prev, f = old.get(e["id"], {}), (feed_by_x or {}).get(e["id"], {})
        result.append({"id": e["id"], "title": e.get("title") or prev.get("title") or f.get("title") or "",
                       "desc": (prev.get("desc") if prev.get("detailed") else (f.get("desc") or prev.get("desc") or ""))[:3000],
                       "duration": int(e.get("duration") or prev.get("duration") or 0),
                       "views": int(e.get("view_count") or prev.get("views") or 0),
                       "published": f.get("published") or prev.get("published") or "",
                       "live": prev.get("live", False), "ch": ch_name, "date_tried": prev.get("date_tried", False),
                       **{k: prev[k] for k in ("likes", "tags", "chapters", "detailed", "lang") if k in prev}})
        ids_now.add(e["id"])
    xchs, xpls = load_sources()
    for c in xchs:
        url = channel_url(c["url"])
        if not url:
            status[c["url"]] = {"ok": False, "error": "ลิงก์ช่องไม่ถูกต้อง"}
            continue
        head, ents = flat_full(url + "/videos", EXTRA_LIMIT)
        if not ents:
            status[c["url"]] = {"ok": False, "error": "อ่านรายการคลิปของช่องนี้ไม่ได้"}
            continue
        name = (c.get("name") or "").strip() or (head or {}).get("channel") or (head or {}).get("uploader") or re.sub(r"\s*-\s*Videos$", "", (head or {}).get("title") or "ช่องเพิ่มเติม")
        cid = (head or {}).get("channel_id") or ""
        card = channel_card(head, url)
        if card:
            EXTRA_CARDS[name] = {**card, "name": name}
        fx = {f["id"]: f for f in rss(cid)} if cid.startswith("UC") else {}
        for e in ents:
            add_video(e, name, fx)
        extra_pls.append({"id": "CH:" + (cid or url), "title": name, "videos": [e["id"] for e in ents], "src": "channel"})
        status[c["url"]] = {"ok": True, "name": name, "count": len(ents)}
    for p in xpls:
        pid = playlist_id(p["url"])
        if not pid:
            status[p["url"]] = {"ok": False, "error": "ลิงก์ playlist ไม่ถูกต้อง"}
            continue
        head, ents = flat_full(f"https://www.youtube.com/playlist?list={pid}")
        if not ents:
            status[p["url"]] = {"ok": False, "error": "อ่าน playlist นี้ไม่ได้ (อาจเป็นแบบส่วนตัว)"}
            continue
        name = (p.get("name") or "").strip() or (head or {}).get("title") or "Playlist เพิ่มเติม"
        for e in ents:
            add_video(e, e.get("channel") or e.get("uploader") or (head or {}).get("channel") or "", None)
        extra_pls.append({"id": pid, "title": name, "videos": [e["id"] for e in ents], "src": "playlist"})
        status[p["url"]] = {"ok": True, "name": name, "count": len(ents)}
    # เติมรายละเอียด (คำอธิบาย วันที่ ยอดถูกใจ แท็ก บท) ให้คลิปที่ยังไม่มี
    todo = [v for v in result if not v.get("detailed")]
    if API_KEY and todo:
        got = api_details([v["id"] for v in todo])
        n = sum(apply_details(v, got.get(v["id"])) for v in todo)
        print(f"details via API: {n}/{len(todo)}")
        todo = [v for v in todo if not v.get("detailed")]
    todo = [v for v in todo if not v.get("date_tried")][:DATE_BATCH]
    if todo:
        with ThreadPoolExecutor(6) as ex:
            res = list(ex.map(lambda v: details(v["id"]), todo))
        got = 0
        for v, d in zip(todo, res):
            got += apply_details(v, d)
            v["date_tried"] = True
        print(f"details via yt-dlp: {got}/{len(todo)}")
        if got == 0:  # น่าจะโดน YouTube บล็อกชั่วคราว: ให้ลองใหม่รอบหน้า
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
    main_ids = {p["id"] for p in pls}
    pls += [p for p in extra_pls if p["id"] not in main_ids]
    known = {v["id"] for v in result}
    for p in pls:
        p["videos"] = [i for i in p["videos"] if i in known]
    pls = [p for p in pls if p["videos"]]
    # คลิปที่เปิดดูไม่ได้ (ส่วนตัว / ถูกลบ / ปิดการฝัง) → ซ่อนจากแอป
    blocked_ids, chk = check_playable(result, old_raw)
    API_GONE.update(blocked_ids)
    if API_GONE:  # ตัดคลิปส่วนตัว/ถูกลบที่ API ตรวจพบ ออกจากทุกรายการ
        print(f"hidden (private or removed): {len(API_GONE)}")
        result = [v for v in result if v["id"] not in API_GONE]
        for p in pls:
            p["videos"] = [x for x in p.get("videos", []) if x not in API_GONE]
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).strftime("%Y-%m-%d %H:%M")
    added = [v["id"] for v in result if old and v["id"] not in old]
    recent = [{"id": i, "at": now} for i in added] + [x for x in (old_raw.get("recent_added") or []) if x.get("id") in known and x.get("id") not in added]
    print(f"new videos this run: {len(added)} · api: {API_STATE['state']}")
    data = {"channel": "Walailak Channel", "source": CHANNEL,
            "updated": now, "added_last": len(added), "recent_added": recent[:30], "api": API_STATE,
            "count": len(result), "playlists": pls, "videos": result,
            "sources_hash": sources_hash(), "sources_status": status, **chk,
            "channel_card": channel_card(CHANNEL_HEADS.get("videos") or CHANNEL_HEADS.get("shorts"), CHANNEL) or old_raw.get("channel_card"),
            "channel_cards": {**(old_raw.get("channel_cards") or {}), **EXTRA_CARDS}}
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    write_app_json(data)
    try:
        from share_pages import write_share_pages
        print(f"share pages: {write_share_pages(result)}")
    except Exception as e:  # noqa: BLE001
        print(f"share pages error: {e}", file=sys.stderr)
    print(f"wrote {len(result)} videos, {len(pls)} playlists (videos tab {len(vids)}, streams {len(streams)}, rss {len(feed)})")


if __name__ == "__main__":
    if "--live" in sys.argv:
        live_main()
    elif "--if-sources-changed" in sys.argv:
        try:
            cur = json.loads(OUT.read_text("utf-8")).get("sources_hash")
        except Exception:  # noqa: BLE001
            cur = None
        if cur == sources_hash():
            print("sources unchanged; skip")
        else:
            main()
    else:
        main()
