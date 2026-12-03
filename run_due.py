#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Раннер по расписанию: публикует IG-посты и рилсы, у которых наступила дата и которые ещё не опубликованы.
FB идёт через нативное отложенное планирование Meta (см. fb_bulk_schedule.py), тут — только IG (нет нативного расписания).
Запуск: python run_due.py [--date YYYY-MM-DD] [--dry-run]
"""
import re
import json, os, glob, argparse, datetime
import meta_post as M
import social_post as S
import post_validate as V

HERE = os.path.dirname(os.path.abspath(__file__))

def today_brussels():
    """Сьогоднішня дата за Брюсселем — ми живемо за ним.

    🔴 БУЛО `utcnow() + 2 години` з коментарем «для наших целей достаточно фикс».
    Станом на 08.10.2026 це вже не так, і дата поломки відома наперед.

    Брюссель переходить на зимовий час (CET, +1) в останню неділю жовтня —
    **25.10.2026**. Після цього жорсткий +2 дає на годину більше, ніж є. Саме по собі
    це нешкідливо, але рівно між 22:00 і 23:00 UTC (00:00-01:00 за Брюсселем)
    опівніч за «+2» уже настала, а справжня ще ні — і функція повертає ЗАВТРАШНЮ
    дату. Прогін у цю годину опублікував би завтрашні пости на добу раніше.

    Заміряно: 15.11.2026 22:30 UTC → код дає 2026-11-16, правильно 2026-11-15.
    Планові прогони (21:10 за Брюсселем = 20:10 UTC) у це вікно не потрапляють, але
    ручний чи наздоганяльний — потрапить.

    Тепер пояс береться з бази часових зон, а не з припущення. Якщо `zoneinfo`
    недоступний (старий Python), падаємо на старий спосіб і КАЖЕМО про це, бо тиха
    підміна поведінки гірша за помилку.
    """
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("Europe/Brussels")).date().isoformat()
    except Exception as e:
        print(f"  🟡 zoneinfo недоступний ({type(e).__name__}) — дата рахується "
              f"жорстким +2, узимку можлива помилка на добу")
        return (datetime.datetime.utcnow() + datetime.timedelta(hours=2)).date().isoformat()

def _brussels_hour():
    """Година за Брюсселем для слотів «ранок/вечір» (той самий пояс, що й дата)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("Europe/Brussels")).hour
    except Exception:
        return (datetime.datetime.utcnow() + datetime.timedelta(hours=1)).hour

def env_int(name, default):
    """Ціле з оточення, де ПОРОЖНІЙ рядок теж означає «не задано».

    🔴 Заміряно 01.09.2026: воркфлоу передає MAX_PER_RUN: ${{ inputs.max_per_run }}, і на
    прогоні ЗА РОЗКЛАДОМ inputs порожні. Тобто змінна існує й дорівнює ''. А
    os.environ.get(name, default) віддає саме '' — типове значення застосовується лише коли
    ключа НЕМА взагалі. Через це int('') валив кожен розкладний прогін, і пости не виходили,
    хоча ручні запуски працювали.
    """
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        print(f"   🟡 {name}={raw!r} не число, беру {default}")
        return default

def load(p, default):
    fp = os.path.join(HERE, p)
    return json.load(open(fp)) if os.path.exists(fp) else default


_UTM_SOURCE = {"caption_ig.txt": "instagram", "caption_fb.txt": "facebook",
               "caption_th.txt": "threads", "caption_li.txt": "linkedin"}


def _caption(here, entry, per_network, shared):
    """Підпис + UTM на всі наші посилання (власник 25.11.2026: «не діяти наосліп»).

    Мітка ставиться ТУТ, у єдиній точці, через яку проходить підпис кожної мережі,
    а не у файлах підписів: так її неможливо забути. Деталі схеми — `utm.py`.
    """
    import utm
    txt = _caption_raw(here, entry, per_network, shared)
    return utm.tag(txt, _UTM_SOURCE.get(per_network, "social"), entry.get("id", ""))


