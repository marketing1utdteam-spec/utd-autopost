"""UTM-мітки на ВСІ наші посилання в підписах і описах — у момент публікації.

🔴 НАВІЩО (власник 25.11.2026): «нам треба відслідковувати всі данні а не діяти
наосліп». Аудит соцмереж того ж дня показав: за осінь у GA4 лістингів Theme Store
лише 2 сесії з міткою `youtube`, решта переходів з соцмереж розчиняється в
`(direct)`. Тобто ми не могли відповісти навіть на «чи продали 4 Victory через
ролики». Мітки ставились руками, у частині підписів і з різними назвами полів.

🔴 ЧОМУ ТУТ, а не в файлах підписів. Підписи пише чат Вікторії, їх сотні, і будь-яка
ручна вимога «не забудь мітку» живе до першого пропуску. Одна функція в точці
публікації ставить мітку кожному посту кожної мережі, і забути її неможливо.

🔴 ЩО ЧІПАЄМО. Лише посилання на НАШ продукт: utdweb.team (з піддоменами) і сторінки
наших тем у Theme Store (+ пошук `?q=utd`). Чужі адреси — ні: мережа вже обпеклась,
коли дописала наші мітки в цитати на dawn/horizon (`utd-seo-network/tools/utm-links.mjs`).

🔴 ВЖЕ Є `utm_source` — не перезаписуємо: автор міг поставити свою кампанію навмисно.

🔴 ПОШУК `?q=utd` БІЛЬШЕ НЕ ДАЄМО ЛЮДЯМ (рішення власника 10.12.2026). На сторінці
пошуку Theme Store є фільтри стору: людина йде в них, бачить чужі теми, і наші
зникають з видачі. Окремої сторінки Shopify з усіма 7 нашими темами немає (шість на
`designers/utd2`, Ultra окремо). Тому «усі наші теми» = `utdweb.team/shopify-themes/`:
там усі 7, фільтрів немає, з кожної є перехід у стор. Конкретна тема й далі веде на
свій пресет у сторі. У черзі на 10.12 лежало щонайменше 29 запланованих підписів з
`?q=utd`, і нові пише чат Вікторії, тому адреса підміняється ТУТ, у точці публікації,
а не правкою файлів: так стара адреса не просочиться ні з черги, ні з нового підпису.

Схема (однакова для всіх мереж, щоб у GA4 зводилось одним запитом):
    utm_source   = instagram | facebook | threads | linkedin | youtube | tiktok
    utm_medium   = social (youtube: video)
    utm_campaign = назва теми з адреси (victory, fuse…)
                 | all  — «усі наші теми»: utdweb.team/shopify-themes/ (з 10.12.2026),
                          раніше пошук ?q=utd; назва та сама, щоб ряд не рвався
                 | site — інші сторінки utdweb.team
    utm_content  = id запису в черзі — щоб бачити, ЯКИЙ САМЕ пост привів людину
"""
import re
import urllib.parse

OUR_THEMES = {"allure", "boutique", "fuse", "gain", "impression", "ultra", "victory"}
URL_RE = re.compile(r"https?://[^\s<>()\"'«»]+")
TRAIL = ".,;:!?)]}…"
ALL_THEMES = "utdweb.team/shopify-themes/"
# Пошук наших тем у сторі — зі схемою або без (у підписах IG трапляється голий текст).
# Хвіст `&…` (чужі параметри, мітка автора) переноситься на нову адресу.
# `/+` — бо в трьох підписях LinkedIn черги стоїть `themes.shopify.com//themes?q=utd`
# (заміряно 10.12.2026 прогоном підміни по всіх 114 файлах черги з `?q=utd`).
SEARCH_RE = re.compile(r"(https?://)?(?:www\.)?themes\.shopify\.com/+themes/?\?q=utd"
                       r"(?![a-z0-9_-])((?:&[^\s<>()\"'«»#]*)?)", re.I)


def _ours(u):
    h = (u.hostname or "").lower()
    if h == "utdweb.team" or h.endswith(".utdweb.team"):
        return "all" if u.path.rstrip("/") == "/shopify-themes" else "site"
    if h != "themes.shopify.com":
        return None
    q = urllib.parse.parse_qs(u.query)
    if q.get("q", [""])[0].lower() == "utd":
        return "all"
    m = re.match(r"^/themes/([a-z0-9-]+)", u.path)
    return m.group(1) if m and m.group(1) in OUR_THEMES else None


