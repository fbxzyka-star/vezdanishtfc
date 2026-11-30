#!/usr/bin/env python3
"""Write a short match report for each new FC Vezhdanisht result, using Google Gemini.

Runs from .github/workflows/write-news.yml (Saturday morning, after the Friday games).
Reads data/matches.json (result, opponent, standings) and data/scorers.json (season
goals from the club's Excel). Who scored in the match is worked out from the change
in the season totals since the previous report.

Writes data/news.json, which index.html shows in the "Latest News" section.

Needs the repository secret GEMINI_API_KEY. Optional repository variable GEMINI_MODEL
(default: gemini-4-hydrogen). Without a key it does nothing and exits cleanly.

    python scripts/write_news.py            # write reports for new results
    python scripts/write_news.py --dry-run  # print what would be sent, call nothing

Standard library only.
"""
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
MATCHES = ROOT / "data" / "matches.json"
SCORERS = ROOT / "data" / "scorers.json"
NEWS = ROOT / "data" / "news.json"

CLUB = "FC Vezhdanisht Rumst"
MAX_AGE_DAYS = 14          # only write about results from the last two weeks
KEEP_ARTICLES = 30
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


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

SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING", "description": "Headline, max 70 characters, includes the score"},
        "summary": {"type": "STRING", "description": "One sentence teaser, max 160 characters"},
        "paragraphs": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["title", "summary", "paragraphs"],
}


def ask_gemini(facts, key, model):
    body = {
        "contents": [{"role": "user", "parts": [{"text": PROMPT.format(
            club=CLUB, ours=facts["score"]["club"], theirs=facts["score"]["opponent"],
            facts=json.dumps(facts, ensure_ascii=False, indent=2))}]}],
        "generationConfig": {
            "temperature": 0.7,
            "responseMimeType": "application/json",
            "responseSchema": SCHEMA,
        },
    }
    req = urllib.request.Request(
        API.format(model=model), data=json.dumps(body).encode(),
        headers={"content-type": "application/json", "x-goog-api-key": key}, method="POST")
    # Busy or rate-limited model: wait and try again (about 7 minutes in total).
    for wait in (30, 60, 120, 240, None):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                out = json.loads(resp.read())
            break
        except urllib.error.HTTPError as e:
            detail = e.read()[:400].decode(errors="replace")
            if e.code in (429, 500, 502, 503, 504) and wait:
                print(f"Gemini busy ({e.code}); retrying in {wait}s")
                time.sleep(wait)
                continue
            raise RuntimeError(f"Gemini API error {e.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            if wait:
                print(f"Network problem ({e}); retrying in {wait}s")
                time.sleep(wait)
                continue
            raise
    text = out["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)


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


def main():
    dry = "--dry-run" in sys.argv
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    model = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-4-hydrogen"
    if not key and not dry:
        print("GEMINI_API_KEY is not set; skipping news.")
        return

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
        article = problem = None
        for attempt in range(2):
            article = ask_gemini(facts, key, model)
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
            "model": model,
        })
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
