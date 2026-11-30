"""Match photos from a shared Google Drive folder, for the news agent (write_news.py).

The club keeps a Drive folder ("Match photos") in a separate Google account. People
who take photos at the game are added to it as editors and upload from their phone.
The folder's general access is "Anyone with the link: Viewer", so this script can
list and download it with a plain API key (no login).

Configuration (GitHub):
    secret   GDRIVE_API_KEY     API key with the Google Drive API enabled
    variable GDRIVE_FOLDER_ID   the folder id (the last part of the folder link)

Without them the news agent simply works without photos.

Each new photo is resized to WebP (max 1600 px, location and other EXIF data
removed) and stored in assets/news/<matchId>/. A small JPEG copy of each is
returned for Gemini, which picks the cover and writes captions.
"""
import base64
import io
import json
import os
import pathlib
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "assets" / "news"
DRIVE = "https://www.googleapis.com/drive/v3/files"

MAX_PHOTOS = 6              # per article (also limits what is sent to Gemini)
MAX_BYTES = 25_000_000      # skip anything bigger than this (videos, huge raw files)
WEB_SIZE = 1600             # longest side on the website
AI_SIZE = 768               # longest side of the copy sent to Gemini (keeps it cheap)


def configured():
    return bool(os.environ.get("GDRIVE_API_KEY", "").strip() and folder_id())


def folder_id():
    raw = os.environ.get("GDRIVE_FOLDER_ID", "").strip()
    # accept a full link as well as the bare id
    if "/folders/" in raw:
        raw = raw.split("/folders/")[1]
    return raw.split("?")[0].split("/")[0]


def _get(url, timeout=60):
    req = urllib.request.Request(url, headers={"user-agent": "vezdanishtfc-news-agent"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def list_new_photos(match_start, used_ids):
    """Images in the folder uploaded from 6 hours before kick-off onwards, not used before."""
    key = os.environ["GDRIVE_API_KEY"].strip()
    since = (datetime.fromisoformat(match_start) - timedelta(hours=6)).isoformat()
    params = {
        "q": f"'{folder_id()}' in parents and trashed = false and mimeType contains 'image/'",
        "fields": "files(id,name,mimeType,createdTime,size)",
        "orderBy": "createdTime",
        "pageSize": "100",
        "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true",
        "key": key,
    }
    files = json.loads(_get(DRIVE + "?" + urllib.parse.urlencode(params))).get("files", [])
    fresh = [f for f in files
             if f["id"] not in used_ids
             and datetime.fromisoformat(f["createdTime"].replace("Z", "+00:00")) >= datetime.fromisoformat(since)
             and int(f.get("size") or 0) <= MAX_BYTES]
    return fresh[:MAX_PHOTOS]


def fetch_and_prepare(match_id, files):
    """Download, resize and store the photos. Returns [{id, src, ai_jpeg_b64}]."""
    from PIL import Image, ImageOps
    try:
        import pillow_heif                      # iPhone HEIC photos
        pillow_heif.register_heif_opener()
    except ImportError:
        pass

    key = os.environ["GDRIVE_API_KEY"].strip()
    target = OUT_DIR / str(match_id)
    target.mkdir(parents=True, exist_ok=True)
    photos = []
    for n, f in enumerate(files, start=1):
        try:
            raw = _get(f"{DRIVE}/{f['id']}?alt=media&supportsAllDrives=true&key={urllib.parse.quote(key)}", timeout=120)
            img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
        except Exception as e:                  # unreadable file: skip it, keep the rest
            print(f"Skipping photo {f.get('name')}: {e}")
            continue
        web = img.copy()
        web.thumbnail((WEB_SIZE, WEB_SIZE), Image.LANCZOS)
        path = target / f"{n}.webp"
        web.save(path, "WEBP", quality=80, method=6)          # no EXIF: GPS etc. are dropped
        ai = img.copy()
        ai.thumbnail((AI_SIZE, AI_SIZE), Image.LANCZOS)
        buf = io.BytesIO()
        ai.save(buf, "JPEG", quality=70)
        photos.append({
            "id": f["id"],
            "src": path.relative_to(ROOT).as_posix(),
            "width": web.width, "height": web.height,
            "ai": base64.b64encode(buf.getvalue()).decode(),
        })
        print(f"Photo {n}: {f.get('name')} -> {path.relative_to(ROOT)} ({web.width}x{web.height})")
    return photos