def _caption_raw(here, entry, per_network, shared):
    """Підпис саме під цю мережу, інакше спільний.

    🔴 Порядок джерел: поле `caption_file` у записі → файл мережі в теці → спільний
    `caption.txt`. Причина такого порядку: чат Вікторії віддає підписи окремими файлами
    під кожну мережу (текст під LinkedIn і під TikTok не той самий), але поки для якоїсь
    мережі окремого файла немає, пост мусить піти зі спільним, а не впасти.

    Порожній підпис — це ПАДІННЯ, не попередження: пост без тексту марний, а карантин
    після пʼяти спроб дешевший за опублікований порожній пост.
    """
    if entry.get("caption_file"):
        # 🔴 `caption_file` ПЕРЕБИВАВ МЕРЕЖЕВИЙ ФАЙЛ, виправлено 12.10.2026.
        # Поле вказує на СПІЛЬНИЙ підпис (`reelNN_caption.txt`), і повернути його
        # одразу означало ніколи не побачити `reelNN_caption_ig.txt`, навіть коли
        # той лежить поруч. Тобто для всіх записів із цим полем мережеві підписи
        # не працювали за побудовою — а саме такі всі рілси.
        #
        # Межа навмисна: сусід береться, лише якщо він існує і не порожній. Якщо
        # його немає — поведінка та сама, що й була.
        _p = os.path.join(here, entry["caption_file"])
        if _p.endswith("caption.txt"):
            _sib = _p[: -len("caption.txt")] + per_network
            if os.path.exists(_sib):
                _t = open(_sib).read().strip()
                if _t:
                    print(f"  підпис: {os.path.basename(_sib)}")
                    return _t
        return open(_p).read().strip()
    # 🔴 Запасний шлях для РІЛСІВ, доданий 06.10.2026. Для тек (`media/ig/postNN/`)
    # запасний підпис лежить поруч файлом `caption_fb.txt`, і це працювало. Для
    # рілсів підписи звуться інакше — `reelNN_caption_fb.txt` — тож пошук
    # `media/reels/caption_fb.txt` не знаходив нічого й пост падав.
    #
    # Через це Facebook не міг узяти ЖОДЕН із 90 готових рілсів: під нього не було
    # окремих файлів, а до спільного `reelNN_caption.txt` код не вмів дотягнутись.
    # Мережа стояла не через брак матеріалу, а через розрив у двох правилах іменування.
    vid = entry.get("video") or ""
    if vid and not entry.get("folder"):
        stem = os.path.join(here, vid.rsplit(".", 1)[0])
        stem = re.sub(r"_(1x1|4x5|16x9)$", "", stem)
        for suffix in (per_network.replace("caption", "_caption"), "_caption.txt"):
            cand = stem + suffix
            if os.path.exists(cand):
                txt = open(cand).read().strip()
                if txt:
                    print(f"  підпис: {os.path.basename(cand)}")
                    return txt
    base = os.path.join(here, entry.get("folder") or os.path.dirname(entry.get("video") or ""))
    for name in (per_network, shared):
        p = os.path.join(base, name)
        if os.path.exists(p):
            txt = open(p).read().strip()
            if txt:
                print(f"  підпис: {name}")
                return txt
    raise RuntimeError(f"немає підпису: ні {per_network}, ні {shared} у {base}")


