"""Write the top scorers into index.html as plain HTML, so search engines
see the real list (the page script still refreshes it in the browser).

Reads data/scorers.json and data/roster.json (shirt numbers) and replaces
everything between <!-- scorers:start --> and <!-- scorers:end -->.
"""
import html
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
INDEX = ROOT / "index.html"
data = json.loads((ROOT / "data/scorers.json").read_text(encoding="utf-8"))
try:
    roster = json.loads((ROOT / "data/roster.json").read_text(encoding="utf-8"))
except (OSError, ValueError):
    roster = []

esc = html.escape
norm = lambda s: " ".join(str(s).lower().split())
number_of = {norm(p["name"]): p["number"] for p in roster}

items, rank, prev = [], 0, None
for i, s in enumerate(data.get("scorers", [])):
    if s["goals"] != prev:          # equal goals share a rank
        rank, prev = i + 1, s["goals"]
    podium = rank <= 3
    num = number_of.get(norm(s["name"]), "–")
    parts = s["name"].split()
    last = parts.pop()
    first = " ".join(parts) or "FC Vezhdanisht"
    items.append(f"""                <li class="flex items-center gap-3 sm:gap-4 rounded-2xl px-4 sm:px-5 py-4 transition {'bg-brand-red/15 border border-brand-red' if rank == 1 else 'bg-brand-card border border-white/10 hover:border-brand-red/50'}">
                    <span class="font-semibold text-sm sm:text-base w-8 shrink-0 {'text-brand-accent' if rank == 1 else 'text-gray-400'}">#{rank}</span>
                    <span class="relative shrink-0">
                        <span class="w-12 h-12 sm:w-14 sm:h-14 rounded-full {'bg-brand-red' if podium else 'bg-brand-lightcard'} text-white font-teko text-2xl sm:text-3xl font-black flex items-center justify-center">{esc(str(num))}</span>
                        <img src="assets/logo.png" alt="" class="absolute -bottom-0.5 -right-0.5 w-5 h-5 rounded-full ring-2 ring-brand-card">
                    </span>
                    <div class="flex-1 min-w-0">
                        <div class="text-white font-bold text-lg sm:text-xl leading-tight break-words">{esc(last)}</div>
                        <div class="text-gray-400 text-xs sm:text-sm leading-tight truncate">{esc(first)}</div>
                    </div>
                    <div class="pl-3 sm:pl-4 border-l border-white/10 text-center shrink-0">
                        <div class="font-teko text-4xl font-black leading-none {'text-brand-accent' if podium else 'text-white'}">{s['goals']}</div>
                        <div class="text-gray-400 text-xs sm:text-sm">{'Goal' if s['goals'] == 1 else 'Goals'}</div>
                    </div>
                </li>""")
body = "\n".join(items) or '                <li class="text-sm text-gray-400">No goals yet.</li>'

page = INDEX.read_text(encoding="utf-8")
new, n = re.subn(r"(<!-- scorers:start -->\n).*?(\n\s*<!-- scorers:end -->)",
                 lambda m: m.group(1) + body + m.group(2), page, flags=re.S)
if n != 1:
    raise SystemExit("scorers markers not found in index.html")
total = f'{data.get("totalGoals", 0)} goals • {len(data.get("scorers", []))} scorers'
new = re.sub(r'(<span id="scorers-total"[^>]*>)[^<]*(</span>)', lambda m: m.group(1) + esc(total) + m.group(2), new)
if new != page:
    INDEX.write_text(new, encoding="utf-8")
    print("index.html: top scorers updated")
else:
    print("index.html: top scorers unchanged")
