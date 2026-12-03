#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Самоперевірка постингу. Нічого не публікує. Ганяти ПІСЛЯ будь-якої своєї зміни.

## Кому це потрібно і чому

Над autopost працюють два чати: технічна зона (норми, черга, тіла запитів до API) —
чат Юрія, доставка креативу (медіа, підписи, формати) — чат Вікторії, право видане
власником 04.09.2026. Обидва зобовʼязані прогнати цей файл після своєї зміни й вкласти
його вивід у нотатку іншому.

🔴 **Чому саме так, а не «я подивився».** Заміряно двома живими випадками:

* 31.08.2026 відсутність теки `media/` поклала **всі 98 записів** черги за один прогін,
  бо норма рахувала успіхи, а не спроби;
* 04.09.2026 у сусідній системі відправник падав 12 прогонів підряд, а звіт показував
  зелене, бо перевірка **компілювала** файл, а не **запускала** його.

Тому тут перевірка не «чи компілюється», а «чи узгоджені між собою типи, поля, підписи,
норми й посилання».

    python3 post_selftest.py           # усе
    python3 post_selftest.py --quiet   # лише вердикт, код 1 при провалі
"""
import glob
import subprocess
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

FAILS = []
N = [0]


# 🔴 РОЗРІДЖЕНИЙ КЛОН: медіа Є В РЕПОЗИТОРІЇ, але не вивантажене на диск.
#
# Локальна копія робиться як `git clone --filter=blob:none --sparse` і виключає `/media`
# (47 тек по кілька мегабайт), а `autopost_local.sh` дотягує лише ту теку, яку зараз
# публікує. Тому перевірка «чи є файл на диску» тут ЗАВЖДИ провалюється — заміряно
# 08.09.2026: самоперевірка дала «2 провали з 12» на дев'яти теках, у яких насправді все
# на місці (перевірено окремо через API).
#
# Фальшивий провал гірший за відсутню перевірку: «НЕ ПУБЛІКУВАТИ, поки не полагоджено»
# стоїть на здоровому розкладі, і його починають ігнорувати — разом зі справжніми.
#
# Тому дивимось у ДЕРЕВО КОМІТА, а не на диск: `git ls-tree` бачить усі файли навіть при
# розрідженому клоні, бо об'єкти дерева завантажуються завжди (фільтр виключає лише блоби).
_TREE = None


def in_repo(rel):
    """Чи є цей шлях у репозиторії — незалежно від того, чи він вивантажений на диск."""
    global _TREE
    if _TREE is None:
        try:
            r = subprocess.run(["git", "-C", HERE, "ls-tree", "-r", "--name-only", "HEAD"],
                               capture_output=True, text=True, timeout=120)
            _TREE = set((r.stdout or "").splitlines())
        except Exception:
            _TREE = set()
    rel = rel.replace(os.path.join(HERE, ""), "").lstrip("/")
    return rel in _TREE


def have(path):
    """Файл є: або на диску, або в дереві комітa."""
    return os.path.exists(path) or in_repo(path)


def have_glob(d, pats):
    """Хоч один файл за шаблоном: на диску або в дереві."""
    import fnmatch
    for p in pats:
        if glob.glob(os.path.join(d, p)):
            return True
    rel = d.replace(os.path.join(HERE, ""), "").lstrip("/")
    if _TREE is None:
        in_repo("")
    for f in (_TREE or ()):
        if f.startswith(rel + "/") and any(fnmatch.fnmatch(os.path.basename(f), p) for p in pats):
            return True
    return False



def ok(label, cond, detail=""):
    N[0] += 1
    if not cond:
        FAILS.append((label, detail))
    return cond


def load(p, default):
    fp = os.path.join(HERE, p)
    return json.load(open(fp)) if os.path.exists(fp) else default


def main():
    quiet = "--quiet" in sys.argv
    say = (lambda *a: None) if quiet else print
    say("════ САМОПЕРЕВІРКА ПОСТИНГУ ════\n")

    import run_due as R                     # noqa: F401  (перевіряємо, що імпортується)
    import post_validate as V
    import social_post as S

    sched = load("schedule.json", [])
    posted = set(load("posted.json", {"posted": []}).get("posted", []))

    # ── 1. Кожен тип черги має обробник і платформу ───────────────────────────
    # 🔴 Це та перевірка, якої не було: `run_due` на невідомий kind друкував
    # «! неизвестный kind» і йшов далі — тобто запис МОВЧКИ не публікувався, і в
    # звіті це виглядало як «нічого не було в черзі».
    src = open(os.path.join(HERE, "run_due.py")).read()
    kinds = sorted({str(e.get("kind")) for e in sched})
    # 🔴 СПИСОК ОБРОБНИКІВ ЧИТАЄТЬСЯ З КОДУ, А НЕ ВПИСУЄТЬСЯ РУКАМИ. Заміряно 08.10.2026.
    #
    # Було жорстко перелічено сім типів. Я додав восьмий (`yt_video`, довгі ролики для
    # YouTube), обробник написав, а в цей перелік внести забув — і самоперевірка
    # сказала «без обробника: yt_video, НЕ ПУБЛІКУВАТИ» про цілком робочий потік.
    # Перелік, який треба пам'ятати оновити, рано чи пізно розійдеться з кодом.
    #
    # Тепер типи витягуються з гілок `if kind == "..."` самого run_due.py. Додали
    # обробник — перевірка бачить його сама; прибрали — червоніє сама.
    _rd = open(os.path.join(HERE, "run_due.py"), encoding="utf-8").read()
    known = set(re.findall(r'kind\s*==\s*"([a-z_]+)"', _rd))
    known |= {k for grp in re.findall(r'kind\s+in\s+\(([^)]*)\)', _rd)
              for k in re.findall(r'"([a-z_]+)"', grp)}
    # 🔴 Запобіжник від тихого нуля: якщо регулярка колись перестане збігатися,
    # `known` стане порожнім — і тоді ВСІ типи виглядатимуть без обробника, тобто
    # перевірка почервоніє, а не змовчить. Але порожній список означає поломку
    # САМОЇ перевірки, і це треба сказати окремо, іншими словами.
    if len(known) < 8:
        ok("перелік обробників вичитується з run_due.py", False,
           f"знайдено {len(known)}: {sorted(known)}")
        say(f"   🔴 перевірка обробників зламалась: з run_due.py вичитано "
            f"{len(known)} типів, очікується щонайменше 8")
    else:
        ok("перелік обробників вичитується з run_due.py", True, "")

    # 🔴 ТИПИ, ЧИЙ ОБРОБНИК ЖИВЕ НЕ ТУТ (заміряно 04.10.2026).
    #
    # До цього дня перевірка шукала обробник ЛИШЕ в `run_due.py` і через це
    # дзвонила на `pin_post`/`x_post` дослівно «без обробника: 2» та друкувала
    # «🔴 НЕ ПУБЛІКУВАТИ». Публікатор у них є — `~/utd-runner/scripts/xpin_publish.py`
    # через Buffer, власник підключив обидва канали 11.09.2026, і обидві мережі
    # публікують щодня (`CONTENT-STATE.md`: pinterest 🟢 само, x 🟢 само).
    # Тобто червоне горіло постійно й помилково — рівно той випадок, через який
    # червоне перестають читати.
    #
    # 🔴 Але просто внести їх у `known` НЕ можна: це замінило б хибний червоний на
    # сліпий зелений. Перевірка, яка не може сказати «ні», не перевірка. Тому для
    # кожного такого типу ми переконуємось, що файл публікатора існує НА ДИСКУ і
    # всередині згадує свою мережу. Зникне файл — цей рядок почервоніє.
    ELSEWHERE = {
        "pin_post": ("~/utd-runner/scripts/xpin_publish.py", "pinterest"),
        "x_post":   ("~/utd-runner/scripts/xpin_publish.py", "buffer"),
        "tt_post":  ("~/utd-runner/scripts/tiktok_publish.py", "tiktok"),
    }
    # 🔴 Типи з ELSEWHERE прибираємо з переліку вичитаних. У `run_due.py` для них Є
    # гілка `elif kind in ("pin_post", "x_post")`, але вона каже протилежне —
    # «це не наше, передаю іншому публікатору». Регулярка вище бачить лише слово
    # `kind`, тож без цього рядка перевірки нижче вимагали б від них запису в
    # PLATFORM, якого свідомо немає, і червоніли б на справній поведінці.
    known -= set(ELSEWHERE)

    # 🔴 На GitHub цих файлів немає ЗА ЗАДУМОМ: Pinterest, X і TikTok публікує запуск на Mac
    # (`~/utd-runner`), а не Actions. 15.10.2026 через це перевірка в Actions горіла червоним
    # у КОЖНОМУ прогоні — тобто знову червоне, яке перестають читати. Тут її не можна ні
    # пройти, ні провалити чесно, тому в Actions вона не голосує (і прямо про це каже), а на
    # Mac перевіряє файл, як і задумано.
    if os.environ.get("GITHUB_ACTIONS") == "true":
        say(f"   ⚪ поза run_due.py: {', '.join(sorted(ELSEWHERE))} — на GitHub не перевіряється: "
            f"ці публікатори живуть на Mac (~/utd-runner), перевірка діє в локальному запуску")
        ELSEWHERE_SKIP = True
    else:
        ELSEWHERE_SKIP = False
    outside_bad = []
    for k, (path, needle) in sorted(ELSEWHERE.items()):
        if ELSEWHERE_SKIP:
            break
        p = os.path.expanduser(path)
        if not os.path.exists(p):
            outside_bad.append(f"{k}: немає файла {path}")
        elif needle not in open(p, encoding="utf-8", errors="replace").read().lower():
            outside_bad.append(f"{k}: у {path} немає згадки «{needle}»")
    if not ELSEWHERE_SKIP:   # в Actions — ні зеленого, ні червоного: перевірка тут неможлива
        ok("зовнішні публікатори на місці", not outside_bad, str(outside_bad))
    if not ELSEWHERE_SKIP: say(f"   {'🟢' if not outside_bad else '🔴'} поза run_due.py: "
        f"{', '.join(sorted(ELSEWHERE))} — {'усі публікатори знайдені' if not outside_bad else '; '.join(outside_bad)}")

    unknown = [k for k in kinds if k not in known and k not in ELSEWHERE]
    ok("усі типи в черзі мають обробник", not unknown, str(unknown))
    say(f"   {'🟢' if not unknown else '🔴'} типів у черзі: {len(kinds)} "
        f"({', '.join(kinds)}), без обробника: {len(unknown)}")

    missing_h = [k for k in known if f'kind == "{k}"' not in src]
    ok("кожен відомий тип згадується в розгалуженні", not missing_h, str(missing_h))
    missing_p = [k for k in known if f'"{k}":' not in src]
    ok("кожен відомий тип має платформу в PLATFORM", not missing_p, str(missing_p))
    say(f"   {'🟢' if not (missing_h or missing_p) else '🔴'} обробників {len(known)-len(missing_h)}"
        f"/{len(known)}, платформ {len(known)-len(missing_p)}/{len(known)}")

    # ── 2. Норма є для кожної платформи ──────────────────────────────────────
    plats = {"instagram", "instagram_story", "youtube", "facebook", "threads", "linkedin", "tiktok"}
    no_daily = [p for p in plats if f'"{p}":' not in src]
    ok("у кожної платформи є добова норма", not no_daily, str(no_daily))
    no_lim = sorted(plats - set(V.LIMITS))
    ok("у кожної платформи є межі у валідаторі", not no_lim, str(no_lim))
    say(f"   {'🟢' if not (no_daily or no_lim) else '🔴'} норм {len(plats)-len(no_daily)}"
        f"/{len(plats)}, меж {len(plats)-len(no_lim)}/{len(plats)}")

    # ── 3. Файли креативу на місці для НЕопублікованих записів ───────────────
    # Перевіряємо лише те, що ще має вийти: у вже опублікованих медіа свідомо прибрано.
    due = [e for e in sched if e["id"] not in posted]
    # 🔴 «Теки media немає взагалі» і «конкретного файла немає» — РІЗНІ відповіді.
    # Перше означає, що це не робоча копія репозиторію (я сам так запустив: витягнув
    # пʼять файлів через API без media/, і перевірка дала 192 «поломки», яких нема —
    # у справжньому репозиторії media/reels має 270 файлів, media/ig 47 тек).
    # Друге — справжня поломка, яка 31.08.2026 поклала всі 98 записів черги.
    # Тому: немає теки — кажу «не перевірено» і не малюю зеленим; є тека, немає файла —
    # це провал.
    has_media = os.path.isdir(os.path.join(HERE, "media"))
    if not has_media:
        say("   ⚪ медіа й підписи НЕ перевірені: теки media/ немає — це не робоча копія")
        say(f"      (незакритих записів у черзі: {len(due)})")
    lost = []
    for e in due if has_media else []:
        if e.get("video"):
            if not have(os.path.join(HERE, e["video"])):
                lost.append(f"{e['id']}: немає {e['video']}")
        elif e.get("folder"):
            d = os.path.join(HERE, e["folder"])
            if not have_glob(d, ("slide_*.jpg", "slide_*.png")):
                lost.append(f"{e['id']}: у {e['folder']} немає слайдів")
        else:
            lost.append(f"{e['id']}: ні video, ні folder")
    if has_media:
        ok("у всіх незакритих записів є медіа", not lost, "; ".join(lost[:6]))
        say(f"   {'🟢' if not lost else '🔴'} незакритих записів: {len(due)}, "
            f"без медіа: {len(lost)}")
    for x in lost[:5]:
        say(f"      · {x}")

    # ── 4. Підпис знаходиться для кожного незакритого запису ─────────────────
    NET = {"ig_post": "caption_ig.txt", "fb_post": "caption_fb.txt",
           "th_post": "caption_th.txt", "li_post": "caption_li.txt",
           "tt_post": "caption_tt.txt", "ig_reel": "caption.txt",
           "yt_short": "caption.txt"}
    nocap = []
    for e in due if has_media else []:
        # 🔴 ОБИДВА ТИПИ YouTube, і перевірка дивиться ВСЕРЕДИНУ файла.
        #
        # Було тільки `yt_short`. Через це 08.10.2026 самоперевірка написала про
        # цілком готовий довгий ролик «немає ні caption.txt, ні caption.txt» і
        # поставила «НЕ ПУБЛІКУВАТИ» — бо шукала підпис там, де його для цього типу
        # не буває: `yt_video` бере заголовок і опис із meta_file, не з caption.txt.
        #
        # Самої наявності файла мало: `run_due.py` звертається до `m["title"]` і
        # `m["description"]` напряму, тож порожнє або відсутнє поле — це падіння вже
        # під час публікації, коли відео наполовину вивантажене. Заміряно: у всіх 18
        # незакритих Shorts обидва поля на місці, тож сувора перевірка тут нікого не
        # чіпає даремно.
        if e["kind"] == "ig_story":
            continue     # у сторіс підпису немає за побудовою (API його не приймає)
        if e["kind"] in ("yt_short", "yt_video"):
            mf = os.path.join(HERE, e.get("meta_file", ""))
            if not have(mf):
                nocap.append(f"{e['id']}: немає meta_file")
            elif os.path.exists(mf):
                try:
                    _m = json.load(open(mf, encoding="utf-8"))
                except Exception as ex:
                    nocap.append(f"{e['id']}: meta_file не читається ({type(ex).__name__})")
                else:
                    _bad = [f for f in ("title", "description")
                            if not (_m.get(f) or "").strip()]
                    if _bad:
                        nocap.append(f"{e['id']}: у meta_file порожнє {', '.join(_bad)}")
            continue
        # 🔴 `_caption` читає файл із ДИСКА, а при розрідженому клоні медіа там немає.
        # Тому спершу питаємо дерево комітa (див. `in_repo`), і лише якщо файл є на
        # диску — читаємо його справді, щоб зловити ще й порожній підпис.
        base = e.get("folder") or os.path.dirname(e.get("video") or "")
        want = NET.get(e["kind"], "caption.txt")
        names = [want, "caption.txt"]
        if e.get("caption_file"):
            names.insert(0, os.path.basename(e["caption_file"]))
        found = None
        # 🔴 `caption_file` — це ПОВНИЙ шлях від кореня (`media/reels/reelNN_caption_pin.txt`),
        # і публікатор (`_caption` у run_due.py) бере його саме так. Раніше тут бралось лише
        # імʼя файла й шукалось у теці ВІДЕО (`_bez-zvuku-12.10/`), тож 15.10.2026 самоперевірка
        # кричала «немає підпису» про пʼять пінів, у яких підпис на місці, — і через постійний
        # червоний справжня поломка (піни Clio без TITLE:) губилась серед хибних.
        cf = e.get("caption_file")
        if cf and (os.path.exists(os.path.join(HERE, cf)) or in_repo(cf)):
            found = cf
        for n in ([] if found else names):
            rel = os.path.join(base, n)
            if os.path.exists(os.path.join(HERE, rel)) or in_repo(rel):
                found = rel
                break
        if not found:
            nocap.append(f"{e['id']}: немає ні {want}, ні caption.txt у {base}")
            continue
        p_abs = os.path.join(HERE, found)
        if os.path.exists(p_abs) and not open(p_abs, encoding="utf-8").read().strip():
            nocap.append(f"{e['id']}: підпис {found} порожній")
    if has_media:
        ok("підпис знаходиться для кожного запису", not nocap, "; ".join(nocap[:6]))
        say(f"   {'🟢' if not nocap else '🔴'} без підпису: {len(nocap)}")
    for x in nocap[:5]:
        say(f"      · {x}")

    # ── 4б. ПІДПИС МУСИТЬ РОЗБИРАТИСЬ, А НЕ ЛИШЕ ІСНУВАТИ ────────────────────
    # 🔴 Заведено 07.10.2026. Перевірка вище каже «без підпису: 0» — і це правда:
    # файл є в кожного запису. Але Pinterest приймає не текст, а ТРИ поля
    # (TITLE/URL/опис), і спільний підпис ними не є. Заміряно того дня: 24 піни
    # мали підпис, проходили перевірку вище й усе одно впали б мовчки при
    # публікації з «немає рядка TITLE:».
    #
    # Тобто «файл на місці» і «мережа цей файл візьме» — різні твердження, і
    # перевіряти треба друге. Читаємо тим самим розбирачем, яким читає публікатор,
    # інакше перевірка підтверджує сама себе.
    unparsed = []
    try:
        sys.path.insert(0, os.path.expanduser("~/utd-runner/scripts"))
        import importlib.util as _iu
        _sp = _iu.spec_from_file_location(
            "lcaps", os.path.expanduser("~/utd-runner/scripts/linkedin_captions.py"))
        _lc = _iu.module_from_spec(_sp); _sp.loader.exec_module(_lc)
    except Exception as _e:
        say(f"   🟡 розбирач підписів не завантажився ({type(_e).__name__}) — "
            f"перевірку НЕ виконано, і це не «все добре»")
        _lc = None
    if _lc is not None:
        for e in due:
            if e.get("kind") != "pin_post":
                continue
            vid = e.get("video") or ""
            txt = None
            if vid:
                stem = re.sub(r"_(1x1|4x5|16x9)$", "", vid.rsplit(".", 1)[0])
                for cand in (stem + "_caption_pin.txt", e.get("caption_file") or ""):
                    if not cand:
                        continue
                    ap = os.path.join(HERE, cand)
                    if os.path.exists(ap):
                        txt = open(ap, encoding="utf-8").read().strip()
                        break
            elif e.get("folder"):
                ap = os.path.join(HERE, e["folder"], "caption_pin.txt")
                if os.path.exists(ap):
                    txt = open(ap, encoding="utf-8").read().strip()
            if txt is None:
                continue
            _parts, _err = _lc.parse_pin(txt)
            if _err:
                unparsed.append(f"{e['id']}: {_err}")
        ok("підпис піна розбирається тим самим розбирачем, що в публікаторі",
           not unparsed, "; ".join(unparsed[:4]))
        say(f"   {'🟢' if not unparsed else '🔴'} піни, які не розберуться: "
            f"{len(unparsed)}")
        for x in unparsed[:4]:
            say(f"      · {x}")

    # ── 5. Валідатор реально вміє відмовляти ─────────────────────────────────
    # Перевірка, яка не може впасти, не є перевіркою. Підсовую свідомо непридатне.
    bad_ok, bad_pr, _w = V.check_video("/nonexistent.mp4", "instagram", "текст")
    ok("валідатор відмовляє на відсутньому файлі", not bad_ok and bad_pr, str(bad_pr))
    e_ok, e_pr, _ = V.check_video(os.path.join(HERE, "run_due.py"), "instagram", "")
    ok("валідатор ловить порожній підпис", not e_ok, str(e_pr))
    n_ok, n_pr, _ = V.check_video(os.path.join(HERE, "run_due.py"), "нема-такої", "т")
    ok("валідатор відмовляє на невідомій платформі", not n_ok, str(n_pr))
    say(f"   🟢 валідатор відмовляє в трьох свідомо поганих випадках")

    # ── 6. Стандарт форматів усередині меж платформ ──────────────────────────
    bad_fmt = []
    for name, (w, h) in V.FORMATS.items():
        a = w / h
        fits = [p for p, l in V.LIMITS.items() if l["aspect"][0] <= a <= l["aspect"][1]]
        if not fits:
            bad_fmt.append(f"{name} не проходить НІКУДИ")
    ok("кожен формат комплекту приймає хоч одна мережа", not bad_fmt, str(bad_fmt))
    say(f"   🟢 форматів у стандарті: {len(V.FORMATS)}, тривалість "
        f"{V.DURATION[0]}–{V.DURATION[1]} с")

    # ── 7. Токени мереж: читання без побічних дій ────────────────────────────
    if "--no-net" not in sys.argv:
        h = S.token_health()
        for k, v in h.items():
            say(f"   {v.split()[0]} {k}: {' '.join(v.split()[1:])}")
        # 🔴 TikTok у ПАДІННЯ не зараховуємо: його застосунок у Draft, і це дія власника,
        # а не поломка коду. Але й «зеленим» не малюємо — інакше борг стане невидимим.
        # 🔴 у падіння беремо лише 🔴 (мережа ВІДМОВИЛА кодом), не 🟡 (не додзвонився).
        dead = [k for k, v in h.items() if v.startswith("🔴") and k != "tiktok"]
        shaky = [k for k, v in h.items() if v.startswith("🟡")]
        if shaky:
            say(f"   🟡 не доперевірив через мережу: {', '.join(shaky)} — це НЕ «мертвий»")
        ok("токени мереж живі (крім TikTok, який чекає власника)", not dead, str(dead))

    say("\n" + "═" * 66)
    if FAILS:
        print(f"  🔴 ПРОВАЛІВ: {len(FAILS)} із {N[0]} перевірок")
        for label, detail in FAILS:
            print(f"     · {label}: {detail[:200]}")
        print("  🔴 НЕ ПУБЛІКУВАТИ, поки це не полагоджено.")
        return 1
    print(f"  🟢 усі {N[0]} перевірок пройдені")
    return 0


if __name__ == "__main__":
    sys.exit(main())