def tag_url(url, source, content, medium=None):
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    campaign = _ours(u)
    if not campaign:
        return url
    q = urllib.parse.parse_qsl(u.query, keep_blank_values=True)
    if any(k == "utm_source" for k, _ in q):
        return url
    q += [("utm_source", source),
          ("utm_medium", medium or ("video" if source == "youtube" else "social")),
          ("utm_campaign", campaign),
          ("utm_content", re.sub(r"[^a-z0-9_-]+", "-", str(content).lower()).strip("-")[:60])]
    return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path,
                                    urllib.parse.urlencode(q), u.fragment))


def replace_search(text):
    """`themes.shopify.com/themes?q=utd` → `utdweb.team/shopify-themes/`.
    Схема зберігається як була: голий текст лишається голим."""
    def rep(m):
        rest = m.group(2).rstrip(".,;:!?)]}…")
        tail = m.group(2)[len(rest):]
        rest = rest.lstrip("&")
        return ("https://" if m.group(1) else "") + ALL_THEMES + (f"?{rest}" if rest else "") + tail
    return SEARCH_RE.sub(rep, text or "")


def tag(text, source, content, medium=None):
    """Повертає текст, де кожне наше посилання має UTM. Розділові знаки в кінці
    адреси (крапка після посилання) лишаються поза адресою."""
    if not text:
        return text
    text = replace_search(text)

    def rep(m):
        url = m.group(0)
        tail = ""
        while url and url[-1] in TRAIL:
            tail = url[-1] + tail
            url = url[:-1]
        return tag_url(url, source, content, medium) + tail

    return URL_RE.sub(rep, text)


if __name__ == "__main__":
    cases = [
        ("Try it: https://themes.shopify.com/themes/victory/presets/nitro.", "instagram", "p1",
         "utm_source=instagram&utm_medium=social&utm_campaign=victory&utm_content=p1"),
        # пошук ?q=utd підміняється на нашу сторінку всіх тем (10.12.2026)
        ("All: https://themes.shopify.com/themes?q=utd", "youtube", "reel 116",
         "https://utdweb.team/shopify-themes/?utm_source=youtube&utm_medium=video&utm_campaign=all&utm_content=reel-116"),
        ("All: https://themes.shopify.com/themes?q=utd&sort_by=popularity.", "threads", "z",
         "https://utdweb.team/shopify-themes/?sort_by=popularity&utm_source=threads"),
        ("Site https://utdweb.team/shopify-themes/", "threads", "x", "utm_campaign=all"),
        ("Site https://utdweb.team/shopify-themes", "threads", "x", "utm_campaign=all"),
        ("Gain manual https://utdweb.team/shopify-themes/gain/manual/", "threads", "x", "utm_campaign=site"),
        ("Home https://utdweb.team/", "threads", "x", "utm_campaign=site"),
        # не наше — не чіпаємо
        ("Dawn https://themes.shopify.com/themes/dawn", "instagram", "p", None),
        ("Docs https://example.com/a", "instagram", "p", None),
        # уже з міткою — не чіпаємо
        ("https://themes.shopify.com/themes/fuse?utm_source=x", "instagram", "p", None),
    ]
    bad = 0
    for text, src, cid, want in cases:
        got = tag(text, src, cid)
        ok = (got == text) if want is None else (want in got and got.count("utm_source") == 1)
        bad += not ok
        print("✅" if ok else "❌", got)
    # голий текст без схеми: підміна є, мітки немає (як і раніше — посилання не клікабельне)
    t = tag("👉 themes.shopify.com/themes?q=utd\nnext", "instagram", "p")
    ok = t == "👉 utdweb.team/shopify-themes/\nnext" and "q=utd" not in t
    bad += not ok
    print("✅" if ok else "❌", repr(t))
    # подвійний слеш, як у reel104/105/111 (LinkedIn)
    t = tag("https://themes.shopify.com//themes?q=utd", "linkedin", "p")
    ok = t.startswith("https://utdweb.team/shopify-themes/?utm_source=linkedin")
    bad += not ok
    print("✅" if ok else "❌", t)
    # ?q=utdx чи інший пошук не чіпаємо
    for keep in ("https://themes.shopify.com/themes?q=utdx", "https://themes.shopify.com/themes?q=dawn"):
        ok = replace_search(keep) == keep
        bad += not ok
        print("✅" if ok else "❌", keep)
    # крапка в кінці лишилась поза адресою
    t = tag("See https://utdweb.team/a.", "facebook", "q")
    ok = t.endswith("utm_content=q.")
    bad += not ok
    print("✅" if ok else "❌", t)
    raise SystemExit(1 if bad else 0)
