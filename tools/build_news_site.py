#!/usr/bin/env python3
"""Build the static news pages that search engines can read.

From data/news.json this writes:
  news/<slug>/index.html   one page per article (text in the HTML, title,
                           description, link preview image, NewsArticle data)
  news/index.html          all articles, newest first
  sitemap.xml              home page, news page and every article

Each article gets a "slug" in data/news.json the first time it is built, so its
address never changes. Pages reuse the head, header and footer of index.html.
Run after every change to data/news.json (the news workflow does this):

    python3 tools/build_news_site.py
"""
import datetime
import html
import json
import pathlib
import re
import shutil
import unicodedata

ROOT = pathlib.Path(__file__).resolve().parent.parent
SITE = "https://vezhdanishtfc.com"
CLUB = "FC Vezhdanisht Rumst"
NEWS_JSON = ROOT / "data" / "news.json"
src = (ROOT / "index.html").read_text(encoding="utf-8")
esc = lambda s: html.escape(str(s if s is not None else ""), quote=True)


def between(start_marker, end_marker):
    a = src.index(start_marker)
    return src[a:src.index(end_marker, a) + len(end_marker)]


# ---- shared parts of index.html -------------------------------------------
HEAD = between("<!DOCTYPE html>", "</head>")
# page specific tags are written per page below
HEAD = re.sub(r"\s*<title>.*?</title>", "", HEAD, count=1)
HEAD = re.sub(r'\s*<meta name="description"[^>]*>', "", HEAD, count=1)
HEAD = re.sub(r'\s*<link rel="canonical"[^>]*>', "", HEAD, count=1)
HEAD = re.sub(r'\s*<meta property="og:(type|title|description|url|image)"[^>]*>', "", HEAD)
HEAD = re.sub(r'\s*<meta name="twitter:[^>]*>', "", HEAD)
HEAD = re.sub(r'\s*<!-- Club info for search engines -->\s*<script type="application/ld\+json">.*?</script>', "", HEAD, flags=re.S)
# pages live in /news/..., so relative links (assets/..., index.html) start from the site root
HEAD = HEAD.replace("<head>", '<head>\n    <base href="/">', 1)

fix = lambda h: re.sub(r'href="#([a-z][\w-]*)"', r'href="index.html#\1"', h)
HEADER = fix(between("    <!-- MAIN NAVBAR", "</header>")).replace("news-link hidden ", "news-link ")
FOOTER = fix(between("    <footer", "</footer>"))

SCRIPT = """
    <script>
        function toggleMenu(open) {
            const menu = document.getElementById('mobile-menu');
            const btn = document.getElementById('menu-btn');
            const show = open ?? menu.classList.contains('hidden');
            menu.classList.toggle('hidden', !show);
            btn.setAttribute('aria-expanded', show);
            btn.innerHTML = show ? '<i class="fa-solid fa-xmark"></i>' : '<i class="fa-solid fa-bars"></i>';
        }
        const share = document.getElementById('share-btn');
        if (share) share.addEventListener('click', async () => {
            try {
                if (navigator.share) await navigator.share({ title: document.title, url: location.href });
                else { await navigator.clipboard.writeText(location.href); share.innerHTML = '<i class="fa-solid fa-check"></i> Link copied'; }
            } catch (e) {}
        });
    </script>
</body>
</html>
"""


