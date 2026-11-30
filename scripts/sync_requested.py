"""ออกด้วยรหัส 0 เมื่อมีคำขอซิงก์จากหลังบ้าน (.sync/request) ที่ใหม่กว่าการซิงก์ล่าสุดใน videos.json"""
import datetime
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
TZ = datetime.timezone(datetime.timedelta(hours=7))
try:
    req = datetime.datetime.fromisoformat((ROOT / ".sync/request").read_text("utf-8").strip().replace("Z", "+00:00"))
    up = datetime.datetime.strptime(json.loads((ROOT / "videos.json").read_text("utf-8"))["updated"], "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
except Exception as e:  # noqa: BLE001
    print(f"no sync request: {e}")
    sys.exit(1)
print(f"sync request {req.isoformat()} · last sync {up.isoformat()}")
sys.exit(0 if req > up else 1)