def _post_url(kind, plat_id):
    """Готове посилання на публікацію. Потрібне, щоб людина могла глянути очима, не
    складаючи URL руками, і щоб у реєстрі одразу було видно, куди саме пішов пост."""
    if not plat_id:
        return None
    # 🔴 Обидва типи YouTube, і це не дрібниця оформлення. Гілки для `yt_video` тут
    # не було, а знизу стоїть `return` у форматі Instagram — тобто опублікований
    # довгий ролик лягав би в реєстр з адресою `instagram.com/p/<id відео YouTube>`.
    # Реєстр — єдине місце, де айді публікації живе довше за логи (вони 90 днів),
    # тож хибне посилання означає втрачений доступ до власного поста.
    if kind in ("yt_short", "yt_video"):
        return f"https://youtu.be/{plat_id}"
    if kind == "fb_post":
        return f"https://www.facebook.com/{plat_id}"
    if kind == "th_post":
        return f"https://www.threads.net/@utd_web_team/post/{plat_id}"
    if kind == "li_post":
        return f"https://www.linkedin.com/feed/update/{plat_id}"
    if kind == "ig_story":
        return None      # сторіс живе 24 год, а media id не дає стабільної адреси
    if kind == "tt_post":
        return None      # TikTok вертає publish_id, а не адресу поста
    return f"https://www.instagram.com/p/{plat_id}"   # IG вертає media id, не shortcode

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date"); ap.add_argument("--dry-run", action="store_true")
    # 🔴 --only існує через РЕАЛЬНУ дірку, знайдену 04.09.2026 одразу після того, як я
    # додав Threads, LinkedIn і TikTok «лише локально». Локального прогону НЕ ІСНУВАЛО:
    # `autopost_trigger.sh` лише ЗАПУСКАЄ хмарний воркфлоу, локальної копії репозиторію
    # на машині немає. Тобто ці три типи пропускались би в хмарі й не виконувались ніде
    # взагалі — класичне «зелене, яке нічого не робить».
    # Тепер локальний прогін бере САМЕ ці типи (`--only th_post,li_post`), а
    # хмара — решту. Множини не перетинаються, тому подвоїти публікацію неможливо.
    #
    # 🔴 `tt_post` ЗВІДСИ ПРИБРАНО 11.09.2026, і цей рядок теж — він називав його ще
    # 22.09, тобто одинадцять діб підказував тип, який сюди більше не належить.
    # TikTok публікує `tiktok_publish.py` через Buffer; довідка — нижче, у гілці kind.
    ap.add_argument("--only", default="",
                    help="лише ці типи, через кому: th_post,li_post")
    ap.add_argument("--skip", default="", help="усе, крім цих типів")
    a = ap.parse_args()
    today = a.date or today_brussels()
    # 🔴 ДВІ ЧЕРГИ, А НЕ ОДНА. Рішення власника 08.10.2026: довгі горизонтальні
    # ролики — «не рілси і мають іти окремим паблішингом», чергу наповнює чат
    # Вікторії.
    #
    # Чому окремий файл, а не просто інший `kind` у спільному: `schedule.json`
    # заповнюють інструменти рілсів (`fill_queue.py`, `schedule_fill.py`), і вони
    # перебирають усе підряд. Довгі записи в тому самому файлі рано чи пізно
    # потрапили б під них — або навпаки, їх було б видно як «дірку» в охопленні
    # мереж. Різні за природою черги не змішуємо.
    #
    # Нижче вони ЗЛИВАЮТЬСЯ в один список, і це важливо: усе подальше — облік
    # опублікованого, стелі на добу, карантин — працює за `id`, а не за файлом.
    # Тому другий файл не вимагає жодної іншої правки в цьому скрипті.
    sched = load("schedule.json", [])
    sched_video = load("schedule_video.json", [])
    if sched_video:
        _ids = {e.get("id") for e in sched}
        _dup = [e["id"] for e in sched_video if e.get("id") in _ids]
        if _dup:
            # Один id у двох чергах означав би дві публікації того самого.
            raise RuntimeError(
                f"id є в обох чергах ({len(_dup)}): {', '.join(_dup[:3])} — "
                f"не публікую нічого, поки це не розведено")
        sched = sched + sched_video
        print(f"   черга 16:9: {len(sched_video)} записів зі schedule_video.json")
    posted = set(load("posted.json", {"posted": []})["posted"])
    print(f"== run_due · today={today} · dry={a.dry_run} · записей в плане={len(sched)} · уже опубликовано={len(posted)}")

    # Счётчик неудач по каждой записи. Запись, которая падает раз за разом
    # (протухший OAuth, битый файл), после MAX_ATTEMPTS уходит в карантин и
    # больше не перебирается каждый прогон. Живой случай 2026-07-28: четыре
    # yt_short копились с 25 июля, падали на 400 и молча тянулись в каждый запуск.
    fails = load("failed.json", {})
    MAX_ATTEMPTS = env_int("MAX_ATTEMPTS", 5)

    # ── Суточные нормы ПО ПЛАТФОРМАМ ──────────────────────────────────────
    # Одного общего числа мало: у площадок разные пределы и разная терпимость.
    # Instagram у нас 105 постов за всё время и 1116 подписчиков — четыре-восемь
    # публикаций в сутки на таком аккаунте читаются как спам, хотя API их примет
    # (лимит Graph API — 25 за 24 часа). YouTube Shorts переносит больше: квота
    # 10000 единиц, videos.insert ~1600, то есть около 6 загрузок в сутки.
    # Facebook посередине.
    #
    # Считаем по ФАКТИЧЕСКОЙ дате публикации, а не по дате из плана: id записи
    # содержит дату расписания, и при сливе долга за 12 дней все они «июльские».
    # Поэтому ведём отдельный журнал posted_at.json.
    # 🔴 Норми — зона чату Юрія: це прогрів акаунтів і ризик блокування, а не формат.
    # Нові мережі свідомо стоять НИЖЧЕ за старі: акаунт, який раніше нічого не публікував,
    # а зʼявився з чотирма постами на добу, читається як бот. Threads і LinkedIn стартують
    # з 1 на добу, і межа піднімається руками після тижня спостереження.
    # 🔴 СТЕЛІ ЗНИЖЕНІ 08.09.2026 за рішенням власника: «треба зменшити постінг, ми вже
    # нормально розгребли чергу». Було 9 постів на добу разом, стало 5.
    #
    # Чому саме такі числа, а не «менше навмання»:
    #   instagram 2 → 1  щодня, але один. Два на добу з однієї теки виглядають як
    #                    конвеєр; один тримає присутність і не читається як бот.
    #   youtube   4 → 2  Shorts люблять частоту, тому не 1. Але 4 на добу зʼїдали запас
    #                    за 12 діб — це найшвидший витік контенту з усіх мереж.
    #   facebook  3 → 1  органічний показ у FB низький незалежно від частоти; три пости
    #                    на добу там не дають утричі більше, а контент витрачають.
    #   threads       1  темп задає розклад (3 на тиждень), стеля лишається запобіжником
    #   linkedin      1  сторінка компанії втрачає показ при щоденному постингу
    #   tiktok        1  заявка ще на розгляді
    #
    # Стеля — це ЗАПОБІЖНИК, а не план. План задають дати в `schedule.json`; стеля не
    # дає прогону висипати чергу за раз, якщо дати збились. Тому знижувати стелю без
    # переставляння дат безглуздо: черга просто поїде з відставанням.
    # Стеля НА ОДИН пост вище темпу: пропущена доба (Mac спав, токен моргнув) наздожене
    # себе наступного дня й не поїде відставанням на місяці. Вище не ставимо — інакше
    # прогін висипле чергу пачкою, а пачка з однієї теки читається як бот.
    # 🔴 INSTAGRAM 2 → 1, І ТЕМП 7/тиждень → 3/тиждень. Рішення власника 23.09.2026
    # «зроби це», за заміром 22.09: охоплення 42 людини з 1103 підписників (3,9%),
    # вісім постів поспіль без реакцій, підписників меншає 1110 → 1103 за 10 діб.
    # Серед тих, хто ПОБАЧИВ, реагують 13–17% — утричі краще за норму. Отже ні зміст,
    # ні формат не винні (carousel 45, reels 41 — однаково), зламаний розподіл.
    # 🔴 Механізм, через який темп шкодить: кожен пост без реакції каже платформі, що
    # контент нецікавий цій аудиторії, і наступному показу дають меншу групу. Тобто
    # нарощувати темп на такому акаунті — гасити охоплення, а не розганяти.
    # Дати в schedule.json переставлені на Пн/Ср/Пт; стеля 1 лишається запобіжником,
    # щоб пропущена доба не поїхала пачкою. Запас контенту виріс 10.12 → 24.03.
    DAILY = {"instagram": env_int("DAILY_IG", 1),
             # 🔴 2 → 3, піднято 08.10.2026 на запит власника «не блокувати розвиток
             # каналу». Межа тут БУЛА НАША, не YouTube, і через неї довгий ролик
             # 16:9 не вийшов у день, коли стелю вибрали два Shorts.
             #
             # Справжня межа YouTube — добова квота API, 10 000 одиниць;
             # `videos.insert` коштує 1600, тобто стеля 6 вивантажень. З нашим
             # іншим рухом (плейлист, відповіді на коментарі, читання) виходить:
             # 3 ролики = 56% квоти, 4 = 72%, 5 = 88%, 6 уже не влізає.
             #
             # Що 4 на добу безпечно — не припущення: з 01 по 08.09.2026 ми вісім
             # діб поспіль вивантажували по 4, і в логах немає жодного
             # quotaExceeded за весь час. Беремо 3, бо цього досить на 1 Shorts +
             # 1 довгий + запас, і лишається місце на повтор невдалого
             # вивантаження (повтор теж коштує 1600).
             #
             # Вище 3 піднімати сенсу поки немає з іншої причини: `MAX_YT_PER_RUN`
             # = 1 на прогін, а прогонів за добу 3,7 у середньому (мінімум 2 —
             # ноутбук спить). Тобто вузьке місце не стеля, а кількість прогонів і
             # запас контенту: черги Shorts вистачає на 18 діб.
             # 🔴 Сторіс: 2 на добу, ранок і вечір (рішення Вікторії 03.12.2026).
             # Окрема стеля — див. PLATFORM; розведення в часі — поле `slot` у записі.
             "instagram_story": env_int("DAILY_IGS", 2),
             "youtube":   env_int("DAILY_YT", 3),
             "facebook":  env_int("DAILY_FB", 2),
             # 🔴 Стеля 1 → 2 за рішенням Вікторії 02.10.2026, дослівно: «а що
             # страшного випустити 2 пости в 1 день, це ж нічого не зламає?».
             # Перевірено, перш ніж міняти: одиниця тут була НАШИМ обережним
             # значенням за замовчуванням, а не межею Threads — у LIMITS для
             # threads стоїть лише тривалість (1–300 с), жодного обмеження на
             # кількість постів на добу там немає. Запобіжник від «пропущена доба
             # поїхала пачкою» лишається на місці: це MAX_PER_RUN=2, а не ця стеля.
             "threads":   env_int("DAILY_TH", 2),
             # 🔴 Стеля 1 → 2 за рішенням власника 09.09.2026: «робимо кожен день по
             # посту а то і по два якщо що бо в нас багато матеріалів».
             #
             # Що це скасовує, щоб було видно: тут стояла 1 із приміткою «сторінка
             # компанії втрачає показ при щоденному постингу». Власник вирішив інакше,
             # і це його рішення — я лишаю примітку, а не свою оцінку.
             #
             # 🔴 І головне: стеля тут НЕ вузьке місце. Заміряно того ж дня — у git 318
             # тек із матеріалом, але `caption_li.txt` є лише в 9. Тобто підняти стелю
             # без підписів під LinkedIn не дасть нічого: черга просто впирається в
             # відсутність тексту, а не в ліміт.
             "linkedin":  env_int("DAILY_LI", 2),
             # 🔴 TIKTOK НА ПАУЗІ: стеля 0, а не 1. Рішення власника, дослівно: «нам для
               # ТікТок не треба поки бо він заблокований», і «Чекаємо» про вердикт
               # застосунку (подано 04.09.2026).
               #
               # Нуль — це той самий спосіб паузи, що вже вживається для цілі `alertmail`:
               # не видалення, а нуль, який легко повернути. І це ОДИН ВЛАСНИК ФАКТА
               # «мережа на паузі»: тривога про запас контенту читає ту саму стелю, а не
               # тримає власний список винятків.
               #
               # Без цього запас TikTok дорівнював нулю назавжди, і тривога «Контент
               # закінчується» горіла ВІЧНО на мережі, у яку ми навмисно не постимо —
               # рівно та фальшива тривога, через яку червоне перестають читати.
               # 🔴 З 0 НА 1 — 10.09.2026, ПІСЛЯ ДОВЕДЕНОГО ЖИВОГО ПРОГОНУ.
               # Було 0 навмисно: застосунок стояв на розгляді, і публікувати було нічим.
               # Тепер: схвалено 10.09 09:01, продакшн-токен отримано, тестова чернетка
               # доїхала до інбоксу `utd_ecommerce` за 17 секунд (publish_id
               # v_inbox_file~v2.768383855…). Один на добу — рішення власника, і воно
               # обґрунтоване: TikTok жорсткіший за решту мереж до однотипних
               # завантажень, а їхнє власне обмеження «5 користувачів за 24 години»
               # показує, наскільки уважно вони дивляться на автоматизацію.
               "tiktok":    env_int("DAILY_TT", 1)}
    # 🔴 Сторіс — ОКРЕМА платформа в обліку, а не "instagram". Стеля Instagram — 1 на добу,
    # і якби сторіс рахувалась туди ж, вона зʼїдала б місце рілса. Це різні полиці:
    # сторіс живе 24 години й не потрапляє в сітку.
    PLATFORM = {"ig_post": "instagram", "ig_reel": "instagram", "ig_story": "instagram_story",
                "yt_short": "youtube", "yt_video": "youtube", "fb_post": "facebook",
                "th_post": "threads", "li_post": "linkedin", "tt_post": "tiktok"}

    at_path = os.path.join(HERE, "posted_at.json")
    posted_at = load("posted_at.json", {})
    pub_path = os.path.join(HERE, "published_ids.json")
    published = load("published_ids.json", {})
    used = {k: 0 for k in DAILY}
    for pid, day in posted_at.items():
        if day != today:
            continue
        kind = next((e["kind"] for e in sched if e["id"] == pid), None)
        plat = PLATFORM.get(kind)
        if plat:
            used[plat] += 1
    print(f"   сегодня уже опубликовано: " +
          ", ".join(f"{k} {used[k]}/{DAILY[k]}" for k in DAILY))

    # Норма на один прогон. Без неё накопившаяся очередь выкладывается целиком:
    # на 2026-08-31 просрочено 98 записей с 25 июля, и включение флоу без лимита
    # означало бы 98 публикаций подряд — верный способ получить блокировку.
    # Прогонов 4 в сутки, поэтому 2 за прогон = до 8 в сутки.
    MAX_PER_RUN = env_int("MAX_PER_RUN", 2)
    # YouTube: квота 10000 единиц в сутки, videos.insert стоит ~1600, то есть
    # около 6 загрузок. Держим 1 за прогон = максимум 4 в сутки, с запасом.
    MAX_YT_PER_RUN = env_int("MAX_YT_PER_RUN", 1)

    # Очередь сливаем ПО ДАТЕ, от самых старых. Порядок в schedule.json не
    # гарантирован, а долг должен уходить хронологически, иначе июльские записи
    # будут вечно ждать за августовскими.
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    skip = {x.strip() for x in a.skip.split(",") if x.strip()}
    queue = sorted((e for e in sched if e["date"] <= today and e["id"] not in posted
                    and (not only or e["kind"] in only)
                    and e["kind"] not in skip),
                   key=lambda e: (e["date"], e["id"]))
    if only or skip:
        print(f"   фільтр типів: only={sorted(only) or '—'} skip={sorted(skip) or '—'} "
              f"→ у черзі {len(queue)}")

    did, failed_now, quarantined = [], [], []
    done_run, done_yt, tried = 0, 0, 0
    skipped_by_cap = skipped_by_day = skipped_unsupported = 0
    skipped_by_slot = 0
    for e in queue:
        if fails.get(e["id"], 0) >= MAX_ATTEMPTS:
            quarantined.append(e["id"])
            continue
        # 🔴 Норма считает ПОПЫТКИ, а не успехи. Иначе прогон, в котором всё падает
        # (сломанные креды, пропавший файл), проходит всю очередь целиком и жжёт
        # счётчики попыток на всех записях сразу — пять таких прогонов, и вся
        # очередь уходит в карантин. Найдено тестом 31.08.2026, где из-за
        # отсутствия media/ упали все 98 записей за один прогон.
        # 🔴 СЛОТ «ранок / вечір» (додано 03.12.2026, рішення Вікторії: сторіс 2 рази на
        # день, зранку й увечері). Поле `slot` необовʼязкове: запис без нього поводиться
        # як і раніше. Межі взято з реального розкладу запусків launchd (09:10, 12:10,
        # 15:10, 18:10, 21:10 за Києвом = 08:10…20:10 за Брюсселем): у кожне вікно
        # потрапляють ДВА прогони, тож одне падіння не з'їдає слот.
        # Перевірка стоїть ДО норми прогону: запис не свого вікна не палить спробу.
        slot = e.get("slot")
        if slot and not a.date:
            hr = _brussels_hour()
            if (slot == "am" and hr >= 12) or (slot == "pm" and hr < 17):
                skipped_by_slot += 1
                continue
        if tried >= MAX_PER_RUN:
            skipped_by_cap += 1
            continue
        if e["kind"] in ("yt_short", "yt_video") and done_yt >= MAX_YT_PER_RUN:
            skipped_by_cap += 1
            continue
        plat = PLATFORM.get(e["kind"])
        if plat and used[plat] >= DAILY[plat]:
            skipped_by_day += 1
            continue
        tried += 1
        print(f"\n--- ДЕЛАЮ {e['id']} ({e['kind']}, дата {e['date']}) ---")
        kind = e["kind"]
        try:
            # 🔴 `plat_id` існує тому, що айді, який вертає платформа, раніше ЛИШЕ
            # друкувався в лог і викидався. Наслідок заміряно 03.09.2026: коли знадобилось
            # дописати розкриття про ШІ до опублікованих постів, айді довелось відновлювати
            # з липневих логів Actions — а вони живуть 90 днів. Тобто через три місяці
            # опублікований пост стає недосяжним для API назавжди: ні caption поправити,
            # ні метрики зняти, ні зняти з публікації.
            # `posted.json` зберігав наш ВНУТРІШНІЙ айді (`2026-07-15_ig_post01`), яким
            # платформа не адресується. Це різні речі, і одне не заміняє інше.
            plat_id = None
            # 🔴 РОЗГАЛУЖЕННЯ ЗА НАЯВНІСТЮ ПОЛЯ, а не новий тип. Дозвіл власника
            # 04.09.2026 на відео в стрічку, пропозиція чату Вікторії. Запис із `video`
            # публікується як відео, запис із `folder` — як раніше, каруселлю. Черга
            # лишається сумісною: жоден наявний запис не змінює поведінку.
            vid = os.path.join(HERE, e["video"]) if e.get("video") else None
            if kind == "ig_post" and vid:
                cap = _caption(HERE, e, "caption_ig.txt", "caption.txt")
                if not V.say(vid, "instagram", cap):
                    raise RuntimeError("відео не пройшло перевірку для Instagram")
                # share_to_feed=True — щоб пост був і в рілсах, і в сітці профілю
                plat_id = M.ig_reel(vid, cap, a.dry_run, share_to_feed=True)
            elif kind == "ig_post":
                folder = os.path.join(HERE, e["folder"])
                slides = sorted(glob.glob(f"{folder}/slide_*.jpg")) or sorted(glob.glob(f"{folder}/slide_*.png"))
                # 🔴 ЧИТАЛО СПІЛЬНИЙ ПІДПИС В ОБХІД `_caption`, виправлено 12.10.2026.
                # Гілка з відео поруч уже брала `caption_ig.txt`, а ця — ні. Наслідок
                # був би тихий і повний: 12.10 згенеровано 40 підписів під Instagram із
                # виправленими хештегами, і каруселі (19 із 30 публікацій за місяць)
                # не взяли б жодного. Правка хештегів лишилась би косметикою, а я б
                # рапортував про неї як про зроблену.
                cap = _caption(HERE, e, "caption_ig.txt", "caption.txt")
                if len(slides) > 1: plat_id = M.ig_carousel(slides, cap, a.dry_run)
                else: plat_id = M.ig_single(slides[0], cap, a.dry_run)
            elif kind == "ig_reel":
                # 🔴 Те саме, що й у каруселі: читало файл із запису навпростець і
                # мережевого варіанта не бачило взагалі.
                cap = _caption(HERE, e, "caption_ig.txt", "caption.txt")
                plat_id = M.ig_reel(os.path.join(HERE, e["video"]), cap, a.dry_run,
                                    share_to_feed=bool(e.get("share_to_feed")))
            elif kind == "ig_story":
                # Без підпису: у сторіс через API його немає. Перевірка відео — під
                # стелю сторіс (60 с), а не рілса (900 с).
                if not V.say(vid, "instagram_story"):
                    raise RuntimeError("відео не пройшло перевірку для сторіс Instagram")
                plat_id = M.ig_story(vid, a.dry_run)
            elif kind == "yt_short":
                m = json.load(open(os.path.join(HERE, e["meta_file"])))
                import utm
                m["description"] = utm.tag(m["description"], "youtube", e.get("id", ""))
                plat_id = M.yt_short(os.path.join(HERE, e["video"]), m["title"], m["description"], a.dry_run)
            elif kind == "yt_video":
                # 🔴 Горизонтальний ролик без обмеження 60 с. Доданий 08.10.2026 на
                # потребу власника: чат Вікторії готує довгі 16:9, і публікувати їх
                # має система, а не людина.
                #
                # Публікатор ТОЙ САМИЙ — Shorts не вимагають окремого виклику API,
                # YouTube визначає їх сам за вертикаллю й тривалістю. Різниця живе
                # лише в перевірці, і перевірка тут ОБОВʼЯЗКОВА: без неї вертикальний
                # файл поїхав би як довге відео, і навпаки, без жодної помилки.
                m = json.load(open(os.path.join(HERE, e["meta_file"])))
                import utm
                m["description"] = utm.tag(m["description"], "youtube", e.get("id", ""))
                if not V.say(os.path.join(HERE, e["video"]), "youtube_long",
                             m.get("description", "")):
                    raise RuntimeError("відео не пройшло перевірку youtube_long")
                plat_id = M.yt_video(os.path.join(HERE, e["video"]),
                                     m["title"], m["description"], a.dry_run)
            elif kind == "fb_post" and vid:
                cap = _caption(HERE, e, "caption_fb.txt", "caption.txt")
                if not V.say(vid, "facebook", cap):
                    raise RuntimeError("відео не пройшло перевірку для Facebook")
                plat_id = M.fb_video(vid, cap, a.dry_run)
            elif kind == "fb_post":
                folder = os.path.join(HERE, e["folder"])
                cover = (sorted(glob.glob(f"{folder}/slide_*.jpg")) or sorted(glob.glob(f"{folder}/slide_*.png")))[0]
                import utm
                cap = utm.tag(open(f"{folder}/caption_fb.txt").read().strip(), "facebook", e.get("id", ""))
                plat_id = M.fb_photo(cover, cap, None, a.dry_run)
            # ── Три нові мережі (дозвіл власника 04.09.2026) ──────────────────
            # 🔴 ЛИШЕ ЛОКАЛЬНО, і це не технічне обмеження, а правило власника:
            # «НІКОЛИ НЕ ВИКОРИСТОВУЄМО ПУБЛІЧНІ РЕПОЗИТОРІЇ ДЛЯ СЕКРЕТНИХ І ЧУТЛИВИХ
            # І ПРИВАТНИХ ДАНИХ». Заміряно 04.09.2026: `utd-autopost` має
            # `private=false`, тобто ПУБЛІЧНИЙ. Токени Threads, LinkedIn і TikTok у
            # секрети такого репозиторію я не кладу.
            #
            # Локальний прогін бере їх із `~/.config/utd/*.json`, і основний тригер
            # постингу вже локальний (launchd `team.utdweb.autopost`), а хмара — резерв.
            # Тому в хмарі ці типи ПРОПУСКАЮТЬСЯ ЯВНО, з причиною в лозі: тихий пропуск
            # виглядав би як «нічого не було в черзі».
            elif kind in ("th_post", "li_post", "tt_post") and os.environ.get("GITHUB_ACTIONS"):
                print(f"  ⏸ {kind} у хмарі не публікується: токен мережі не їде в секрети "
                      f"ПУБЛІЧНОГО репозиторію. Цей запис вийде локальним прогоном.")
                skipped_by_cap += 1
                tried -= 1        # це не спроба, тому не палимо лічильник карантину
                continue
            elif kind == "th_post":
                cap = _caption(HERE, e, "caption_th.txt", "caption.txt")
                if vid and not V.say(vid, "threads", cap):
                    raise RuntimeError("відео не пройшло перевірку для Threads")
                # Threads тягне медіа за URL, тому файл спершу на ефемерний хостинг
                url = sha = None
                if vid:
                    url, sha = M.gh_upload(vid, f"q/{int(datetime.datetime.now().timestamp())}_th.mp4")
                try:
                    plat_id = S.th_publish(cap, a.dry_run, video_url=url)
                finally:
                    if sha: M.gh_delete(url.split("/main/")[-1], sha)
            elif kind == "li_post":
                cap = _caption(HERE, e, "caption_li.txt", "caption.txt")
                if vid and not V.say(vid, "linkedin", cap):
                    raise RuntimeError("відео не пройшло перевірку для LinkedIn")
                img = None
                if not vid and e.get("folder"):
                    folder = os.path.join(HERE, e["folder"])
                    img = (sorted(glob.glob(f"{folder}/slide_*.jpg"))
                           or sorted(glob.glob(f"{folder}/slide_*.png")))[0]
                plat_id = S.li_publish(cap, a.dry_run, video_path=vid, image_path=img)
            elif kind == "tt_post":
                # 🔴 ЦЕЙ ПУБЛІКАТОР TikTok БІЛЬШЕ НЕ ВЕДЕ. Закрито 22.09.2026.
                #
                # З 10.09.2026 TikTok публікує `tiktok_publish.py` через Buffer —
                # маршрут без тапів, доведений живим публічним постом. Прямий клієнт
                # лишається неаудованим і віддав би SELF_ONLY: зелений статус,
                # справжній publish_id і нуль глядачів.
                #
                # Гілка тут була жива й досяжна: `--only` за замовчуванням порожній, а
                # умова відбору `not only or kind in only` при порожньому `--only`
                # пропускає ВСІ типи. Тобто голий `python3 run_due.py` пішов би старим
                # маршрутом. Це не гіпотеза: у ніч на 11.09.2026 локальний прогін уже
                # переписав `posted.json` зі своєї памʼяті, затер позначку про
                # опублікований reel01 — і старий маршрут спробував би видати те саме
                # відео вдруге, на публічний профіль бренду.
                #
                # `autopost_local.sh` передає `--only th_post,li_post`, тож штатний шлях
                # був безпечний. Але безпека, яка тримається на аргументі виклику,
                # ламається першим викликом без аргументу. Тому відмова тут, у коді.
                print("  ⏸ tt_post цим публікатором не публікується з 10.09.2026: "
                      "TikTok іде через Buffer (`tiktok_publish.py --fill`). "
                      "Запис уже стоїть у черзі Buffer або стане туди за 3 доби до дати.")
                skipped_by_cap += 1
                tried -= 1        # це не спроба, тому не палимо лічильник карантину
                continue
            elif kind in ("pin_post", "x_post"):
                # Явний пропуск, що НЕ палить tried. Заведено 16.09.2026, бо до того
                # ці записи мовчки падали в «неизвестный kind»: ЗЇДАЛИ tried-бюджет
                # прогону (вигаданий провал блокував РЕАЛЬНИЙ контент цього ж
                # прогону — видно з логу 16.09, де 3 pin_post зʼїли весь MAX_PER_RUN
                # і відклали 4 постовних записи) і зникали з schedule.json, коли
                # зовнішній розклад переносив прострочене на нову дату — назавжди,
                # без жодного сліду в failed.json.
                #
                # 🔴 ТЕКСТ ВИПРАВЛЕНО 04.10.2026 — ПОПЕРЕДНІЙ БУВ НЕПРАВДОЮ.
                #
                # Тут стояло «постера для цієї мережі ще нема — ні коду, ні токена»
                # з заміру 16.09. Це перестало бути правдою 11.09→вересень:
                # публікатор Є — `~/utd-runner/scripts/xpin_publish.py` через Buffer,
                # власник підключив обидва канали, і обидві мережі публікують щодня
                # (CONTENT-STATE.md: pinterest 🟢 само, x 🟢 само).
                #
                # Ціна старого тексту була не косметична. На нього спирався
                # `post_selftest.py` і друкував «🔴 НЕ ПУБЛІКУВАТИ» постійно; і чат
                # Вікторії через нього спершу ВІДМОВИВ власниці в публікації на ці
                # дві мережі. Застаріле твердження в коментарі працює так само, як
                # у документації: ніхто його не спростовує, бо нікому не спадає
                # перевіряти те, що написано поруч із кодом.
                print(f"  ⏸ {kind} цим публікатором не публікується: мережа йде "
                      f"через Buffer (`~/utd-runner/scripts/xpin_publish.py`). "
                      f"Запис обслуговується там, а не тут.")
                skipped_unsupported += 1
                tried -= 1
                continue
            else:
                print("  ! неизвестный kind:", kind); continue
        except Exception as ex:
            n = fails.get(e["id"], 0) + 1
            fails[e["id"]] = n
            failed_now.append((e["id"], kind, str(ex)[:300]))
            left = MAX_ATTEMPTS - n
            tail = (f"попытка {n}/{MAX_ATTEMPTS}, осталось {left}" if left > 0
                    else f"попытка {n}/{MAX_ATTEMPTS} — УХОДИТ В КАРАНТИН, чинить руками")
            print(f"  ❌ ОШИБКА на {e['id']}: {ex}  — {tail}")
            continue
        if not a.dry_run:
            did.append(e["id"])
            done_run += 1
            if e["kind"] in ("yt_short", "yt_video"):
                done_yt += 1
            plat = PLATFORM.get(e["kind"])
            if plat:
                used[plat] += 1
            posted_at[e["id"]] = today
            json.dump(posted_at, open(at_path, "w"), ensure_ascii=False, indent=1)
            # 🔴 Реєстр айді платформи. Пишеться ОДРАЗУ після кожної публікації, а не в
            # кінці прогону: якщо крок упаде на наступному пості, айді вже опублікованого
            # мусить бути на диску. Записуємо навіть коли `plat_id` порожній — тоді видно,
            # що публікація була, а айді не повернувся, і це окремий сигнал.
            published[e["id"]] = {
                "platform": PLATFORM.get(e["kind"]) or e["kind"],
                "kind": e["kind"],
                "platform_id": plat_id,
                "date": today,
                "url": _post_url(e["kind"], plat_id),
            }
            json.dump(published, open(pub_path, "w"), ensure_ascii=False, indent=1)
            if not plat_id:
                print(f"  🟡 {e['id']}: опубліковано, але айді платформи не повернувся")
            fails.pop(e["id"], None)      # успех обнуляет счётчик

    if did and not a.dry_run:
        p = load("posted.json", {"posted": []}); p["posted"] += did
        json.dump(p, open(os.path.join(HERE, "posted.json"), "w"), indent=2)
        print(f"\n== отмечено опубликованным: {did}")
    if not a.dry_run:
        json.dump(fails, open(os.path.join(HERE, "failed.json"), "w"), indent=2)

    if quarantined:
        print(f"\n⛔ В КАРАНТИНЕ (превышен лимит попыток, нужен ручной разбор): {quarantined}")
    if failed_now:
        print(f"\n❌ УПАЛО в этом прогоне: {len(failed_now)}")
        for pid, kind, err in failed_now:
            print(f"   · {pid} [{kind}] — {err}")

    if skipped_by_day:
        print(f"\n📅 отложено СУТОЧНОЙ нормой площадки: {skipped_by_day} " +
              "(" + ", ".join(f"{k} {used[k]}/{DAILY[k]}" for k in DAILY) + ")")
    if skipped_by_slot:
        print(f"\n⏸ чекають свого слоту (ранок/вечір): {skipped_by_slot}")
    if skipped_by_cap:
        print(f"\n⏸ отложено нормой на этот прогон: {skipped_by_cap} "
              f"(MAX_PER_RUN={MAX_PER_RUN}, MAX_YT_PER_RUN={MAX_YT_PER_RUN})")
    if skipped_unsupported:
        print(f"\n⏸ обслуговується іншим публікатором: {skipped_unsupported} "
              f"— pin_post/x_post через Buffer (~/utd-runner/scripts/xpin_publish.py)")
    print(f"== done · опубликовано {len(did)} · упало {len(failed_now)} · "
          f"в карантине {len(quarantined)} · отложено {skipped_by_cap} · "
          f"в іншого публікатора {skipped_unsupported}")

    # Зелёный прогон при нулевых публикациях и непустой очереди — это ложь,
    # из-за которой простой YouTube-постинга не замечали четверо суток.
    # Пусть Actions краснеет: сбой должен быть виден в списке запусков.
    if failed_now or quarantined:
        # ВАЖНО: шаг воркфлоу «git add posted.json && commit» после ненулевого
        # выхода не выполнится (шаги пропускаются на упавшем job'е), а раннер
        # эфемерный — счётчик попыток обнулился бы каждый прогон и карантин
        # никогда бы не сработал. Поэтому состояние коммитим сами, до выхода.
        _persist_state_in_ci()
        raise SystemExit(1)