# ---- helpers ---------------------------------------------------------------
def slugify(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return text[:80].rstrip("-") or "news"


def when(a):
    return datetime.datetime.fromisoformat(a.get("createdAt") or a["date"])


def nice_date(a):
    d = when(a).astimezone(datetime.timezone(datetime.timedelta(hours=1)))
    return f"{d.day} {d:%B %Y}"


def kind(a):
    return a.get("kind", "report")


def tag_text(a):
    return {"preview": "Match preview", "club": "Club news"}.get(kind(a), "Match report")


def result_line(a):
    if kind(a) == "club":
        return "Official announcement"
    side = "Home" if a.get("venue") == "home" else "Away"
    if kind(a) == "preview":
        d = datetime.datetime.fromisoformat(a.get("kickOff") or a["date"])
        return f"Kick-off {d:%A} {d.day} {d:%B, %H:%M} · {side} vs {a.get('opponent', '')}"
    res = {"win": "Win", "loss": "Loss", "draw": "Draw"}.get(a.get("result"), "Full time")
    return f"{res} · {side} vs {a.get('opponent', '')}"


def score_text(a):
    s = a.get("score")
    if not s:
        return "VS"
    return f"{s['club']}-{s['opponent']}" if a.get("venue") == "home" else f"{s['opponent']}-{s['club']}"


def visual(a, big=True):
    """The article photo, or the two crests with the score on the club stripes."""
    if a.get("image"):
        cap = (a.get("gallery") or [{}])[0].get("caption", "")
        return f'<img src="{esc(a["image"])}" alt="{esc(cap)}" class="absolute inset-0 w-full h-full object-cover">'
    size = "w-20 h-20 sm:w-28 sm:h-28" if big else "w-12 h-12"
    def crest(img, ring):
        inner = f'<img src="{esc(img)}" alt="" class="w-full h-full object-contain rounded-full">' if img else ""
        return f'<span class="{size} rounded-full bg-white/95 p-1.5 shadow-2xl overflow-hidden flex items-center justify-center {ring}">{inner}</span>'
    us, them = crest("assets/logo.png", "ring-4 ring-brand-red"), crest(a.get("opponentLogo"), "ring-4 ring-white/20")
    left, right = (us, them) if a.get("venue") == "home" else (them, us)
    text = "text-6xl sm:text-8xl" if big else "text-3xl"
    # data-nosnippet: Google should not use the score as a title or snippet
    return f"""<div class="absolute inset-0 news-stripes"></div>
                <div data-nosnippet class="absolute inset-0 flex items-center justify-center gap-4 sm:gap-8">{left}
                <span class="font-teko font-black text-white leading-none {text} drop-shadow-[0_4px_12px_rgba(0,0,0,.8)]">{score_text(a)}</span>{right}</div>"""


def abs_url(path):
    return path if path.startswith("http") else f"{SITE}/{path.lstrip('/')}"


def head_for(title, description, url, image, og_type, extra=""):
    tags = f"""
    <title>{esc(title)}</title>
    <meta name="description" content="{esc(description)}">
    <link rel="canonical" href="{esc(url)}">
    <meta property="og:type" content="{og_type}">
    <meta property="og:title" content="{esc(title)}">
    <meta property="og:description" content="{esc(description)}">
    <meta property="og:url" content="{esc(url)}">
    <meta property="og:image" content="{esc(image)}">
    <meta name="twitter:card" content="summary_large_image">{extra}
</head>"""
    return HEAD.replace("\n</head>", tags, 1) if "\n</head>" in HEAD else HEAD.replace("</head>", tags, 1)


def page(head, main):
    return head + """
<body class="selection:bg-brand-red selection:text-white overflow-x-hidden bg-brand-black">
""" + HEADER + "\n\n" + main + "\n\n" + FOOTER + "\n" + SCRIPT


def card(x):
    return f"""<a href="news/{x['slug']}/" class="news-card group block bg-brand-card border border-white/10 hover:border-brand-red/60 rounded-2xl overflow-hidden transition">
                    <div class="relative aspect-[16/9] overflow-hidden"><div class="news-zoom absolute inset-0">{visual(x, big=False)}</div></div>
                    <div class="p-5">
                        <span class="inline-block bg-brand-red text-white text-[10px] font-black uppercase tracking-widest px-2.5 py-1 rounded">{tag_text(x)}</span>
                        <span class="block text-white group-hover:text-brand-red font-black text-lg leading-snug mt-2 transition-colors">{esc(x['title'])}</span>
                        <span class="block text-gray-400 text-xs mt-2">{nice_date(x)} · {esc(result_line(x))}</span>
                    </div></a>"""


# ---- build -----------------------------------------------------------------
news = json.loads(NEWS_JSON.read_text(encoding="utf-8"))
articles = sorted(news.get("articles", []), key=when, reverse=True)

# give every article a lasting address
used = {a["slug"] for a in articles if a.get("slug")}
changed = False
for a in sorted(articles, key=when):
    if not a.get("slug"):
        base = slugify(a["title"])
        slug, n = base, 2
        while slug in used:
            slug, n = f"{base}-{n}", n + 1
        a["slug"] = slug
        used.add(slug)
        changed = True
if changed:
    NEWS_JSON.write_text(json.dumps(news, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

out = ROOT / "news"
if out.exists():
    shutil.rmtree(out)
out.mkdir()

logo = f"{SITE}/assets/logo.png"
publisher = {"@type": "SportsOrganization", "name": CLUB, "url": SITE + "/", "logo": {"@type": "ImageObject", "url": logo}}

for a in articles:
    url = f"{SITE}/news/{a['slug']}/"
    image = abs_url(a["image"]) if a.get("image") else logo
    ld = {
        "@context": "https://schema.org", "@type": "NewsArticle",
        "headline": a["title"][:110], "description": a.get("summary", ""),
        "image": [image], "datePublished": when(a).isoformat(), "dateModified": when(a).isoformat(),
        "author": {"@type": "Organization", "name": CLUB, "url": SITE + "/"},
        "publisher": publisher, "mainEntityOfPage": url,
    }
    extra = '\n    <meta property="article:published_time" content="' + when(a).isoformat() + '">' \
        + '\n    <script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False) + "</script>"
    cover_cap = (a.get("gallery") or [{}])[0].get("caption", "") if a.get("image") else ""
    gallery = (a.get("gallery") or [])[1 if a.get("image") else 0:]
    gallery_html = ""
    if gallery:
        figs = "".join(f"""
                    <figure class="m-0">
                        <a href="{esc(g['src'])}" target="_blank" rel="noopener" class="block rounded-xl overflow-hidden border border-white/10 hover:border-brand-red transition">
                            <img src="{esc(g['src'])}" alt="{esc(g.get('caption', ''))}" loading="lazy" class="w-full aspect-[4/3] object-cover transition-transform duration-500 hover:scale-105"></a>
                        {f'<figcaption class="text-gray-400 text-xs sm:text-sm mt-1.5 leading-snug">{esc(g["caption"])}</figcaption>' if g.get('caption') else ''}
                    </figure>""" for g in gallery)
        gallery_html = f"""
            <section class="mt-10">
                <h2 class="text-white font-teko text-4xl font-black uppercase tracking-wide mb-4">{'Photos' if kind(a) == 'club' else 'Match photos'}</h2>
                <div class="grid grid-cols-2 sm:grid-cols-3 gap-3">{figs}
                </div>
            </section>"""
    more = [x for x in articles if x is not a][:4]
    more_html = ""
    if more:
        more_html = f"""
            <section class="mt-14 pt-8 border-t border-white/10">
                <h2 class="text-white font-teko text-4xl font-black uppercase tracking-wide mb-4">More news</h2>
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    {''.join(card(x) for x in more)}
                </div>
            </section>"""
    note = "" if kind(a) == "club" else \
        '\n                <p class="mt-6 text-xs text-gray-500 italic">This report was written automatically from official match data and published by FC Vezhdanisht Rumst.</p>'
    # a line starting with "— " names who is speaking (club news statements)
    body = "".join(f'\n                    <p class="mt-8 mb-2 text-white font-bold">{esc(p)}</p>' if p.startswith("— ")
                   else f'\n                    <p class="mb-4 last:mb-0">{esc(p)}</p>' for p in a.get("paragraphs", []))
    # club news: the whole photo, nothing cut off and no text on top of it
    if kind(a) == "club" and a.get("image"):
        cover = f'''<div class="rounded-2xl overflow-hidden border border-white/10 bg-brand-card">
                <img src="{esc(a['image'])}" alt="{esc(cover_cap)}" class="block w-full h-auto">
            </div>'''
    else:
        cover = f'''<div class="relative h-64 sm:h-[26rem] rounded-2xl overflow-hidden border border-white/10 bg-brand-card">
                {visual(a)}
            </div>'''
    main = f"""    <main id="report" class="bg-brand-black min-h-[60vh]">
        <article class="max-w-4xl mx-auto px-4 sm:px-6 py-8 sm:py-12">
            <a href="news/" class="inline-flex items-center gap-2 text-gray-400 hover:text-white text-sm font-bold uppercase tracking-wider mb-6">
                <i class="fa-solid fa-arrow-left"></i> All news
            </a>
            {cover}{f'''
            <p class="text-gray-400 text-xs sm:text-sm italic mt-2">{esc(cover_cap)}</p>''' if cover_cap else ''}
            <div class="mt-6">
                <span class="inline-block bg-brand-red text-white text-[11px] sm:text-xs font-black uppercase tracking-widest px-3 py-1.5 rounded">{tag_text(a)}</span>
                <h1 class="text-white font-black text-3xl sm:text-5xl leading-tight mt-3 mb-3">{esc(a['title'])}</h1>
                <div class="mb-6 flex flex-wrap items-center gap-x-5 gap-y-1 text-gray-400 text-sm">
                    <span><i class="fa-regular fa-calendar text-brand-red mr-1.5"></i><time datetime="{when(a).isoformat()}">{nice_date(a)}</time></span>
                    <span><i class="fa-solid {'fa-bullhorn' if kind(a) == 'club' else 'fa-futbol'} text-brand-red mr-1.5"></i>{esc(result_line(a))}</span>
                </div>
                <p class="text-white text-lg sm:text-xl font-semibold leading-relaxed mb-6 pb-6 border-b border-white/10">{esc(a.get('summary', ''))}</p>
                <div class="text-gray-200 text-base sm:text-lg leading-relaxed">{body}
                </div>{note}
            </div>{gallery_html}
            <div class="mt-10 flex flex-wrap gap-3">
                <a href="news/" class="inline-flex items-center gap-2 bg-brand-red hover:bg-red-600 text-white font-bold uppercase text-sm tracking-wider px-6 py-3 rounded-xl transition">
                    <i class="fa-solid fa-arrow-left"></i> All news
                </a>
                <button type="button" id="share-btn" class="inline-flex items-center gap-2 bg-brand-card hover:bg-brand-lightcard border border-white/10 text-white font-bold uppercase text-sm tracking-wider px-6 py-3 rounded-xl transition">
                    <i class="fa-solid fa-share-nodes"></i> Share
                </button>
            </div>{more_html}
        </article>
    </main>"""
    d = out / a["slug"]
    d.mkdir()
    head = head_for(f"{a['title']} | {CLUB}", a.get("summary", "")[:300], url, image, "article", extra)
    (d / "index.html").write_text(page(head, main), encoding="utf-8")

# news overview
cards = "\n                ".join(card(x) for x in articles) or '<p class="text-gray-400">No news yet.</p>'
main = f"""    <main id="news-list" class="bg-brand-black min-h-[60vh]">
        <section class="max-w-6xl mx-auto px-4 sm:px-6 py-8 sm:py-12">
            <p class="text-brand-red font-bold uppercase tracking-[0.2em] text-xs sm:text-sm mb-2">Club news &amp; match reports</p>
            <h1 class="text-white font-teko text-5xl sm:text-7xl font-black uppercase leading-none mb-8">Latest news</h1>
            <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-5">
                {cards}
            </div>
        </section>
    </main>"""
desc = f"News and match reports from {CLUB}, futsal club in 2 Prov. Antwerpen."
(out / "index.html").write_text(page(head_for(f"News | {CLUB}", desc, f"{SITE}/news/", logo, "website"), main), encoding="utf-8")

# sitemap (dates come from the articles, so it only changes when the news does)
latest = when(articles[0]).date().isoformat() if articles else datetime.date.today().isoformat()
urls = [(f"{SITE}/", latest, "daily", "1.0", logo), (f"{SITE}/news/", latest, "daily", "0.8", None)]
urls += [(f"{SITE}/news/{a['slug']}/", when(a).date().isoformat(), "monthly", "0.6",
          abs_url(a["image"]) if a.get("image") else None) for a in articles]
xml = ['<?xml version="1.0" encoding="UTF-8"?>',
       '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">']
for loc, mod, freq, prio, img in urls:
    xml.append(f"  <url>\n    <loc>{loc}</loc>\n    <lastmod>{mod}</lastmod>\n    <changefreq>{freq}</changefreq>\n    <priority>{prio}</priority>")
    if img:
        xml.append(f"    <image:image>\n      <image:loc>{img}</image:loc>\n    </image:image>")
    xml.append("  </url>")
xml.append("</urlset>")
(ROOT / "sitemap.xml").write_text("\n".join(xml) + "\n", encoding="utf-8")
print(f"Wrote news/ ({len(articles)} articles) and sitemap.xml")
