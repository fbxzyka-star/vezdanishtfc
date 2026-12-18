#!/usr/bin/env python3
"""Build news.html (the full match report page) from index.html.

news.html reuses the head, header and footer of index.html so it always looks
like the rest of the site. Run after changing the header or footer:

    python3 tools/build_news_page.py
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
src = (ROOT / "index.html").read_text(encoding="utf-8")


def between(start_marker, end_marker, include_end=True):
    a = src.index(start_marker)
    b = src.index(end_marker, a) + (len(end_marker) if include_end else 0)
    return src[a:b]


head = between("<!DOCTYPE html>", "</head>")
head = re.sub(r"<title>.*?</title>", "<title>Match report | FC Vezhdanisht Rumst</title>", head, count=1)
head = re.sub(r'(<meta name="description" content=")[^"]*', r"\1Match report from FC Vezhdanisht Rumst, futsal club in 2 Prov. Antwerpen.", head, count=1)
head = head.replace('<link rel="canonical" href="https://vezhdanishtfc.com/">', '<link rel="canonical" href="https://vezhdanishtfc.com/news.html">')
head = head.replace('<meta property="og:url" content="https://vezhdanishtfc.com/">', '<meta property="og:url" content="https://vezhdanishtfc.com/news.html">')
head = head.replace('<meta property="og:type" content="website">', '<meta property="og:type" content="article">')

header = between("    <!-- MAIN NAVBAR", "</header>")
footer = between("    <footer", "</footer>")
# links to sections of the home page
fix = lambda html: re.sub(r'href="#([a-z][\w-]*)"', r'href="index.html#\1"', html)
header, footer = fix(header), fix(footer)
# "News" is always visible here
header = header.replace("news-link hidden ", "news-link ")

page = head + """
<body class="selection:bg-brand-red selection:text-white overflow-x-hidden bg-brand-black">
""" + header + """

    <main id="report" class="bg-brand-black min-h-[60vh]">
        <article class="max-w-4xl mx-auto px-4 sm:px-6 py-8 sm:py-12">
            <a href="index.html#news" class="inline-flex items-center gap-2 text-gray-400 hover:text-white text-sm font-bold uppercase tracking-wider mb-6">
                <i class="fa-solid fa-arrow-left"></i> All news
            </a>
            <div id="report-visual" class="relative h-64 sm:h-[26rem] rounded-2xl overflow-hidden border border-white/10 bg-brand-card"></div>
            <p id="report-cover-caption" class="hidden text-gray-400 text-xs sm:text-sm italic mt-2"></p>
            <div class="mt-6">
                <span id="report-tag" class="inline-block bg-brand-red text-white text-[11px] sm:text-xs font-black uppercase tracking-widest px-3 py-1.5 rounded">Match report</span>
                <h1 id="report-title" class="text-white font-black text-3xl sm:text-5xl leading-tight mt-3 mb-3">Loading report…</h1>
                <div id="report-meta" class="mb-6"></div>
                <p id="report-summary" class="text-white text-lg sm:text-xl font-semibold leading-relaxed mb-6 pb-6 border-b border-white/10"></p>
                <div id="report-body" class="text-gray-200 text-base sm:text-lg leading-relaxed"></div>
                <p id="report-ai-note" class="mt-6 text-xs text-gray-500 italic">This report was written automatically from official match data and published by FC Vezhdanisht Rumst.</p>
            </div>
            <section id="report-gallery" class="hidden mt-10">
                <h2 class="text-white font-teko text-4xl font-black uppercase tracking-wide mb-4">Match photos</h2>
                <div id="report-gallery-grid" class="grid grid-cols-2 sm:grid-cols-3 gap-3"></div>
            </section>
            <div class="mt-10 flex flex-wrap gap-3">
                <a href="index.html#news" class="inline-flex items-center gap-2 bg-brand-red hover:bg-red-600 text-white font-bold uppercase text-sm tracking-wider px-6 py-3 rounded-xl transition">
                    <i class="fa-solid fa-arrow-left"></i> Back to news
                </a>
                <button type="button" id="share-btn" class="inline-flex items-center gap-2 bg-brand-card hover:bg-brand-lightcard border border-white/10 text-white font-bold uppercase text-sm tracking-wider px-6 py-3 rounded-xl transition">
                    <i class="fa-solid fa-share-nodes"></i> Share
                </button>
            </div>
            <section id="more-news" class="hidden mt-14 pt-8 border-t border-white/10">
                <h2 class="text-white font-teko text-4xl font-black uppercase tracking-wide mb-4">More news</h2>
                <div id="more-news-list" class="grid grid-cols-1 sm:grid-cols-2 gap-4"></div>
            </section>
        </article>
    </main>