def _persist_state_in_ci():
    """Закоммитить posted.json/failed.json из самого скрипта (только в Actions)."""
    if not os.environ.get("GITHUB_ACTIONS"):
        return
    import subprocess
    def git(*args):
        return subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True)
    git("config", "user.name", "utd-autopost")
    git("config", "user.email", "actions@users.noreply.github.com")
    # 🔴 published_ids.json тут обов'язково: без коміту реєстр житиме лише у файловій
    # системі раннера Actions, яка зникає разом із прогоном — тобто айді знову губились би.
    git("add", "posted.json", "posted_at.json", "failed.json", "published_ids.json")
    if not git("diff", "--cached", "--quiet").returncode:
        print("[state] нечего коммитить")
        return
    git("commit", "-m", "autopost state (failures)")
    # Пуш без перебазирования отвергается каждый раз, когда main ушёл вперёд
    # (соседний прогон, коммит стейта прошлого запуска, ручная правка), а тогда
    # счётчик попыток в failed.json не сохраняется и карантин не срабатывает
    # никогда: именно так пять записей yt_short четверо суток печатали
    # «попытка 5/5 — уходит в карантин» и оставались в очереди.
    for attempt in range(1, 4):
        r = git("push")
        if r.returncode == 0:
            print("[state] состояние сохранено")
            return
        if attempt == 3:
            break
        git("fetch", "origin", "main")
        rb = git("rebase", "origin/main")
        if rb.returncode != 0:
            git("rebase", "--abort")
            print(f"[state] rebase не прошёл: {rb.stderr.strip()[:160]}")
            break
        print(f"[state] push отвергнут, перебазировался на origin/main, попытка {attempt + 1} из 3")
    print(f"[state] push не прошёл: {r.stderr.strip()[:160]}")

if __name__ == "__main__":
    main()
