"""Match photos from the club's Google Drive folder, for the news agent (write_news.py).

People drop match photos into the Drive folder. When the agent writes a report it
takes the photos that are in the folder (not in its "archive" subfolder), puts them
in the article, and then moves them into "archive" so they are never used twice.

Access is through a Google service account:
    secret   GOOGLE_DRIVE_CREDENTIALS   the service account JSON key
    variable GDRIVE_FOLDER_ID           optional; defaults to the club folder below
The folder must be shared with the service account's e-mail address as Editor
(needed to move files into "archive").

Without credentials the news agent simply works without photos.

Each photo is resized to WebP (max 1600 px, location and other EXIF data removed)
into assets/news/<matchId>/. A small JPEG copy of each is returned for Gemini,
which picks the cover and writes captions.
"""
import base64
import io
import json
import os
import pathlib
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "assets" / "news"
DRIVE = "https://www.googleapis.com/drive/v3/files"
DEFAULT_FOLDER = "1ejtOQzeI4tbn52PKtfCXMt-1bxrJm_z4"
ARCHIVE_NAME = "archive"
FOLDER_MIME = "application/vnd.google-apps.folder"

MAX_PHOTOS = 3              # per article: 1 cover + 2 in the gallery
MAX_BYTES = 25_000_000      # skip anything bigger than this (videos, huge raw files)
WEB_SIZE = 1600             # longest side on the website
AI_SIZE = 640               # longest side of the copy sent to Gemini (keeps it cheap)

_token = None


def configured():
    return bool(os.environ.get("GOOGLE_DRIVE_CREDENTIALS", "").strip())


def folder_id():
    raw = os.environ.get("GDRIVE_FOLDER_ID", "").strip() or DEFAULT_FOLDER
    if "/folders/" in raw:                      # a full link works too
        raw = raw.split("/folders/")[1]
    return raw.split("?")[0].split("/")[0]


def _auth():
    """OAuth token for the service account (google-auth, installed by the workflow)."""
    global _token
    if _token is None:
        from google.oauth2 import service_account
        import google.auth.transport.requests
        info = json.loads(os.environ["GOOGLE_DRIVE_CREDENTIALS"])
        creds = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/drive"])
        creds.refresh(google.auth.transport.requests.Request())
        _token = creds.token
    return _token


def _call(url, method="GET", body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"authorization": f"Bearer {_auth()}", "user-agent": "vezdanishtfc-news-agent"}
    if data is not None:
        headers["content-type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _list(query, fields="files(id,name,mimeType,createdTime,size)"):
    params = {"q": query, "fields": fields, "orderBy": "createdTime", "pageSize": "100",
              "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
    return json.loads(_call(DRIVE + "?" + urllib.parse.urlencode(params))).get("files", [])


def archive_folder(create=True):
    """Id of the "archive" subfolder (created on first use)."""
    found = _list(f"'{folder_id()}' in parents and trashed = false and mimeType = '{FOLDER_MIME}' "
                  f"and name = '{ARCHIVE_NAME}'", fields="files(id,name)")
    if found:
        return found[0]["id"]
    if not create:
        return None
    meta = {"name": ARCHIVE_NAME, "mimeType": FOLDER_MIME, "parents": [folder_id()]}
    return json.loads(_call(DRIVE + "?supportsAllDrives=true&fields=id", "POST", meta))["id"]


def list_new_photos(used_ids=()):
    """Images directly in the folder (the archive subfolder is not included)."""
    files = _list(f"'{folder_id()}' in parents and trashed = false and mimeType contains 'image/'")
    return [f for f in files if f["id"] not in used_ids and int(f.get("size") or 0) <= MAX_BYTES][:MAX_PHOTOS]


def fetch_and_prepare(match_id, files):
    """Download, resize and store the photos. Returns [{id, src, width, height, ai}]."""
    from PIL import Image, ImageOps
    try:
        import pillow_heif                      # iPhone HEIC photos
        pillow_heif.register_heif_opener()
    except ImportError:
        pass

    target = OUT_DIR / str(match_id)
    target.mkdir(parents=True, exist_ok=True)
    photos = []
    for f in files:
        try:
            raw = _call(f"{DRIVE}/{f['id']}?alt=media&supportsAllDrives=true", timeout=120)
            img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
        except Exception as e:                  # unreadable file: skip it, keep the rest
            print(f"Skipping photo {f.get('name')}: {e}")
            continue
        n = len(photos) + 1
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


def archive(file_ids):
    """Move used photos into the archive subfolder so they are not used again."""
    if not file_ids:
        return
    dest = archive_folder()
    for fid in file_ids:
        try:
            params = urllib.parse.urlencode({"addParents": dest, "removeParents": folder_id(),
                                             "supportsAllDrives": "true", "fields": "id"})
            _call(f"{DRIVE}/{fid}?{params}", "PATCH", {})
        except urllib.error.HTTPError as e:     # not fatal: the id is also remembered in news.json
            print(f"Could not archive {fid}: HTTP {e.code} {e.read()[:200].decode(errors='replace')}")
    print(f"Moved {len(file_ids)} photo(s) to '{ARCHIVE_NAME}'")


def check():
    """For --photos-check: can we read the folder? No downloads, no changes."""
    raw = os.environ.get("GDRIVE_FOLDER_ID", "")
    print(f"GDRIVE_FOLDER_ID variable: {'set (' + str(len(raw)) + ' chars)' if raw.strip() else 'not set, using the default'}")
    print(f"Folder id used: {folder_id()!r}")
    print(f"Service account in the secret: {json.loads(os.environ['GOOGLE_DRIVE_CREDENTIALS']).get('client_email')}")
    try:
        meta = json.loads(_call(f"{DRIVE}/{folder_id()}?fields=id,name,mimeType&supportsAllDrives=true"))
        print(f"Folder found: name={meta.get('name')!r}, type={meta.get('mimeType')}")
    except urllib.error.HTTPError as e:
        print(f"Folder lookup: HTTP {e.code} (the service account cannot see this folder id)")
    files = _list(f"'{folder_id()}' in parents and trashed = false and mimeType contains 'image/'")
    arch = archive_folder(create=False)
    print(f"Drive folder OK ({folder_id()}): {len(files)} photo(s) waiting to be used")
    for f in files[:20]:
        print(f"  - {f['name']} ({f['mimeType']}, {int(f.get('size') or 0) // 1024} KB)")
    print(f"Archive subfolder: {'found' if arch else 'not there yet (created on first use)'}")
