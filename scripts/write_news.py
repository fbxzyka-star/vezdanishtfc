#!/usr/bin/env python3
"""Write a short match report for each new FC Vezhdanisht result, using Google Gemini.

Runs from .github/workflows/write-news.yml (Saturday morning, after the Friday games).
Reads data/matches.json (result, opponent, standings) and data/scorers.json (season
goals from the club's Excel). Who scored in the match is worked out from the change
in the season totals since the previous report.

Writes data/news.json, which index.html shows in the "Latest News" section.

Needs the repository secret GEMINI_API_KEY. Optional repository variable GEMINI_MODEL
(default: gemini-4-hydrogen; falls back to gemini-3.5-flash-lite when busy). Without a key it does nothing and exits cleanly.

    python scripts/write_news.py            # write reports for new results
    python scripts/write_news.py --dry-run  # print what would be sent, call nothing

Standard library only.
"""
import json
import os
import pathlib
import random
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import match_photos as photo_lib

ROOT = pathlib.Path(__file__).resolve().parent.parent
MATCHES = ROOT / "data" / "matches.json"
SCORERS = ROOT / "data" / "scorers.json"
NEWS = ROOT / "data" / "news.json"

CLUB = "FC Vezhdanisht Rumst"
MAX_AGE_DAYS = 14          # only write about results from the last two weeks
KEEP_ARTICLES = 30
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODEL = "gemini-4-hydrogen"
FALLBACK_MODEL = "gemini-3.5-flash-lite"   # used when the main model stays busy
MAX_TRIES = 5                             # per model
BASE_WAIT = 20                            # seconds before the 2nd try, growing x1.5 each time
RETRY_CODES = {429, 500, 502, 503, 504}
MAX_ARTICLES_PER_MONTH = 8                # cost guard: never more reports than this in a calendar month
MAX_OUTPUT_TOKENS = 1024                  # cost guard: caps the length (and price) of every reply


def load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def nice(name):
    """'KONINKLIJKE DOVEN SPORT A' -> 'Koninklijke Doven Sport A' (keeps FC, ZVK, FT ...)."""
    if name != name.upper():
        return name
    words = []
    for w in name.split():
        words.append(w if len(w) <= 3 and w.isalpha() and w not in {"SPORT"} else w.capitalize())
    return " ".join(words)


def scorer_map(scorers):
    return {s["name"]: int(s["goals"]) for s in scorers.get("scorers", [])}


def goals_diff(before, now):
    """Players whose season total went up since the last report."""
    out = []
    for name, goals in now.items():
        d = goals - before.get(name, 0)
        if d > 0:
            out.append({"name": name, "goals": d, "seasonTotal": goals})
    out.sort(key=lambda s: (-s["goals"], s["name"]))
    return out


def facts_for(match, data, scorers_now, match_scorers):
    our_id = data["club"]["teamId"]
    ours = match["homeGoals"] if match["isHome"] else match["awayGoals"]
    theirs = match["awayGoals"] if match["isHome"] else match["homeGoals"]
    opponent = match["away"] if match["isHome"] else match["home"]
    table = sorted(data.get("standings", []), key=lambda s: s["position"])
    us = next((s for s in table if s["teamId"] == our_id), None)
    played = [m for m in data["matches"] if m.get("state") == "finished" and m["start"] <= match["start"]]
    form = "".join(m.get("result") or "" for m in played[-5:])
    nxt = next((m for m in data["matches"] if m.get("state") == "planned" and m["start"] > match["start"]), None)
    top = sorted(scorers_now.items(), key=lambda kv: -kv[1])[:3]
    return {
        "club": CLUB,
        "competition": "Futsal, 2 Prov. Antwerpen (Voetbal Vlaanderen)",
        "date": match["start"][:10],
        "venue": "home" if match["isHome"] else "away",
        "opponent": nice(opponent["name"]),
        "score": {"club": ours, "opponent": theirs},
        "result": {"W": "win", "D": "draw", "L": "loss"}.get(match.get("result"), "unknown"),
        "scorersThisMatch": match_scorers,          # may be empty: then do not name scorers
        "seasonTopScorers": [{"name": n, "goals": g} for n, g in top],
        "leaguePosition": us and {
            "position": us["position"], "teams": len(table), "points": us["points"],
            "played": us["matchesPlayed"], "won": us["matchesWon"], "drawn": us["matchesDrawn"],
            "lost": us["matchesLost"], "goalsFor": us["goalsFor"], "goalsAgainst": us["goalsAgainst"],
        },
        "leader": table and {"name": nice(table[0]["name"]), "points": table[0]["points"]},
        "lastFiveResults": form,                    # oldest -> newest, W/D/L
        "nextMatch": nxt and {
            "date": nxt["start"][:10],
            "opponent": nice((nxt["away"] if nxt["isHome"] else nxt["home"])["name"]),
            "venue": "home" if nxt["isHome"] else "away",
        },
    }