""" + footer + """

    <script>
        const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
        function toggleMenu(open) {
            const menu = document.getElementById('mobile-menu');
            const btn = document.getElementById('menu-btn');
            const show = open ?? menu.classList.contains('hidden');
            menu.classList.toggle('hidden', !show);
            btn.setAttribute('aria-expanded', show);
            btn.innerHTML = show ? '<i class="fa-solid fa-xmark"></i>' : '<i class="fa-solid fa-bars"></i>';
        }
        function visual(a) {
            if (a.image) return `<img src="${esc(a.image)}" alt="${esc((a.gallery && a.gallery[0] && a.gallery[0].caption) || '')}" class="absolute inset-0 w-full h-full object-cover">`;
            const crest = (src, cls) => `<span class="w-20 h-20 sm:w-28 sm:h-28 rounded-full bg-white/95 p-1.5 shadow-2xl overflow-hidden flex items-center justify-center ${cls}">${src ? `<img src="${esc(src)}" alt="" class="w-full h-full object-contain rounded-full">` : ''}</span>`;
            const home = a.venue === 'home';
            const us = crest('assets/logo.png', 'ring-4 ring-brand-red'), them = crest(a.opponentLogo, 'ring-4 ring-white/20');
            const score = !a.score ? 'VS' : home ? `${a.score.club}-${a.score.opponent}` : `${a.score.opponent}-${a.score.club}`;
            return `<div class="absolute inset-0 news-stripes"></div>
                <div class="absolute inset-0 flex items-center justify-center gap-4 sm:gap-8">${home ? us : them}
                <span class="font-teko font-black text-white leading-none text-6xl sm:text-8xl drop-shadow-[0_4px_12px_rgba(0,0,0,.8)]">${score}</span>${home ? them : us}</div>`;
        }
        function timeAgo(iso) {
            const s = (Date.now() - new Date(iso)) / 1000;
            if (s < 3600) return Math.max(1, Math.round(s / 60)) + ' min ago';
            if (s < 86400) { const h = Math.round(s / 3600); return h + (h === 1 ? ' hour ago' : ' hours ago'); }
            const d = Math.round(s / 86400);
            if (d < 7) return d + (d === 1 ? ' day ago' : ' days ago');
            return new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'Europe/Brussels' });
        }
        const result = a => ({ win: 'Win', loss: 'Loss', draw: 'Draw' }[a.result] || 'Full time');
        fetch('data/news.json', { cache: 'no-cache' }).then(r => r.json()).then(news => {
            const list = news.articles || [];
            const id = new URLSearchParams(location.search).get('id');
            const a = list.find(x => String(x.matchId) === id) || list[0];
            if (!a) { document.getElementById('report-title').textContent = 'Report not found'; return; }
            document.title = `${a.title} | FC Vezhdanisht Rumst`;
            document.getElementById('report-visual').innerHTML = visual(a);
            const cap = a.image && a.gallery && a.gallery[0] && a.gallery[0].caption;
            if (cap) { const c = document.getElementById('report-cover-caption'); c.textContent = cap; c.classList.remove('hidden'); }
            document.getElementById('report-title').textContent = a.title;
            document.getElementById('report-meta').innerHTML = `<div class="flex flex-wrap items-center gap-x-5 gap-y-1 text-gray-400 text-sm">
                <span><i class="fa-regular fa-clock text-brand-red mr-1.5"></i>${esc(timeAgo(a.createdAt || a.date))}</span>
                ${a.kind === 'club' ? '<span><i class="fa-solid fa-bullhorn text-brand-red mr-1.5"></i>Official announcement</span>' : `<span><i class="fa-solid fa-futbol text-brand-red mr-1.5"></i>${a.kind === 'preview' ? 'Kick-off ' + esc(new Date(a.kickOff || a.date).toLocaleString('en-GB', { weekday: 'long', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Brussels' })) : result(a)} · ${a.venue === 'home' ? 'Home' : 'Away'} vs ${esc(a.opponent)}</span>`}</div>`;
            if (a.kind === 'club') document.getElementById('report-ai-note').remove();   // written by the club, not generated
            if (a.kind === 'preview' || a.kind === 'club') document.getElementById('report-tag').textContent = a.kind === 'club' ? 'Club news' : 'Match preview';
            document.getElementById('report-summary').textContent = a.summary;
            document.getElementById('report-body').innerHTML = (a.paragraphs || []).map(p => `<p class="mb-4 last:mb-0">${esc(p)}</p>`).join('');
            const gal = (a.gallery || []).slice(a.image ? 1 : 0);   // all photos when the cover shows the crests
            if (gal.length) {
                document.getElementById('report-gallery').classList.remove('hidden');
                document.getElementById('report-gallery-grid').innerHTML = gal.map(g => `<figure class="m-0">
                    <a href="${esc(g.src)}" target="_blank" rel="noopener" class="block rounded-xl overflow-hidden border border-white/10 hover:border-brand-red transition">
                        <img src="${esc(g.src)}" alt="${esc(g.caption)}" loading="lazy" class="w-full aspect-[4/3] object-cover transition-transform duration-500 hover:scale-105"></a>
                    ${g.caption ? `<figcaption class="text-gray-400 text-xs sm:text-sm mt-1.5 leading-snug">${esc(g.caption)}</figcaption>` : ''}</figure>`).join('');
            }
            const more = list.filter(x => x !== a).slice(0, 4);
            if (more.length) {
                document.getElementById('more-news').classList.remove('hidden');
                document.getElementById('more-news-list').innerHTML = more.map(x => `<a href="news.html?id=${encodeURIComponent(x.matchId)}"
                    class="group block bg-brand-card border border-white/10 hover:border-brand-red/60 rounded-2xl p-5 transition">
                    <span class="text-xs text-gray-400">${esc(timeAgo(x.createdAt || x.date))} · ${x.score ? result(x) + ' ' + x.score.club + '-' + x.score.opponent : x.kind === 'club' ? 'Club news' : 'Match preview'}</span>
                    <span class="block text-white group-hover:text-brand-red font-black text-lg leading-snug mt-1 transition-colors">${esc(x.title)}</span></a>`).join('');
            }
            document.getElementById('share-btn').addEventListener('click', async () => {
                const url = location.href;
                try {
                    if (navigator.share) await navigator.share({ title: a.title, url });
                    else { await navigator.clipboard.writeText(url); document.getElementById('share-btn').innerHTML = '<i class="fa-solid fa-check"></i> Link copied'; }
                } catch (e) {}
            });
        }).catch(() => { document.getElementById('report-title').textContent = 'Report not available right now'; });
    </script>
</body>
</html>
"""
(ROOT / "news.html").write_text(page, encoding="utf-8")
print("Wrote news.html")