PROMPT = """You are the press officer of {club}, an amateur futsal club in Belgium.
Write a short, lively match report in English for the club website, based ONLY on the facts below.

Rules:
- Use only these facts. Do not invent anything: no goal minutes, no descriptions of goals or saves,
  no quotes, no player names other than the ones listed, no weather, no attendance.
- If "scorersThisMatch" is empty, do not name any goal scorer for this match.
- Write the score as {ours}-{theirs} (our goals first) at least once.
- Opponent names in normal capitalisation, as given.
- Warm and positive about the club, respectful to the opponent. After a loss: honest but encouraging.
- 2 to 3 short paragraphs, about 120 to 180 words in total. Plain text, no markdown, no emojis, no hashtags.
- Mention the league position and the next match if they are given.

Facts (JSON):
{facts}
"""

PHOTO_PROMPT = """
{n} match photo(s) are attached, numbered 0 to {last} in the order given.
- coverIndex: the number of the best photo for the top of the article: sharp, well lit,
  clearly futsal/football, ideally action or celebration; avoid blurry shots and photos
  where faces are cut off.
- captions: exactly {n} short captions (max 80 characters each), one per photo in the same
  order. Describe only what is visible. No names, no score unless it is visible, no guesses.
- Do not mention the photos in the article text.
"""

SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING", "description": "Headline, max 70 characters, includes the score"},
        "summary": {"type": "STRING", "description": "One sentence teaser, max 160 characters"},
        "paragraphs": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["title", "summary", "paragraphs"],
}
PHOTO_SCHEMA_EXTRA = {
    "coverIndex": {"type": "INTEGER", "description": "Index of the best photo for the cover"},
    "captions": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "One caption per photo"},
}


def ask_gemini(facts, key, model, photos=None):
    photos = photos or []
    text = PROMPT.format(club=CLUB, ours=facts["score"]["club"], theirs=facts["score"]["opponent"],
                         facts=json.dumps(facts, ensure_ascii=False, indent=2))
    schema = SCHEMA
    parts = []
    if photos:
        text += PHOTO_PROMPT.format(n=len(photos), last=len(photos) - 1)
        schema = {**SCHEMA, "properties": {**SCHEMA["properties"], **PHOTO_SCHEMA_EXTRA},
                  "required": SCHEMA["required"] + ["coverIndex", "captions"]}
        parts = [{"inlineData": {"mimeType": "image/jpeg", "data": p["ai"]}} for p in photos]
    body = {
        "contents": [{"role": "user", "parts": [{"text": text}] + parts}],
        "generationConfig": {
            "temperature": 0.7,
            "responseMimeType": "application/json",
            "responseSchema": schema,
            "maxOutputTokens": MAX_OUTPUT_TOKENS,
        },
    }
    data = json.dumps(body).encode()

    def call(name):
        req = urllib.request.Request(
            API.format(model=name), data=data,
            headers={"content-type": "application/json", "x-goog-api-key": key}, method="POST")
        with urllib.request.urlopen(req, timeout=120) as resp:
            out = json.loads(resp.read())
        return json.loads(out["candidates"][0]["content"]["parts"][0]["text"])

    # Free tier: a busy model answers 503 (overloaded) or 429 (rate limit).
    # Try the main model up to MAX_TRIES times with exponential backoff
    # (20 s, 30 s, 45 s, 67 s ... plus a little jitter), then switch to the
    # fallback model, retried the same way, so the report still gets written.
    last = None
    for name in dict.fromkeys([model, FALLBACK_MODEL]):   # no duplicate if they are the same
        for attempt in range(1, MAX_TRIES + 1):
            try:
                article = call(name)
                article["_model"] = name
                return article
            except urllib.error.HTTPError as e:
                detail = e.read()[:300].decode(errors="replace")
                last = f"{name}: HTTP {e.code} {detail}"
                if e.code not in RETRY_CODES:
                    break                                  # e.g. 400/404: this model will not work, try the fallback
            except (urllib.error.URLError, TimeoutError, KeyError, IndexError, json.JSONDecodeError) as e:
                last = f"{name}: {e}"
            if attempt < MAX_TRIES:
                wait = BASE_WAIT * (1.5 ** (attempt - 1)) + random.uniform(0, 5)
                print(f"{name} attempt {attempt}/{MAX_TRIES} failed ({last[:80]}); retrying in {wait:.0f}s")
                time.sleep(wait)
        print(f"{name} failed after {MAX_TRIES} attempts; " + ("switching to fallback" if name != FALLBACK_MODEL else "giving up"))
    raise RuntimeError(f"Gemini did not answer: {last}")


def photo_fields(article, photos):
    """Cover first, then the rest, each with Gemini's caption."""
    if not photos:
        return {}
    caps = list(article.get("captions") or [])
    caps = (caps + [""] * len(photos))[:len(photos)]
    cover = article.get("coverIndex")
    cover = cover if isinstance(cover, int) and 0 <= cover < len(photos) else 0
    order = [cover] + [i for i in range(len(photos)) if i != cover]
    gallery = [{"src": photos[i]["src"], "caption": caps[i].strip()[:120],
                "width": photos[i]["width"], "height": photos[i]["height"]} for i in order]
    return {"image": gallery[0]["src"], "gallery": gallery}


def check(article, facts):
    """Reject replies that break the basic rules instead of publishing them."""
    a, b = facts["score"]["club"], facts["score"]["opponent"]
    text = " ".join([article.get("title", ""), article.get("summary", "")] + article.get("paragraphs", []))
    if not article.get("title") or not article.get("paragraphs"):
        return "empty title or body"
    if not re.search(rf"\b{a}\s*[-–]\s*{b}\b", text):
        return f"score {a}-{b} not found in the text"
    if len(text) > 2000:
        return "too long"
    return None


def ping(key, model):
    """Smallest possible request: checks that the key, model and billing work (a few tokens)."""
    body = {"contents": [{"role": "user", "parts": [{"text": "Reply with the single word OK."}]}],
            "generationConfig": {"maxOutputTokens": 16, "temperature": 0}}
    req = urllib.request.Request(API.format(model=model), data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json", "x-goog-api-key": key}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            out = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        print(f"PING {model}: HTTP {e.code} {e.read()[:300].decode(errors='replace')}")
        return False
    usage = out.get("usageMetadata", {})
    text = "".join(p.get("text", "") for p in out.get("candidates", [{}])[0].get("content", {}).get("parts", []))
    print(f"PING {model}: OK, reply={text.strip()!r}, tokens in={usage.get('promptTokenCount')} out={usage.get('candidatesTokenCount')} total={usage.get('totalTokenCount')}")
    return True


def main():
    dry = "--dry-run" in sys.argv
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    model = os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_MODEL
    if not key and not dry and "--photos-check" not in sys.argv:
        print("GEMINI_API_KEY is not set; skipping news.")
        return

    if "--photos-check" in sys.argv:
        # Lists the Drive folder only: no download, no Gemini, no cost.
        print("GDRIVE_API_KEY set:", bool(os.environ.get("GDRIVE_API_KEY", "").strip()))
        print("GDRIVE_FOLDER_ID set:", bool(photo_lib.folder_id()))
        if not photo_lib.configured():
            sys.exit("Drive is not configured yet (need secret GDRIVE_API_KEY and variable GDRIVE_FOLDER_ID).")
        try:
            files = photo_lib.list_new_photos("2000-01-01T00:00:00+00:00", set())
        except urllib.error.HTTPError as e:
            sys.exit(f"Drive error {e.code}: {e.read()[:300].decode(errors='replace')}")
        print(f"Drive folder OK: {len(files)} image(s) visible (showing up to {photo_lib.MAX_PHOTOS})")
        for f in files:
            print(f"  - {f['name']} ({f['mimeType']}, uploaded {f['createdTime']})")
        return

    if "--ping" in sys.argv:
        ok = ping(key, model) or ping(key, FALLBACK_MODEL)
        sys.exit(0 if ok else 1)

    data = load(MATCHES, None)
    if not data:
        sys.exit("data/matches.json not found")
    news = load(NEWS, {"articles": []})
    scorers_now = scorer_map(load(SCORERS, {}))
    baseline = news.get("scorersBaseline")

    done = {a["matchId"] for a in news["articles"]} | set(news.get("skipped", []))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)).isoformat()
    new = [m for m in data["matches"]
           if m.get("state") == "finished" and m["id"] not in done
           and m.get("homeGoals") is not None
           and datetime.fromisoformat(m["start"]).astimezone(timezone.utc).isoformat() >= cutoff]
    new.sort(key=lambda m: m["start"])

    if not new:
        print("No new results to write about.")
        if baseline is None and not dry:          # first run: remember today's totals
            news["scorersBaseline"] = scorers_now
            NEWS.write_text(json.dumps(news, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return

    month = datetime.now(timezone.utc).strftime("%Y-%m")
    this_month = sum(1 for a in news["articles"] if a.get("createdAt", "").startswith(month))
    if this_month >= MAX_ARTICLES_PER_MONTH and not dry:
        print(f"Monthly limit reached ({this_month} reports in {month}); skipping.")
        return

    # Only the latest result gets a report: the standings and the next match in the
    # data are "as of now", which is only true for the most recent game. Older
    # unreported games are skipped so they are not picked up later.
    skipped = new[:-1]
    new = new[-1:]
    # Goals since the last report can be credited to this match only when no other
    # game was played in between.
    diff = goals_diff(baseline, scorers_now) if (baseline is not None and not skipped) else []
    for match in new:
        match_scorers = diff
        facts = facts_for(match, data, scorers_now, match_scorers)
        if dry:
            print(json.dumps(facts, ensure_ascii=False, indent=2))
            continue
        photos = []
        if photo_lib.configured():
            try:
                files = photo_lib.list_new_photos(match["start"], set(news.get("usedPhotos", [])))
                print(f"{len(files)} new photo(s) in the Drive folder")
                photos = photo_lib.fetch_and_prepare(match["id"], files) if files else []
            except Exception as e:          # photos are a bonus: never block the report
                print(f"Photos skipped: {e}")
                photos = []
        article = problem = None
        for attempt in range(2):
            article = ask_gemini(facts, key, model, photos)
            problem = check(article, facts)
            if not problem:
                break
            print(f"Attempt {attempt + 1} rejected: {problem}")
        if problem:
            sys.exit(f"Could not get a valid report for match {match['id']}: {problem}")
        news["articles"].insert(0, {
            "matchId": match["id"],
            "date": match["start"],
            "title": article["title"].strip(),
            "summary": article["summary"].strip(),
            "paragraphs": [p.strip() for p in article["paragraphs"] if p.strip()],
            "score": facts["score"],
            "opponent": facts["opponent"],
            "venue": facts["venue"],
            "result": facts["result"],
            "opponentLogo": (match["away"] if match["isHome"] else match["home"]).get("logo"),
            "createdAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "model": article.get("_model", model),
            **photo_fields(article, photos),
        })
        news["usedPhotos"] = (news.get("usedPhotos", []) + [p["id"] for p in photos])[-500:]
        print(f"Wrote report: {article['title']}")

    if dry:
        return
    news["skipped"] = sorted(set(news.get("skipped", [])) | {m["id"] for m in skipped})[-50:]
    news["articles"] = sorted(news["articles"], key=lambda a: a["date"], reverse=True)[:KEEP_ARTICLES]
    news["scorersBaseline"] = scorers_now
    news["updatedAt"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    NEWS.write_text(json.dumps(news, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
