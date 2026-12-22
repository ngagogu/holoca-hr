#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ホロカ ハイレア ビューア / hololive OCG High-Rarity Viewer
hololive OFFICIAL CARD GAME 公式カードリスト（日本語版・英語版）のページソースから、
選んだ収録弾のハイレア（SEC / OUR / UR / HR / SY / SR / S）とプロモ（P）を抜き出して一覧表示するアプリです。
画面の言語（日本語 / English）と、カードの版（日本語版 / 英語版）を切り替えられます。
PC で起動すると、PC のブラウザと同じ Wi-Fi のスマホのブラウザから使えます。

使い方:
  python holoca_hr_viewer.py          # PC だけで使う（ブラウザが自動で開きます）
  python holoca_hr_viewer.py --lan    # スマホからも使う（表示された http://192.168.… をスマホで開く）
  python holoca_hr_viewer.py --build-site site   # スマホ用の公開ページ（GitHub Pages 用）を書き出す
  終了するときは、この黒い画面で Ctrl + C

  画面右上の「収録弾」から見たい弾を選ぶと、その弾だけ公式サイトから取得します。
  一度取得した弾は holoca_cache フォルダに保存され、次からは通信せずにすぐ表示されます。

必要なもの: Python 3.8 以上（追加ライブラリ不要。Windows / Mac どちらでも動きます）
画像そのものは保存せず、公式サイト上の画像を表示します。
"""
import argparse
import datetime
import html
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import csv
from pathlib import Path

# カードの版ごとの公式サイト（試験用に環境変数で差し替え可）
SITES = {
    "ja": os.environ.get("HOLOCA_BASE", "https://hololive-official-cardgame.com"),
    "en": os.environ.get("HOLOCA_BASE_EN", "https://en.hololive-official-cardgame.com"),
}
UA = "Mozilla/5.0 (compatible; holoca-hr-viewer/3.0; personal use)"
HIGH_RARITIES = ["SEC", "OUR", "UR", "HR", "SY", "SR", "S"]  # ハイレア（OSR は対象外）
PROMO_RARITIES = ["P"]                                       # プロモ
NORMAL_RARITIES = ["RR", "R", "U", "C"]                      # 通常レアリティ（画面では初期状態オフ）
RARITIES = HIGH_RARITIES + PROMO_RARITIES + NORMAL_RARITIES  # 取得・表示するレアリティ
DATA_VERSION = 3            # 保存データの形式。変わったら各弾を取り直す（2: プロモを追加、3: 通常レアリティを追加）
WAIT_SEC = 0.6              # 公式サイトへの1リクエストごとの待ち時間（負荷を抑える）
MAX_PAGES = 60              # 1弾あたりのページ数の上限（1ページ15枚）
PRODUCTS_TTL = 12 * 3600    # 弾の一覧を取り直す間隔（秒）
DEFAULT_PORT = 8765

HERE = Path(__file__).resolve().parent
CODE_RE = re.compile(r"^[A-Za-z0-9_-]{2,32}$")
FETCH_LOCK = threading.Lock()   # 公式サイトへは同時に1本だけ


def edition_of(value):
    if value not in SITES:
        raise ValueError("版の指定が正しくありません（ja / en）")
    return value


# ================================================================ 公式サイトから取得
def fetch(url, retries=3, allow_404=False):
    """allow_404=True のときは「ページなし（404）」を空として返す（英語版は最終ページの次が 404 になるため）"""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja,en"})
    for i in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code == 404 and allow_404:
                return ""
            if e.code < 500 or i == retries - 1:     # 4xx は再試行しても変わらない
                raise
            print(f"  通信エラー（{e}）。再試行します…", file=sys.stderr)
            time.sleep(2 * (i + 1))
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if i == retries - 1:
                raise
            print(f"  通信エラー（{e}）。再試行します…", file=sys.stderr)
            time.sleep(2 * (i + 1))
    return ""


PRODUCT_RE = re.compile(
    r'href="/cardlist/cardsearch/\?expansion=([^"&]+)".*?'
    r'<div class="cat[^"]*">(.*?)</div>.*?'
    r'<div class="name[^"]*">(.*?)</div>(.*?)</a>',
    re.S,
)
DATE_JA_RE = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日")
DATE_EN_RE = re.compile(r"([A-Z][a-z]+)\.? (\d{1,2}), (\d{4})")
MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"], 1)}
ITEM_RE = re.compile(
    r'<li class="object-fit-img[^"]*">\s*<a href="([^"]+)">\s*'
    r'<img src="([^"]+)"[^>]*?alt="([^"]*)"',
    re.S,
)
RARE_RE = re.compile(r"_([A-Za-z]+)_?\d*\.(?:png|jpe?g|webp)$")   # 例: _SR.png / _SR_02.png / _SR01.png
NO_RE = re.compile(r"([A-Za-z][A-Za-z0-9]*-\d+)")                 # 例: hBP01-021


def strip_tags(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def parse_date(text):
    m = DATE_JA_RE.search(text)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = DATE_EN_RE.search(text)
    if m and m.group(1).lower() in MONTHS:
        return f"{m.group(3)}-{MONTHS[m.group(1).lower()]:02d}-{int(m.group(2)):02d}"
    return ""


def parse_products(page_html):
    """カードリストTOPから収録弾（商品）の一覧を新しい順で取り出す"""
    products, seen = [], set()
    for code, cat, name, rest in PRODUCT_RE.findall(page_html):
        code = html.unescape(code)
        if code in seen or not CODE_RE.match(code):
            continue
        seen.add(code)
        products.append({
            "code": code,
            "cat": strip_tags(cat),
            "name": strip_tags(name),
            "date": parse_date(strip_tags(rest)),
        })
    return products


def parse_items(fragment, base):
    """検索結果（cardsearch_ex）の断片から カード画像・名前・詳細ID・レアリティ を取り出す"""
    items = []
    for href, src, alt in ITEM_RE.findall(fragment):
        src = html.unescape(src)
        if src.startswith("/"):
            src = base + src
        file = src.rsplit("/", 1)[-1]
        stem = re.sub(r"^[A-Z]{2}_", "", file)          # 英語版の「EN_」を外す
        m_id = re.search(r"[?&]id=(\d+)", html.unescape(href))
        m_no = NO_RE.search(stem)
        m_r = RARE_RE.search(stem)
        items.append({
            "img": src,
            "name": html.unescape(alt).strip(),
            "id": m_id.group(1) if m_id else "",
            "product": src.rsplit("/", 2)[-2],
            "no": m_no.group(1) if m_no else stem,
            "rare": m_r.group(1).upper() if m_r else "?",
        })
    return items


# ================================================================ 版ごとのデータ置き場
def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class Store:
    """1つの版（日本語版 / 英語版）の取得とキャッシュ。日本語版は root 直下、英語版は root/en に置く"""

    def __init__(self, edition, root):
        self.edition = edition_of(edition)
        self.base = SITES[edition]
        self.dir = Path(root) if edition == "ja" else Path(root) / edition
        self.set_dir = self.dir / "sets"
        self.products_file = self.dir / "products.json"

    def log(self, msg):
        print(f"[{self.edition}] {msg}")

    def fetch_set(self, code):
        """ハイレア・通常レアとプロモを別々に問い合わせる（プロモは画像名にレアリティが無いものがあるため）"""
        cards, seen = [], set()
        for group, default in ((HIGH_RARITIES + NORMAL_RARITIES, None), (PROMO_RARITIES, "P")):
            rare_q = "&".join(f"rare%5B{i}%5D={r}" for i, r in enumerate(group))
            for page in range(1, MAX_PAGES + 1):
                url = (f"{self.base}/cardlist/cardsearch_ex?keyword=&expansion_name={urllib.parse.quote(code)}"
                       f"&{rare_q}&view=image&page={page}")
                items = parse_items(fetch(url, allow_404=True), self.base)
                if not items:       # 最終ページを超えると、日本語版は通常ページ、英語版は 404 が返る
                    break
                for it in items:
                    if it["rare"] not in group and default:
                        it["rare"] = default
                    if it["img"] not in seen and it["rare"] in group:
                        seen.add(it["img"])
                        it["product"] = code
                        cards.append(it)
                self.log(f"  {code}: {'ハイレア・通常' if default is None else 'プロモ'} {page}ページ目（計{len(cards)}枚）")
                time.sleep(WAIT_SEC)
        return cards

    def load_set(self, code):
        """保存済みの弾データを読む。対象外になったレアリティが残っていれば取り除いて保存し直す"""
        path = self.set_dir / f"{code}.json"
        data = read_json(path)
        if data is None or data.get("v") != DATA_VERSION:   # 古い形式は未取得として扱い、取り直す
            return None
        cards = [c for c in data.get("cards", []) if c.get("rare") in RARITIES]
        if len(cards) != len(data.get("cards", [])):
            data["cards"] = cards
            write_json(path, data)
        return data

    def get_products(self, refresh=False):
        data = read_json(self.products_file)
        stale = not data or time.time() - data.get("ts", 0) > PRODUCTS_TTL
        if refresh or stale:
            try:
                with FETCH_LOCK:
                    self.log("弾の一覧を取得中…")
                    items = parse_products(fetch(f"{self.base}/cardlist/"))
                if items:
                    data = {"ts": time.time(), "items": items}
                    write_json(self.products_file, data)
            except Exception as e:
                if not data:
                    raise
                print(f"  弾の一覧を更新できませんでした（保存済みの一覧を使います）: {e}", file=sys.stderr)
        out = []
        for p in data["items"]:
            s = self.load_set(p["code"])
            out.append({**p, "cached": bool(s), "count": len(s["cards"]) if s else 0,
                        "high": sum(c["rare"] not in NORMAL_RARITIES for c in s["cards"]) if s else 0,
                        "fetched_at": s["fetched_at"] if s else ""})
        return out

    def get_set(self, code, refresh=False):
        if not CODE_RE.match(code or ""):
            raise ValueError("弾コードが正しくありません")
        known = {p["code"] for p in (read_json(self.products_file) or {}).get("items", [])}
        if code not in known:
            raise ValueError(f"{code} は公式の弾一覧にありません")
        data = None if refresh else self.load_set(code)
        if data is None:
            with FETCH_LOCK:
                self.log(f"{code} を取得中…")
                data = {"v": DATA_VERSION, "code": code, "fetched_at": now_str(), "cards": self.fetch_set(code)}
            write_json(self.set_dir / f"{code}.json", data)
            self.log(f"  {code}: {len(data['cards'])}枚を保存しました")
        return data


# ================================================================ プロモの配布元（公式サイトのニュース・イベント・商品ページ）
PROMO_IMG_RE = re.compile(r"(?:^|/)(?:EN_)?(h[A-Za-z]+\d*-\d{3})(?:_\d+)?_P(?:[_.\-]|$)")
POST_RE = re.compile(r'href="(?:https?://[^"/]+)?(/(?:news|events?|products)/post/[^"#?/]+/?|/events_detail/[^"#?/]+/?)"')
LIST_PATHS = ["/news/", "/events/", "/products/"]
RECURRING_PAGES = ["/event/post/shop-tournament/", "/event/post/holoca-meetup/"]   # 毎月書き換わるページ
RECHECK_DAYS = 45            # 見つけてからこの日数のあいだは毎回読み直す（賞品の追記に備える）
MANUAL_FILE = HERE / "promo_sources_manual.csv"
VOID_TAGS = {"img", "br", "hr", "meta", "link", "input", "source", "wbr", "area", "col", "embed", "param", "track"}


class PromoPageParser(HTMLParser):
    """ページ内のプロモ画像（画像名にカード番号と _P を含むもの）と、その見出しを拾う"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.records = "", []
        self._stack, self._head, self._head_text, self._in_title = [], None, [], False
        self.last_heading = ""

    def _label(self):
        for _, lab in reversed(self._stack):
            if lab:
                return lab
        return self.last_heading

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self._in_title = True
        if tag in ("h2", "h3", "h4", "h5"):
            self._head, self._head_text = tag, []
        if tag not in VOID_TAGS:
            lab = (a.get("aria-label") or "").strip() if tag in ("section", "div", "ul") else ""
            self._stack.append((tag, lab))
        for key in ("src", "href", "data-src"):
            v = a.get(key) or ""
            m = PROMO_IMG_RE.search(v.split("?")[0])
            if m:
                self.records.append((m.group(1), self._label()))

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag == self._head:
            txt = re.sub(r"\s+", " ", "".join(self._head_text)).strip()
            if txt:
                self.last_heading = txt
            self._head = None
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i][0] == tag:
                del self._stack[i:]
                break

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._head:
            self._head_text.append(data)


def parse_promo_page(page_html):
    p = PromoPageParser()
    try:
        p.feed(page_html)
    except Exception:
        pass
    title = re.split(r"\s*[|｜]\s*", html.unescape(p.title).strip())[0]
    seen, out = set(), []
    for no, label in p.records:
        if (no, label) not in seen:
            seen.add((no, label))
            out.append((no, label))
    return title, out


def read_manual_sources(edition):
    """手で追記する配布元の表（promo_sources_manual.csv）。列：edition,card_no,source,url,memo"""
    out = {}
    try:
        with open(MANUAL_FILE, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                if (row.get("edition") or "ja").strip() != edition:
                    continue
                no = (row.get("card_no") or "").strip()
                src = (row.get("source") or "").strip()
                if no and src:
                    out.setdefault(no, []).append({"label": src, "page": (row.get("memo") or "").strip(),
                                                   "url": (row.get("url") or "").strip(), "manual": 1})
    except FileNotFoundError:
        pass
    return out


def crawl_promo_sources(store, full=False):
    """公式サイトのニュース・イベント・商品ページを読み、プロモのカード番号と配布元（見出し・ページ名）を記録していく"""
    state_file = store.dir / "promo_crawled.json"
    state = read_json(state_file) or {"pages": {}, "cards": {}}
    today = datetime.date.today()
    urls = set(RECURRING_PAGES)
    for base in LIST_PATHS:
        for page in range(1, 20):
            listing = fetch(f"{store.base}{base}" + ("" if page == 1 else f"page/{page}/"), allow_404=True)
            found = set(m.group(1) for m in POST_RE.finditer(listing))
            if not found:
                break
            urls |= found
            time.sleep(WAIT_SEC)
    todo = []
    for u in sorted(urls):
        info = state["pages"].get(u)
        if full or info is None or u in RECURRING_PAGES:
            todo.append(u)
        else:
            try:
                if (today - datetime.date.fromisoformat(info["first_seen"])).days <= RECHECK_DAYS:
                    todo.append(u)
            except (KeyError, ValueError):
                todo.append(u)
    store.log(f"プロモの配布元：{len(urls)}ページ中 {len(todo)}ページを確認します")
    for u in todo:
        try:
            title, recs = parse_promo_page(fetch(store.base + u, allow_404=True))
        except Exception as e:
            print(f"  {u} を読めませんでした: {e}", file=sys.stderr)
            continue
        info = state["pages"].setdefault(u, {"first_seen": today.isoformat()})
        info["title"] = title
        for no, label in recs:
            lst = state["cards"].setdefault(no, [])
            if not any(x["label"] == label and x["url"] == store.base + u for x in lst):
                lst.append({"label": label, "page": title, "url": store.base + u, "seen": today.isoformat()})
        time.sleep(WAIT_SEC)
    state["updated"] = now_str()
    write_json(state_file, state)
    store.log(f"プロモの配布元：{len(state['cards'])}種のカード番号を記録済み")
    return state


def merged_promo_sources(store):
    """自動で集めた配布元と、手で追記した配布元をまとめる（手で追記した分を先に並べる）"""
    crawled = (read_json(store.dir / "promo_crawled.json") or {}).get("cards", {})
    manual = read_manual_sources(store.edition)
    cards = {}
    for no in set(crawled) | set(manual):
        cards[no] = manual.get(no, []) + [x for x in crawled.get(no, [])
                                          if not any(m["label"] == x["label"] for m in manual.get(no, []))]
    return {"updated": (read_json(store.dir / "promo_crawled.json") or {}).get("updated", ""), "cards": cards}


# ================================================================ 公開用ページ（GitHub Pages など）の書き出し
def build_edition(store, full=False, recent_days=120):
    items = store.get_products(refresh=True)
    today = datetime.date.today()
    fetched = 0
    for p in items:
        recent = True
        if p["date"]:
            try:
                recent = (today - datetime.date.fromisoformat(p["date"])).days <= recent_days
            except ValueError:
                recent = True
        if full or not p["cached"] or recent:
            try:
                store.get_set(p["code"], refresh=True)
                fetched += 1
            except Exception as e:     # 1弾の失敗で全体を止めない（前回のデータを残す）
                print(f"  {p['code']} を取得できませんでした: {e}", file=sys.stderr)
    items = store.get_products()
    write_json(store.dir / "index.json", {"generated_at": now_str(), "items": items})
    store.log(f"{len(items)}弾（うち{fetched}弾を取得）・計{sum(p['count'] for p in items)}枚")


def link_names(stores):
    """
    日本語版と英語版で同じカード番号のカードを突き合わせ、ホロメン名などの対訳表を作って
    各カードに "alt"（もう一方の言語の名前）を付ける。検索で「Kanata」でも「かなた」でも引けるようにするため。
    """
    if len(stores) < 2:
        return
    ja, en = stores["ja"], stores["en"]
    def load_all(st):
        out = {}
        for f in sorted(st.set_dir.glob("*.json")):
            d = st.load_set(f.stem)
            if d:
                out[f.stem] = d
        return out
    ja_sets, en_sets = load_all(ja), load_all(en)
    by_no = {}
    for d in en_sets.values():
        for c in d["cards"]:
            by_no.setdefault(c["no"], c["name"])
    votes = {}
    for d in ja_sets.values():
        for c in d["cards"]:
            if c["no"] in by_no:
                v = votes.setdefault(c["name"], {})
                v[by_no[c["no"]]] = v.get(by_no[c["no"]], 0) + 1
    ja2en = {n: max(v, key=v.get) for n, v in votes.items()}
    en2ja = {}
    for n, e in ja2en.items():
        en2ja.setdefault(e, n)
    for st, sets, table in ((ja, ja_sets, ja2en), (en, en_sets, en2ja)):
        for code, d in sets.items():
            changed = False
            for c in d["cards"]:
                alt = table.get(c["name"], "")
                if c.get("alt", "") != alt:
                    c["alt"] = alt
                    changed = True
            if changed:
                write_json(st.set_dir / f"{code}.json", d)
    print(f"名前の対訳 {len(ja2en)}件を付けました")


def build_site(out_dir, full=False, editions=("ja", "en")):
    """
    スマホからURLで見られる静的なページを out_dir に書き出す。
      out_dir/index.html             … ビューア
      out_dir/data/index.json        … 日本語版の弾の一覧   out_dir/data/sets/<弾>.json    … 日本語版のカード
      out_dir/data/en/index.json     … 英語版の弾の一覧     out_dir/data/en/sets/<弾>.json … 英語版のカード
    すでにある弾のデータは使い回し、新しい弾と発売から120日以内の弾だけ取り直す（full=True なら全弾）。
    """
    out = Path(out_dir).resolve()
    stores = {ed: Store(ed, out / "data") for ed in editions}
    ok = 0
    for ed, st in stores.items():
        try:
            build_edition(st, full=full)
            ok += 1
        except Exception as e:         # 片方の版が取れなくても、もう片方は公開する
            print(f"[{ed}] 取得できませんでした（前回のデータを残します）: {e}", file=sys.stderr)
    if ok == 0:
        sys.exit("どちらの版も取得できませんでした")
    for ed, st in stores.items():
        try:
            crawl_promo_sources(st, full=full)
        except Exception as e:
            print(f"[{ed}] プロモの配布元を確認できませんでした（前回の記録を使います）: {e}", file=sys.stderr)
        write_json(st.dir / "promo_sources.json", merged_promo_sources(st))
    try:
        link_names(stores)
        for st in stores.values():     # 対訳を付けたあとの件数で一覧を書き直す
            idx = read_json(st.dir / "index.json")
            if idx:
                write_json(st.dir / "index.json", {"generated_at": idx["generated_at"], "items": st.get_products()})
    except Exception as e:
        print(f"名前の対訳を作れませんでした: {e}", file=sys.stderr)
    (out / "index.html").write_text(
        APP_HTML.replace("/*__STATIC__*/false", "true"), encoding="utf-8", newline="\n")
    print(f"\n書き出しました → {out}")


# ================================================================ 画面（ローカルサーバ）
STORES = {}


def store_for(edition):
    edition = edition_of(edition)
    if edition not in STORES:
        STORES[edition] = Store(edition, HERE / "holoca_cache")
    return STORES[edition]


PROMO_JOBS = {}


def promo_for(edition):
    """PC版：保存済みの配布元を返す。古ければ裏で公式サイトを読み直す（数分かかる）"""
    st = store_for(edition)
    data = read_json(st.dir / "promo_crawled.json") or {}
    stale = True
    try:
        stale = (datetime.datetime.now() - datetime.datetime.strptime(data.get("updated", ""), "%Y-%m-%d %H:%M")).days >= 7
    except ValueError:
        pass
    job = PROMO_JOBS.get(edition)
    if stale and not (job and job.is_alive()):
        def run():
            try:
                crawl_promo_sources(st)
            except Exception as e:
                print(f"[{edition}] プロモの配布元を確認できませんでした: {e}", file=sys.stderr)
        PROMO_JOBS[edition] = threading.Thread(target=run, daemon=True)
        PROMO_JOBS[edition].start()
    out = merged_promo_sources(st)
    out["updating"] = bool(PROMO_JOBS.get(edition) and PROMO_JOBS[edition].is_alive())
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "holoca-hr-viewer"

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj):
        self._send(200, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _text(self, code, msg):
        self._send(code, msg.encode("utf-8"), "text/plain; charset=utf-8")

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        qs = urllib.parse.parse_qs(u.query)
        refresh = qs.get("refresh") == ["1"]
        edition = (qs.get("ed") or ["ja"])[0]
        try:
            if u.path in ("/", "/index.html"):
                self._send(200, APP_HTML.encode("utf-8"), "text/html; charset=utf-8")
            elif u.path == "/api/products":
                self._json(store_for(edition).get_products(refresh))
            elif u.path == "/api/promo":
                self._json(promo_for(edition))
            elif u.path == "/api/set":
                self._json(store_for(edition).get_set((qs.get("code") or [""])[0], refresh))
            else:
                self._text(404, "Not found")
        except ValueError as e:
            self._text(400, str(e))
        except Exception as e:
            self._text(502, f"公式サイトから取得できませんでした / Could not reach the official site ({e})")

    def log_message(self, fmt, *args):
        pass    # アクセスログは出さない


def lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))       # 実際には送信しない（経路の確認だけ）
            return s.getsockname()[0]
    except OSError:
        return None


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description="ホロカ公式カードリストから、選んだ弾のハイレアを一覧表示します")
    ap.add_argument("--lan", action="store_true", help="同じWi-Fiのスマホからも開けるようにする")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"使うポート番号（既定 {DEFAULT_PORT}）")
    ap.add_argument("--no-open", action="store_true", help="起動時にブラウザを開かない")
    ap.add_argument("--build-site", metavar="DIR", help="スマホ用の公開ページを DIR に書き出して終了する")
    ap.add_argument("--all", action="store_true", help="--build-site で全弾を取り直す")
    args = ap.parse_args()

    if args.build_site:
        build_site(args.build_site, full=args.all)
        return

    host = "0.0.0.0" if args.lan else "127.0.0.1"
    httpd = None
    for port in range(args.port, args.port + 10):
        try:
            httpd = ThreadingHTTPServer((host, port), Handler)
            break
        except OSError:
            continue
    if httpd is None:
        sys.exit(f"ポート {args.port}〜{args.port + 9} がすべて使用中です。--port で別の番号を指定してください。")
    port = httpd.server_address[1]

    local_url = f"http://localhost:{port}/"
    print("=" * 60)
    print(" ホロカ ハイレア ビューア / hololive OCG High-Rarity Viewer")
    print(f"  PC で開く / Open on this PC : {local_url}")
    if args.lan:
        ip = lan_ip()
        if ip:
            print(f"  スマホで開く / Open on phone : http://{ip}:{port}/   （同じ Wi-Fi で / same Wi-Fi）")
        print("  ※ Windows のファイアウォール確認が出たら「プライベートネットワーク」を許可してください")
    else:
        print("  スマホからも使うときは --lan を付けて起動 / Use --lan to open from your phone")
    print("  終了 / Quit : Ctrl + C")
    print("=" * 60)
    if not args.no_open:
        threading.Timer(0.8, lambda: webbrowser.open(local_url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n終了しました / Stopped")
    finally:
        httpd.server_close()


APP_HTML = r"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="referrer" content="no-referrer">
<meta name="theme-color" content="#0f1117">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="ホロカHR">
<title>ホロカ ハイレア ビューア</title>
<style>
:root{
  --bg:#0f1117;--panel:#1a1e29;--panel2:#222736;--line:#2c3242;--text:#eceef3;--sub:#9ea6b8;--accent:#46c3ff;--ok:#5fd39a;--ng:#ff7a7a;
  --cols:6;
  --sl:env(safe-area-inset-left,0px);--sr:env(safe-area-inset-right,0px);
  --st:env(safe-area-inset-top,0px);--sb:env(safe-area-inset-bottom,0px);
}
*{box-sizing:border-box;min-width:0;-webkit-tap-highlight-color:transparent}
[hidden]{display:none!important}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--text);overflow-x:clip;
  font:15px/1.5 "Hiragino Sans","Hiragino Kaku Gothic ProN","Yu Gothic UI","Meiryo",system-ui,sans-serif}
body.lock{overflow:hidden}
button,select,input{font:inherit;color:inherit}
button{cursor:pointer}
button:disabled{opacity:.5;cursor:default}
select:focus-visible,input:focus-visible,button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}

/* ヘッダー */
header{position:sticky;top:0;z-index:5;background:rgba(15,17,23,.95);
  -webkit-backdrop-filter:blur(10px);backdrop-filter:blur(10px);border-bottom:1px solid var(--line);
  padding:calc(10px + var(--st)) calc(16px + var(--sr)) 10px calc(16px + var(--sl))}
.top{display:flex;align-items:center;gap:8px}
h1{font-size:17px;margin:0 6px 0 0;letter-spacing:.03em;white-space:nowrap}
.count{margin-left:auto;font-size:13px;color:var(--sub);white-space:nowrap}
.hbtn{height:36px;padding:0 12px;border-radius:9px;border:1px solid var(--line);background:var(--panel);font-size:13px;white-space:nowrap}
.hbtn.main{background:var(--accent);border-color:var(--accent);color:#06121b;font-weight:700}
.hbtn b{display:inline-block;min-width:18px;margin-left:4px;border-radius:9px;background:var(--accent);color:#08131c;font-size:11px;padding:0 5px}
.hbtn.main b{background:#06121b;color:var(--accent)}
.ftoggle{display:none}
.controls{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;margin-top:10px}
.chips{display:flex;gap:6px;overflow-x:auto;scrollbar-width:none;padding-bottom:2px}
.chips::-webkit-scrollbar{display:none}
.chip{flex:none;min-height:34px;border:1px solid var(--line);background:var(--panel);color:var(--sub);border-radius:999px;
  padding:0 12px;font-size:13px;font-weight:700;user-select:none}
.chip.on{color:#111;background:var(--c,#ccc);border-color:var(--c,#ccc)}
.chip small{font-weight:400;opacity:.75;margin-left:4px;font-size:11px}
.chip.grpchip{margin-left:10px;border-style:dashed}
.chip.grpchip.on{border-style:solid}
select,#q{height:36px;background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:0 10px;font-size:14px}
.qform{position:relative;margin:0;display:flex}
#q{padding-right:34px;-webkit-user-select:text;user-select:text}
.qclear{position:absolute;right:2px;top:50%;transform:translateY(-50%);width:32px;height:32px;border:0;background:none;color:var(--sub);font-size:18px}
#product{max-width:340px}
#q{width:210px}
.cols{display:flex;align-items:center;gap:4px;font-size:12px;color:var(--sub)}
.cols button{width:34px;height:34px;border-radius:8px;border:1px solid var(--line);background:var(--panel);font-size:16px}
.cols span{min-width:1.4em;text-align:center}

/* 一覧 */
main{padding:16px calc(16px + var(--sr)) calc(60px + var(--sb)) calc(16px + var(--sl))}
.grid{display:grid;grid-template-columns:repeat(var(--cols),minmax(0,1fr));gap:16px 14px;max-width:1600px;margin:0 auto}
.card{display:block;width:100%;cursor:zoom-in;background:none;border:0;padding:0;text-align:left}
.imgbox{aspect-ratio:63/88;border-radius:9px;overflow:hidden;background:var(--panel);box-shadow:0 2px 10px rgba(0,0,0,.4);transition:transform .15s}
@media (hover:hover){.card:hover .imgbox{transform:translateY(-3px)}}
.imgbox img{width:100%;height:100%;object-fit:cover;display:block}
.cap{display:flex;gap:6px;align-items:center;margin-top:6px;font-size:12px;line-height:1.3}
.cap .nm{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.badge{flex:none;font-size:10px;font-weight:800;padding:1px 6px;border-radius:4px;color:#111;background:var(--c,#ccc)}
.no{color:var(--sub);font-size:11px;margin-top:1px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.empty{color:var(--sub);text-align:center;padding:60px 16px}
.empty button{margin-top:14px}
.more{display:block;margin:24px auto 0;height:44px;padding:0 28px;border-radius:22px;border:1px solid var(--line);background:var(--panel)}

/* 言語・カードの版 */
.langwrap{position:relative}
.hbtn.lang{display:inline-flex;align-items:center;gap:6px;padding:0 10px}
.hbtn.lang svg{fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
.hbtn.lang .globe{width:18px;height:18px}
.hbtn.lang .caret{width:12px;height:12px;opacity:.7;transition:transform .15s}
.hbtn.lang[aria-expanded="true"] .caret{transform:rotate(180deg)}
.lcode{display:none;font-weight:700;font-size:12px;letter-spacing:.04em}
.langmenu{position:absolute;right:0;top:calc(100% + 6px);z-index:30;min-width:168px;padding:4px;
  background:var(--panel);border:1px solid var(--line);border-radius:10px;box-shadow:0 12px 32px rgba(0,0,0,.45)}
.langmenu button{display:flex;align-items:center;justify-content:space-between;width:100%;height:42px;padding:0 12px;
  border:0;border-radius:7px;background:none;font-size:14px;text-align:left}
.langmenu button:hover,.langmenu button:focus-visible{background:var(--panel2)}
.langmenu button[aria-checked="true"]{color:var(--accent);font-weight:700}
.langmenu button[aria-checked="true"]::after{content:"✓";font-weight:700}
.edrow{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:10px 16px;border-bottom:1px solid var(--line);font-size:12px;color:var(--sub)}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:9px;overflow:hidden}
.seg button{height:34px;min-width:84px;padding:0 14px;border:0;background:var(--panel2);font-size:13px;color:var(--sub)}
.seg button+button{border-left:1px solid var(--line)}
.seg button.on{background:var(--accent);color:#06121b;font-weight:800}
</style>
</head>
<body>
<header id="hdr">
  <div class="top">
    <h1 data-i18n="title">ホロカ ハイレア</h1>
    <span class="count" id="count"></span>
    <div class="langwrap" id="langWrap">
      <button class="hbtn lang" id="langBtn" aria-haspopup="menu" aria-expanded="false" aria-controls="langMenu" aria-label="Language / 言語">
        <svg class="globe" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3z"/></svg>
        <span class="lname" id="langName"></span><span class="lcode" id="langCode"></span>
        <svg class="caret" viewBox="0 0 12 12" aria-hidden="true"><path d="M3 4.5l3 3 3-3"/></svg>
      </button>
      <div class="langmenu" id="langMenu" role="menu" aria-label="Language / 言語" hidden>
        <button role="menuitemradio" data-lang="ja" lang="ja">日本語</button>
        <button role="menuitemradio" data-lang="en" lang="en">English</button>
      </div>
    </div>
    <button class="hbtn main" id="openSets"><span data-i18n="sets">収録弾</span><b id="setCount" hidden></b></button>
    <button class="hbtn ftoggle" id="ftoggle" aria-expanded="false" aria-controls="controls"><span data-i18n="filters">絞り込み</span><b id="fcount" hidden></b></button>
  </div>
  <div class="controls" id="controls">
    <div class="chips" id="chips"></div>
    <select id="product" data-i18n-aria="productAria"><option value="" data-i18n="allSets">選択中のすべての弾</option></select>
    <select id="sort" data-i18n-aria="sortAria">
      <option value="new" data-i18n="sortNew">新しい弾順</option>
      <option value="rare" data-i18n="sortRare">レアリティ順</option>
      <option value="name" data-i18n="sortName">名前順</option>
    </select>
    <div class="qform">
      <input type="text" id="q" data-i18n-ph="search" data-i18n-aria="search">
      <button type="button" id="qClear" class="qclear" hidden aria-label="clear">×</button>
    </div>
    <div class="cols"><span data-i18n="cols">列数</span> <button id="cMinus" data-i18n-aria="fewer">−</button><span id="cVal"></span><button id="cPlus" data-i18n-aria="moreCols">＋</button></div>
  </div>
</header>

<main>
  <div class="grid" id="grid"></div>
  <div class="empty" id="empty" hidden></div>
  <button class="more" id="more" data-i18n="more" hidden>さらに表示</button>
</main>

<!-- 収録弾の選択 -->
<style>
.sheet{position:fixed;inset:0;z-index:20;display:none;background:rgba(5,6,10,.7);align-items:center;justify-content:center;padding:24px}
.sheet.open{display:flex}
.sbox{width:min(680px,100%);max-height:min(86vh,900px);display:flex;flex-direction:column;background:var(--panel);border:1px solid var(--line);border-radius:16px;overflow:hidden;box-shadow:0 20px 60px rgba(0,0,0,.5)}
.shead{display:flex;align-items:center;gap:8px;padding:14px 16px;border-bottom:1px solid var(--line)}
.shead h2{font-size:16px;margin:0}
.shead .x{margin-left:auto;width:40px;height:40px;border:0;background:none;font-size:26px}
.quick{display:flex;flex-wrap:wrap;gap:6px;padding:10px 16px;border-bottom:1px solid var(--line)}
.quick button{height:34px;padding:0 12px;border-radius:8px;border:1px solid var(--line);background:var(--panel2);font-size:12px}
.quick .qlink{display:inline-flex;align-items:center;height:34px;padding:0 12px;border-radius:8px;border:1px solid var(--accent);background:none;color:var(--accent);font-size:12px;font-weight:700;text-decoration:none}
.quick .qlink::before{content:"↻ "}
.quick button[aria-pressed="true"]{background:var(--accent);border-color:var(--accent);color:#06121b;font-weight:800}
.quick button[aria-pressed="true"]::before{content:"✓ "}
.selcount{font-size:12px;color:var(--text);font-weight:700}
.slist{overflow-y:auto;padding:4px 0 8px;-webkit-overflow-scrolling:touch}
.grp{padding:12px 16px 4px;font-size:11px;font-weight:700;color:var(--sub);letter-spacing:.06em}
.row{display:grid;grid-template-columns:24px 1fr auto;gap:2px 10px;align-items:center;padding:9px 16px;cursor:pointer}
.row:hover{background:var(--panel2)}
.row.off{opacity:.45;cursor:default}
.row input{width:20px;height:20px;accent-color:var(--accent);margin:0;grid-row:span 2}
.row .nm{font-size:14px;line-height:1.35}
.row .sub{grid-column:2;font-size:11px;color:var(--sub)}
.row .st{grid-row:span 2;font-size:11px;color:var(--sub);text-align:right;white-space:nowrap}
.row .st.ok{color:var(--ok)}
.sfoot{display:flex;flex-wrap:wrap;align-items:center;gap:10px;padding:12px 16px calc(12px + var(--sb));border-top:1px solid var(--line);background:var(--panel)}
.sfoot label{font-size:12px;color:var(--sub);display:flex;align-items:center;gap:6px}
.sfoot .go{margin-left:auto;height:44px;padding:0 22px;border-radius:10px;border:0;background:var(--accent);color:#06121b;font-weight:800}
.prog{width:100%;font-size:12px;color:var(--sub);min-height:1.2em}
.prog.err{color:var(--ng)}
.bar{height:4px;width:100%;background:var(--panel2);border-radius:2px;overflow:hidden}
.bar i{display:block;height:100%;width:0;background:var(--accent);transition:width .2s}
</style>
<div class="sheet" id="sheet" role="dialog" aria-modal="true" aria-labelledby="sTitle">
  <div class="sbox">
    <div class="shead"><h2 id="sTitle" data-i18n="sheetTitle">表示する収録弾を選ぶ</h2><button class="x" id="sClose" data-i18n-aria="close">×</button></div>
    <div class="edrow">
      <span data-i18n="edLabel">カードの版</span>
      <div class="seg" role="radiogroup" data-i18n-aria="edLabel">
        <button role="radio" data-ed="ja" data-i18n="edJa">日本語版</button>
        <button role="radio" data-ed="en" data-i18n="edEn">英語版</button>
      </div>
    </div>
    <div class="quick">
      <button data-q="latest" data-i18n="qLatest">最新のブースター</button>
      <button data-q="boosters" data-i18n="qBoosters">ブースターすべて</button>
      <button data-q="promo" data-i18n="qPromo">プロモ</button>
      <button data-q="cached" data-i18n="qCached">取得済みすべて</button>
      <button data-q="none" data-i18n="qNone">選択を解除</button>
      <button id="sRefresh" data-i18n="sRefresh">弾の一覧を更新</button>
      <button id="ghUpdate" class="qlink" hidden data-i18n="ghUpdate">カードリストを更新</button>
      <button id="sReload" hidden data-i18n="reload">データを読み込み直す</button>
    </div>
    <div class="slist" id="slist"><p class="grp" data-i18n="loading">読み込み中…</p></div>
    <div class="sfoot">
      <div class="bar"><i id="pbar"></i></div>
      <div class="prog" id="prog"></div>
      <label><input type="checkbox" id="refetch"> <span data-i18n="refetch">取得済みの弾も公式から取り直す</span></label>
      <span class="selcount" id="selCount"></span>
      <button class="go" id="sGo" data-i18n="go">表示する</button>
    </div>
  </div>
</div>

<!-- 拡大表示 -->
<style>
.modal{position:fixed;inset:0;z-index:10;display:none;background:rgba(5,6,10,.94);
  align-items:center;justify-content:center;gap:28px;
  padding:calc(56px + var(--st)) calc(72px + var(--sr)) calc(24px + var(--sb)) calc(72px + var(--sl));touch-action:pan-y}
.modal.open{display:flex}
.modal .pic{height:min(86vh,820px);aspect-ratio:63/88;max-width:60vw}
.modal .pic img{width:100%;height:100%;object-fit:contain;border-radius:14px;box-shadow:0 10px 40px rgba(0,0,0,.6);user-select:none;-webkit-user-drag:none}
.info{width:280px}
.info h2{font-size:21px;margin:8px 0 6px;line-height:1.3}
.info p{margin:4px 0;color:var(--sub);font-size:13px}
.info a{color:var(--accent);display:inline-block;padding:8px 0}
.info .alt{margin-top:-4px;font-size:13px}
.src{margin:10px 0 4px;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:rgba(255,255,255,.03);text-align:left;max-height:34vh;overflow-y:auto}
.src b{display:block;font-size:12px;color:var(--sub);margin-bottom:4px}
.src ul{margin:0;padding:0;list-style:none}
.src li{font-size:13px;line-height:1.45;padding:3px 0}
.src li a{padding:0;color:var(--accent)}
.src li small{color:var(--sub)}
.src .note{font-size:11px;color:var(--sub);margin-top:4px}
.info p:empty{display:none}
.hint{font-size:11px}
.nav{position:fixed;top:50%;transform:translateY(-50%);background:rgba(255,255,255,.08);border:0;font-size:30px;width:52px;height:72px;border-radius:12px}
.nav.prev{left:calc(10px + var(--sl))}.nav.next{right:calc(10px + var(--sr))}
.close{position:fixed;top:calc(8px + var(--st));right:calc(10px + var(--sr));width:44px;height:44px;background:none;border:0;font-size:30px}
.pos{position:fixed;top:calc(18px + var(--st));left:calc(18px + var(--sl));font-size:13px;color:var(--sub)}

/* スマホ・タブレット */
@media (max-width:820px){
  .ftoggle{display:inline-block}
  .controls{display:none}
  header.show .controls{display:grid;grid-template-columns:1fr 1fr;gap:8px}
  header.show .chips{grid-column:1/-1}
  header.show #product,header.show .qform{grid-column:1/-1;width:100%;max-width:none}
  header.show #q{width:100%;font-size:16px}
  header.show select{width:100%;font-size:16px}
  header.show #product{order:1}header.show .qform{order:2}header.show #sort{order:3}header.show .cols{order:4;justify-content:flex-end}
  header{-webkit-backdrop-filter:none;backdrop-filter:none;background:var(--bg)}   /* iPhone で入力欄が乱れないよう、スマホではぼかしを使わない */
  .modal{background:rgba(5,6,10,.98)}
  h1{font-size:15px}
  main{padding-top:12px}
  .grid{gap:12px 10px}
  .sheet{padding:0;align-items:stretch}
  .sbox{max-height:none;height:100%;border-radius:0;border:0;padding-top:var(--st)}
  .modal{flex-direction:column;justify-content:flex-start;gap:10px;overflow-y:auto;overscroll-behavior:contain;
    padding:calc(52px + var(--st)) calc(12px + var(--sr)) calc(88px + var(--sb)) calc(12px + var(--sl))}
  .modal .pic{flex:none;height:auto;width:min(86vw,calc((100dvh - 300px) * 63 / 88));max-width:none}
  .info{flex:none;width:min(92vw,420px);text-align:center}
  .info h2{font-size:18px;margin:4px 0}
  .info p{display:block;margin:2px 0}
  .src{max-height:none}
  .hint{display:none!important}
  .nav{top:auto;bottom:calc(14px + var(--sb));transform:none;height:52px;width:calc(50% - 22px)}
  .nav.prev{left:calc(14px + var(--sl))}.nav.next{right:calc(14px + var(--sr))}
}
@media (max-width:560px){h1{display:none}.count{font-size:12px}.top{gap:6px}.hbtn{padding:0 10px}.hbtn.lang{gap:4px;padding:0 8px}.lname{display:none}.lcode{display:inline}}
</style>
<!-- カードリストの自動更新（管理者用） -->
<style>
.upd{position:fixed;inset:0;z-index:30;display:none;background:rgba(5,6,10,.75);align-items:center;justify-content:center;padding:20px}
.upd.open{display:flex}
.ubox{width:min(560px,100%);max-height:90vh;overflow-y:auto;background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:18px 18px calc(16px + var(--sb));font-size:13px;line-height:1.7}
.ubox h2{font-size:16px;margin:0 0 8px}
.ubox ol{padding-left:1.3em;margin:8px 0}
.ubox a{color:var(--accent)}
.ubox .warn{color:var(--sub);font-size:12px}
.ubox input{width:100%;height:42px;margin:8px 0;background:var(--panel2);border:1px solid var(--line);border-radius:9px;padding:0 10px;font-size:16px;color:var(--text)}
.ubtns{display:flex;flex-wrap:wrap;gap:8px;justify-content:flex-end;margin-top:6px}
.ubtns button{height:40px;padding:0 16px;border-radius:10px;border:1px solid var(--line);background:var(--panel2);font-size:13px}
.ubtns .ok{background:var(--accent);border-color:var(--accent);color:#06121b;font-weight:800}
.ubtns .del{margin-right:auto;color:var(--ng)}
.umsg{min-height:1.2em;font-size:12px;color:var(--ng)}
.toast{position:fixed;left:50%;bottom:calc(16px + var(--sb));transform:translateX(-50%);z-index:40;max-width:min(92vw,560px);
  background:var(--panel2);border:1px solid var(--accent);border-radius:12px;padding:10px 14px;font-size:13px;line-height:1.5;box-shadow:0 8px 30px rgba(0,0,0,.5);display:flex;gap:10px;align-items:center}
.toast.err{border-color:var(--ng)}
.toast a{color:var(--accent)}
.toast button{border:0;background:none;font-size:20px;line-height:1;padding:0 2px;color:var(--sub)}
</style>
<div class="upd" id="upd" role="dialog" aria-modal="true" aria-labelledby="uTitle">
  <div class="ubox">
    <h2 id="uTitle" data-i18n="uTitle">カードリストの自動更新（管理者用）</h2>
    <div id="uBody"></div>
    <input type="password" id="uTok" autocomplete="off" autocapitalize="off" spellcheck="false" data-i18n-ph="uPh">
    <div class="umsg" id="uMsg"></div>
    <div class="ubtns">
      <button class="del" id="uDel" data-i18n="uDel">登録を削除</button>
      <button id="uCancel" data-i18n="close">閉じる</button>
      <button class="ok" id="uSave" data-i18n="uSave">登録して更新する</button>
    </div>
  </div>
</div>
<div class="toast" id="toast" role="status" aria-live="polite" hidden><span id="toastMsg"></span><button id="toastX" data-i18n-aria="close">×</button></div>

<div class="modal" id="modal" role="dialog" aria-modal="true" aria-labelledby="mName">
  <span class="pos" id="mPos"></span>
  <button class="close" id="mClose" data-i18n-aria="close">×</button>
  <button class="nav prev" id="mPrev" data-i18n-aria="prev">‹</button>
  <div class="pic"><img id="mImg" alt="" referrerpolicy="no-referrer"></div>
  <div class="info">
    <span class="badge" id="mRare"></span>
    <h2 id="mName"></h2>
    <p id="mAlt" class="alt"></p>
    <p id="mNo"></p>
    <p id="mProd"></p>
    <p id="mOrig"></p>
    <div id="mSrc" class="src" hidden></div>
    <div><a id="mLink" target="_blank" rel="noopener noreferrer" data-i18n="official">公式のカード詳細 ↗</a></div>
    <p class="hint" data-i18n="hint">← → で切り替え／Esc で閉じる</p>
  </div>
  <button class="nav next" id="mNext" data-i18n-aria="next">›</button>
</div>

<script>
{
const STATIC = /*__STATIC__*/false;   // true = 公開用ページ（data/*.json を読む）
const SITE = {ja: "https://hololive-official-cardgame.com", en: "https://en.hololive-official-cardgame.com"};
const ORDER = ["SEC","OUR","UR","HR","SY","SR","S","P","RR","R","U","C"];
const NORMAL = ["RR","R","U","C"];                          // 通常レアリティ
const COLOR = {SEC:"#ffd34d",OUR:"#ff7ad9",UR:"#f5c542",HR:"#c9a7ff",SY:"#7ee0c3",SR:"#6ec8ff",S:"#b8c0cc",P:"#ffb36b",
               RR:"#ff8f8f",R:"#9fb4ff",U:"#9fe0a6",C:"#d4d4d4"};
const DEFAULT_ON = ["SEC","OUR","UR","HR","SY","SR","P"];   // S と通常レアリティは初期状態でオフ
const isHigh = c => !NORMAL.includes(c.rare);
const STEP = 120;                                         // 一度に描画する枚数

/* ---------- 画面の文言（日本語 / English） ---------- */
const T = {
  ja: {
    docTitle: "ホロカ ハイレア ビューア", title: "ホロカ ハイレア", 
    sets: "収録弾", filters: "絞り込み", allSets: "選択中のすべての弾", productAria: "表示する弾", sortAria: "並び順",
    sortNew: "新しい弾順", sortRare: "レアリティ順", sortName: "名前順", search: "名前や番号（例 hBP01）で検索",
    cols: "列数", fewer: "列を減らす", moreCols: "列を増やす", more: "さらに表示",
    sheetTitle: "表示する収録弾を選ぶ", close: "閉じる", edLabel: "カードの版", edJa: "日本語版", edEn: "英語版",
    qLatest: "最新のブースター", qBoosters: "ブースターすべて", qPromo: "プロモ", selCount: n => `${n}弾を選択中`, qCached: "取得済みすべて", qNone: "選択を解除",
    sRefresh: "弾の一覧を更新", loading: "読み込み中…",
    ghUpdate: "カードリストを更新", reload: "データを読み込み直す",
    uTitle: "カードリストの自動更新（管理者用）", uPh: "github_pat_… を貼り付け", uSave: "登録して更新する", uDel: "登録を削除",
    uBody: (repo, run) => `<p>このボタンで更新を始めるには、GitHubの「トークン」を<b>この端末に一度だけ</b>登録します。トークンはこの端末のブラウザの中にだけ保存され、公開ページやリポジトリには書き込まれません。使えるのはリポジトリ（${repo}）の持ち主だけで、登録していない端末には更新ボタン自体が表示されません。</p>
<ol><li><a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener noreferrer">GitHubのトークン作成画面</a>を開く</li>
<li>Token name：holoca-hr 更新ボタン／Expiration：お好みの期限（例 1年）</li>
<li>Repository access：<b>Only select repositories</b> → <b>${repo.split("/")[1]}</b> だけを選ぶ</li>
<li>Permissions → Repository permissions → <b>Actions：Read and write</b>（ほかは変更しない）</li>
<li>「Generate token」を押し、表示された値をコピーして下の欄に貼り付ける</li></ol>
<p class="warn">トークンはパスワードと同じ扱いです。チャットやメールなど、この欄以外には貼り付けないでください。端末を手放すときは「登録を削除」を押し、GitHubでもトークンを削除してください。<a href="${run}" target="_blank" rel="noopener noreferrer">GitHubの更新画面を直接開く</a></p>`,
    uSet: "この端末には登録済みです。別のトークンに替えるときは貼り付けてください。",
    uNeed: "トークンを貼り付けてください。", uDeleted: "この端末からトークンを削除しました。",
    uE401: "トークンが無効か、期限切れです。作り直して登録してください。",
    uE403: "トークンに「Actions：Read and write」の権限がありません。",
    uE404: "トークンでこのリポジトリを操作できません（Repository access の選択を確認してください）。",
    uEnet: "GitHubに接続できませんでした。通信状態を確認してください。",
    uStart: "更新を開始しました。公式サイトから取得しています…",
    uWait: m => `更新中…（${m}分経過・通常は数分〜15分）`,
    uDone: "更新が終わりました。最新のデータを読み込んでいます…",
    uShown: d => `最新のカードリストを表示しました（データ更新日時 ${d}）`,
    uFail: url => `更新に失敗しました。<a href="${url}" target="_blank" rel="noopener noreferrer">GitHubで詳細を見る</a>`,
    uLost: url => `更新の状況を確認できませんでした。<a href="${url}" target="_blank" rel="noopener noreferrer">GitHubで確認</a>`,
    reloaded: d => `最新のデータを読み込みました（データ更新日時 ${d}）`, refetch: "取得済みの弾も公式から取り直す", go: "表示する",
    official: "公式のカード詳細 ↗", hint: "← → で切り替え／Esc で閉じる", prev: "前のカード", next: "次のカード",
    edShort: {ja: "日本語版", en: "英語版"},
    count: n => `${n}枚`,
    setOf: name => `収録 ${name}`,
    orig: name => `元のカード：${name}`, promo: "PR",
    srcTitle: "配布元", srcNone: "配布元の記録はまだありません", srcUpdating: "配布元を確認中です。しばらくしてから開き直してください",
    srcAmbiguous: "※同じカード番号のプロモが複数あるため、配布元は候補です", srcManual: "手動で追記",
    noSets: "表示する収録弾がまだ選ばれていません", pickSets: "収録弾を選ぶ", noMatch: "条件に合うカードがありません",
    stSaved: (n, at, h) => `取得済み ${n}枚（ハイレア${h}）<br>${at}`, stCount: (n, h) => `${n}枚（ハイレア${h}）`, stNone: "カードなし",
    normalAll: "通常レア", stNot: "未取得",
    released: d => `${d} 発売`, other: "その他",
    pick: "見たい弾にチェックを入れて「表示する」を押してください",
    pickSrv: "見たい弾にチェックを入れて「表示する」を押してください（初回は1弾あたり数秒かかります）",
    needOne: "弾を1つ以上選んでください",
    reading: "読み込み中", fetching: "公式サイトから取得中",
    step: (v, c, i, n) => `${v}：${c}（${i}/${n}）`,
    failed: l => "取得できなかった弾があります：" + l.join("、"),
    refreshing: "公式サイトから弾の一覧を取得中…", refreshed: "弾の一覧を更新しました", refreshFail: "更新できませんでした：",
    dataDate: d => `データ更新日時 ${d}`, listFail: "弾の一覧を取得できませんでした：",
    loadFail: s => `データを読み込めませんでした（${s}）`,
  },
  en: {
    docTitle: "hololive OCG High-Rarity Viewer", title: "holoca High Rares", 
    sets: "Sets", filters: "Filters", allSets: "All selected sets", productAria: "Set to show", sortAria: "Sort order",
    sortNew: "Newest set first", sortRare: "By rarity", sortName: "By name", search: "Search by name or code (e.g. hBP01)",
    cols: "Columns", fewer: "Fewer columns", moreCols: "More columns", more: "Show more",
    sheetTitle: "Choose sets to show", close: "Close", edLabel: "Card edition", edJa: "Japanese", edEn: "English",
    qLatest: "Latest booster", qBoosters: "All boosters", qPromo: "Promos", selCount: n => `${n} set${n === 1 ? "" : "s"} selected`, qCached: "All downloaded", qNone: "Clear",
    sRefresh: "Refresh set list", loading: "Loading…",
    ghUpdate: "Update card list", reload: "Reload data",
    uTitle: "Automatic card list update (owner only)", uPh: "Paste github_pat_…", uSave: "Save and update", uDel: "Remove",
    uBody: (repo, run) => `<p>To start updates from this button, register a GitHub <b>token on this device once</b>. It is stored only in this browser and is never written to the public page or the repository. Only the owner of ${repo} can use it; devices without a token don't show the update button at all.</p>
<ol><li>Open <a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener noreferrer">GitHub's new token page</a></li>
<li>Token name: holoca-hr update button / Expiration: as you like (e.g. 1 year)</li>
<li>Repository access: <b>Only select repositories</b> → choose only <b>${repo.split("/")[1]}</b></li>
<li>Permissions → Repository permissions → <b>Actions: Read and write</b> (leave the rest)</li>
<li>Press "Generate token", copy the value and paste it below</li></ol>
<p class="warn">Treat the token like a password: never paste it anywhere else (chat, e-mail…). Before giving this device away, press "Remove" and delete the token on GitHub too. <a href="${run}" target="_blank" rel="noopener noreferrer">Open GitHub's workflow page instead</a></p>`,
    uSet: "A token is saved on this device. Paste a new one to replace it.",
    uNeed: "Paste a token.", uDeleted: "Token removed from this device.",
    uE401: "The token is invalid or expired. Create a new one.",
    uE403: "The token lacks the \"Actions: Read and write\" permission.",
    uE404: "The token cannot access this repository (check Repository access).",
    uEnet: "Could not reach GitHub. Check your connection.",
    uStart: "Update started. Fetching from the official site…",
    uWait: m => `Updating… (${m} min, usually a few to 15 min)`,
    uDone: "Update finished. Loading the latest data…",
    uShown: d => `Showing the latest card list (data updated ${d})`,
    uFail: url => `The update failed. <a href="${url}" target="_blank" rel="noopener noreferrer">Details on GitHub</a>`,
    uLost: url => `Could not check the update status. <a href="${url}" target="_blank" rel="noopener noreferrer">Check on GitHub</a>`,
    reloaded: d => `Latest data loaded (data updated ${d})`, refetch: "Re-download sets already saved", go: "Show",
    official: "Official card page ↗", hint: "← → to browse / Esc to close", prev: "Previous card", next: "Next card",
    edShort: {ja: "JP", en: "EN"},
    count: n => `${n} card${n === 1 ? "" : "s"}`,
    setOf: name => `Set: ${name}`,
    orig: name => `Original card: ${name}`, promo: "PR",
    srcTitle: "Distributed via", srcNone: "No distribution record yet", srcUpdating: "Checking distribution sources. Please reopen in a moment",
    srcAmbiguous: "* Several promos share this card number, so these are candidates", srcManual: "added manually",
    noSets: "No sets selected yet", pickSets: "Choose sets", noMatch: "No cards match your filters",
    stSaved: (n, at, h) => `Saved · ${n} (${h} high)<br>${at}`, stCount: (n, h) => `${n} card${n === 1 ? "" : "s"} (${h} high)`, stNone: "No cards",
    normalAll: "Normal rares", stNot: "Not downloaded",
    released: d => `Released ${d}`, other: "Other",
    pick: "Tick the sets you want, then press Show",
    pickSrv: "Tick the sets you want, then press Show (the first download takes a few seconds per set)",
    needOne: "Choose at least one set",
    reading: "Loading", fetching: "Downloading from the official site",
    step: (v, c, i, n) => `${v}: ${c} (${i}/${n})`,
    failed: l => "Some sets could not be loaded: " + l.join(", "),
    refreshing: "Fetching the set list from the official site…", refreshed: "Set list updated", refreshFail: "Could not update: ",
    dataDate: d => `Data updated ${d}`, listFail: "Could not load the set list: ",
    loadFail: s => `Could not load data (${s})`,
  },
};

const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
const store = {
  get(k, d){ try { const v = localStorage.getItem("holocaHR." + k); return v == null ? d : JSON.parse(v); } catch(e){ return d; } },
  set(k, v){ try { localStorage.setItem("holocaHR." + k, JSON.stringify(v)); } catch(e){} }
};
// 以前の保存形式（日本語版のみ）からの引き継ぎ
if (store.get("sets.ja", null) == null && store.get("sets", null) != null) store.set("sets.ja", store.get("sets", []));
if (store.get("product.ja", null) == null && store.get("product", null) != null) store.set("product.ja", store.get("product", ""));

const urlLang = new URLSearchParams(location.search).get("lang");
let LANG = ["ja", "en"].includes(urlLang) ? urlLang
         : store.get("lang", (navigator.language || "ja").toLowerCase().startsWith("ja") ? "ja" : "en");
if (!T[LANG]) LANG = "ja";
let ED = store.get("ed", LANG);                 // 表示中のカードの版
if (!SITE[ED]) ED = "ja";
let sheetEd = ED;                               // 収録弾の選択画面で見ている版
const t = k => T[LANG][k];

/* ---------- データの読み込み ---------- */
async function api(path){
  const r = await fetch(path, {cache: STATIC ? "no-cache" : "no-store"});
  if (!r.ok) throw new Error(STATIC ? t("loadFail")(r.status) : ((await r.text()) || ("HTTP " + r.status)));
  return r.json();
}
const dataDir = ed => ed === "ja" ? "data/" : `data/${ed}/`;
const GEN = {};
async function getProducts(ed, refresh){
  if (!STATIC) return api(`api/products?ed=${ed}${refresh ? "&refresh=1" : ""}`);
  const d = await api(dataDir(ed) + "index.json");
  GEN[ed] = d.generated_at || "";
  return d.items;
}
const getSet = (ed, code, refresh) => STATIC
  ? api(`${dataDir(ed)}sets/${encodeURIComponent(code)}.json`)
  : api(`api/set?ed=${ed}&code=${encodeURIComponent(code)}${refresh ? "&refresh=1" : ""}`);

const PROD = {};                                 // 版ごとの弾の一覧 {list, idx, name}
// 種類の並び順：ブースターパック → デッキ → その他（アクセサリーなど） → PRカード。同じ種類の中は新しい順のまま
const catRank = cat => /BOOSTER/i.test(cat) ? 0 : /DECK/i.test(cat) ? 1 : /^PR|PROMO/i.test(cat) ? 3 : 2;
function setProducts(ed, list){
  list = list.map((p, i) => ({p, i})).sort((a, b) => catRank(a.p.cat) - catRank(b.p.cat) || a.i - b.i).map(x => x.p);
  const idx = {}, name = {};
  list.forEach((p, i) => { idx[p.code] = i; name[p.code] = p.name; });
  PROD[ed] = {list, idx, name};
}
async function ensureProducts(ed, refresh){
  if (!PROD[ed] || refresh) setProducts(ed, await getProducts(ed, refresh));
  return PROD[ed];
}

let CARDS = [], LOADED = [];
const PROMO = {};                                // 版ごとのプロモ配布元 {cards: {カード番号: [{label, page, url, manual}]}, updating}
async function ensurePromo(ed){
  if (PROMO[ed] && !PROMO[ed].updating) return PROMO[ed];
  try { PROMO[ed] = await api(STATIC ? dataDir(ed) + "promo_sources.json" : `api/promo?ed=${ed}`); }
  catch(e) { PROMO[ed] = {cards: {}}; }
  CARDS.forEach(c => delete c._s);              // 配布元も検索できるように作り直す
  return PROMO[ed];
}
const sourcesOf = c => (c.rare === "P" && PROMO[ED] && PROMO[ED].cards && PROMO[ED].cards[c.no]) || [];
const setData = {};
const active = new Set(store.get("rare", DEFAULT_ON).filter(r => ORDER.includes(r)));
if (!store.get("seenP", false)) { active.add("P"); store.set("seenP", true); store.set("rare", [...active]); }   // プロモ追加前の保存設定にも P を足す
let view = [], shown = 0, cur = -1, busy = false;
const rank = r => { const i = ORDER.indexOf(r); return i < 0 ? 99 : i; };
const pidx = () => (PROD[ED] || {idx: {}}).idx;
const pi = c => (c.product in pidx()) ? pidx()[c.product] : 999;

/* ---------- 言語の切り替え ---------- */
function applyLang(){
  document.documentElement.lang = LANG;
  document.title = t("docTitle");
  document.querySelectorAll("[data-i18n]").forEach(el => el.textContent = t(el.dataset.i18n));
  document.querySelectorAll("[data-i18n-ph]").forEach(el => el.placeholder = t(el.dataset.i18nPh));
  document.querySelectorAll("[data-i18n-aria]").forEach(el => el.setAttribute("aria-label", t(el.dataset.i18nAria)));
  $("langName").textContent = LANG_NAME[LANG];
  $("langCode").textContent = LANG.toUpperCase();
  document.querySelectorAll("#langMenu [data-lang]").forEach(b => b.setAttribute("aria-checked", b.dataset.lang === LANG));
}
const LANG_NAME = {ja: "日本語", en: "English"};
function setLang(l){
  closeLangMenu(true);
  if (l === LANG || !T[l]) return;
  LANG = l; store.set("lang", LANG);
  applyLang();
  buildProductSelect(); render();
  if ($("sheet").classList.contains("open")) { buildSheet(); setProg(""); }
}
function openLangMenu(){
  $("langMenu").hidden = false; $("langBtn").setAttribute("aria-expanded", "true");
  ($("langMenu").querySelector('[aria-checked="true"]') || $("langMenu").querySelector("button")).focus();
}
function closeLangMenu(focusBtn){
  if ($("langMenu").hidden) return;
  $("langMenu").hidden = true; $("langBtn").setAttribute("aria-expanded", "false");
  if (focusBtn) $("langBtn").focus();
}
$("langBtn").onclick = () => $("langMenu").hidden ? openLangMenu() : closeLangMenu(false);
document.querySelectorAll("#langMenu [data-lang]").forEach(b => b.onclick = () => setLang(b.dataset.lang));
document.addEventListener("click", e => { if (!$("langWrap").contains(e.target)) closeLangMenu(false); });
$("langMenu").addEventListener("keydown", e => {
  const items = [...$("langMenu").querySelectorAll("button")], i = items.indexOf(document.activeElement);
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); items[(i + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus(); }
  if (e.key === "Escape") { e.stopPropagation(); closeLangMenu(true); }
  if (e.key === "Tab") closeLangMenu(false);
});

/* ---------- 列数（PC とスマホで別々に記憶） ---------- */
const isNarrow = () => matchMedia("(max-width:820px)").matches;
const colKey = () => isNarrow() ? "colsM" : "colsP";
const colDef = () => isNarrow() ? (innerWidth < 500 ? 2 : 3) : Math.max(3, Math.min(8, Math.round(innerWidth / 210)));
function applyCols(){
  const n = store.get(colKey(), colDef());
  document.documentElement.style.setProperty("--cols", n);
  $("cVal").textContent = n;
}
function stepCols(d){
  const max = isNarrow() ? 5 : 10;
  store.set(colKey(), Math.max(1, Math.min(max, store.get(colKey(), colDef()) + d))); applyCols();
}
$("cMinus").onclick = () => stepCols(-1);
$("cPlus").onclick = () => stepCols(1);
addEventListener("resize", applyCols);

/* ---------- 収録弾の選択 ---------- */
const noHigh = p => p.cached && !p.count;   // 取得したが表示できるカードが1枚も無い弾
function buildSheet(){
  document.querySelectorAll(".seg [data-ed]").forEach(b => {
    const on = b.dataset.ed === sheetEd;
    b.classList.toggle("on", on); b.setAttribute("aria-checked", on);
  });
  const P = PROD[sheetEd];
  if (!P) { $("slist").innerHTML = `<p class="grp">${esc(t("loading"))}</p>`; return; }
  const chosen = new Set(sheetEd === ED && LOADED.length ? LOADED : store.get("sets." + sheetEd, []));
  const groups = [];
  P.list.forEach(p => {
    let g = groups.find(x => x.cat === p.cat);
    if (!g) groups.push(g = {cat: p.cat, items: []});
    g.items.push(p);
  });
  $("slist").innerHTML = groups.map(g => `<div class="grp">${esc(g.cat || t("other"))}</div>` + g.items.map(p => `
    <label class="row${noHigh(p) ? " off" : ""}">
      <input type="checkbox" value="${esc(p.code)}"${chosen.has(p.code) && !noHigh(p) ? " checked" : ""}${noHigh(p) ? " disabled" : ""}>
      <span class="nm">${esc(p.name)}</span>
      <span class="st${p.cached && p.count ? " ok" : ""}">${p.cached ? (p.count ? (STATIC ? esc(t("stCount")(p.count, p.high ?? p.count)) : t("stSaved")(p.count, esc(p.fetched_at), p.high ?? p.count)) : esc(t("stNone"))) : esc(t("stNot"))}</span>
      <span class="sub">${esc(p.code)}${p.date ? "｜" + esc(t("released")(p.date)) : ""}</span>
    </label>`).join("")).join("") || `<p class="grp">${esc(t("listFail"))}</p>`;
  updateQuick();
}
const checks = () => [...$("slist").querySelectorAll("input[type=checkbox]")];
// まとめて選ぶボタン：押すたびに、その弾のまとまりを入れる／外す（組み合わせ可）。今の選択に合うボタンは色を変えて示す
function groupOf(q){
  const P = PROD[sheetEd]; if (!P) return [];
  const ok = p => !noHigh(p);
  if (q === "latest") { const l = P.list.find(p => /BOOSTER/i.test(p.cat) && ok(p)); return l ? [l.code] : []; }
  if (q === "boosters") return P.list.filter(p => /BOOSTER/i.test(p.cat) && ok(p)).map(p => p.code);
  if (q === "promo") return P.list.filter(p => catRank(p.cat) === 3 && ok(p)).map(p => p.code);
  if (q === "cached") return P.list.filter(p => p.cached && ok(p)).map(p => p.code);
  return [];
}
function checkedSet(){ return new Set(checks().filter(c => c.checked).map(c => c.value)); }
function updateQuick(){
  const sel = checkedSet();
  const all = q => { const g = groupOf(q); return g.length > 0 && g.every(c => sel.has(c)); };
  const boostersOn = all("boosters");
  const state = {
    latest: all("latest") && !boostersOn,          // ブースターすべてを選んでいるときは「最新」は強調しない
    boosters: boostersOn,
    promo: all("promo"),
    cached: all("cached"),
    none: false,                                  // 「選択を解除」は操作だけのボタン
  };
  document.querySelectorAll(".quick [data-q]").forEach(b => b.setAttribute("aria-pressed", !!state[b.dataset.q]));
  $("selCount").textContent = t("selCount")(sel.size);
}
function quickSelect(q, force){
  const sel = checkedSet();
  if (q === "none") { checks().forEach(c => c.checked = false); updateQuick(); return; }
  const g = groupOf(q);
  const turnOn = force != null ? force : !g.every(c => sel.has(c));
  if (q === "latest" && turnOn) {                  // 「最新」を選ぶときは、ほかのブースターは外す
    const boosters = new Set(groupOf("boosters"));
    checks().forEach(c => { if (boosters.has(c.value)) c.checked = false; });
  }
  checks().forEach(c => { if (!c.disabled && g.includes(c.value)) c.checked = turnOn; });
  updateQuick();
}
document.querySelectorAll(".quick [data-q]").forEach(b => b.onclick = () => quickSelect(b.dataset.q));
$("slist").addEventListener("change", updateQuick);
async function switchSheetEd(ed){
  if (busy || ed === sheetEd) return;
  sheetEd = ed; buildSheet();
  try {
    await ensureProducts(ed);
    buildSheet();
    if (!store.get("sets." + ed, []).length && !(ed === ED && LOADED.length)) quickSelect("latest", true);
    setProg(STATIC && GEN[ed] ? t("dataDate")(GEN[ed]) : "");
  } catch(e) { setProg(t("listFail") + e.message, 0, true); }
}
document.querySelectorAll(".seg [data-ed]").forEach(b => b.onclick = () => switchSheetEd(b.dataset.ed));
function openSheet(){
  sheetEd = ED; buildSheet();
  $("sheet").classList.add("open"); document.body.classList.add("lock");
  setProg(STATIC && GEN[ED] ? t("dataDate")(GEN[ED]) : "");
}
function closeSheet(){ if (busy) return; $("sheet").classList.remove("open"); if (cur < 0) document.body.classList.remove("lock"); }
function setProg(text, ratio, err){ $("prog").textContent = text; $("prog").classList.toggle("err", !!err); $("pbar").style.width = ((ratio || 0) * 100) + "%"; }
$("openSets").onclick = openSheet;
$("sClose").onclick = closeSheet;
$("sheet").addEventListener("click", e => { if (e.target.id === "sheet") closeSheet(); });
$("sRefresh").onclick = async () => {
  setProg(t("refreshing"));
  try { await ensureProducts(sheetEd, true); buildSheet(); setProg(t("refreshed")); }
  catch(e){ setProg(t("refreshFail") + e.message, 0, true); }
};
$("sGo").onclick = async () => {
  const codes = checks().filter(c => c.checked).map(c => c.value);
  if (!codes.length) { setProg(t("needOne"), 0, true); return; }
  const ok = await loadSets(sheetEd, codes, $("refetch").checked);
  if (ok) { $("refetch").checked = false; closeSheet(); }
};

async function loadSets(ed, codes, refetch){
  busy = true; $("sGo").disabled = true;
  const failed = [];
  const P = PROD[ed] || {list: [], idx: {}};
  for (let i = 0; i < codes.length; i++) {
    const c = codes[i], key = ed + ":" + c;
    if (setData[key] && !refetch) continue;
    const p = P.list[P.idx[c]];
    setProg(t("step")(STATIC || (p && p.cached && !refetch) ? t("reading") : t("fetching"), c, i + 1, codes.length), i / codes.length);
    try {
      setData[key] = await getSet(ed, c, refetch);
      if (p) { p.cached = true; p.count = setData[key].cards.length; p.high = setData[key].cards.filter(isHigh).length; p.fetched_at = setData[key].fetched_at; }
    } catch(e) { failed.push(c + (LANG === "ja" ? "（" + e.message + "）" : " (" + e.message + ")")); }
  }
  busy = false; $("sGo").disabled = false;
  ED = ed; store.set("ed", ED);
  LOADED = codes.filter(c => setData[ed + ":" + c]);
  store.set("sets." + ed, LOADED);
  CARDS = LOADED.flatMap(c => setData[ed + ":" + c].cards).filter(c => ORDER.includes(c.rare));
  buildFilters(); render();
  if (CARDS.some(c => c.rare === "P")) ensurePromo(ed).then(() => { if (ED === ed) render(); });
  if (failed.length) { setProg(t("failed")(failed), 1, true); buildSheet(); return false; }
  setProg("", 1);
  return true;
}

/* ---------- 絞り込み ---------- */
function buildProductSelect(){
  const prev = $("product").value || store.get("product." + ED, "");
  const P = PROD[ED] || {idx: {}, name: {}};
  $("product").replaceChildren(new Option(t("allSets"), ""),
    ...LOADED.slice().sort((a, b) => (P.idx[a] ?? 999) - (P.idx[b] ?? 999)).map(c => new Option(`${c}｜${P.name[c] || ""}`, c)));
  $("product").value = LOADED.includes(prev) ? prev : "";
}
function buildFilters(){
  const counts = {};
  CARDS.forEach(c => counts[c.rare] = (counts[c.rare] || 0) + 1);
  const sep = document.createElement("button");
  const syncSep = () => { const on = NORMAL.every(r => active.has(r)); sep.classList.toggle("on", on); sep.setAttribute("aria-pressed", on); };
  sep.className = "chip grpchip"; sep.style.setProperty("--c", "#e8e8e8");
  sep.textContent = t("normalAll");
  sep.onclick = () => {
    const on = !NORMAL.every(r => active.has(r));
    NORMAL.forEach(r => on ? active.add(r) : active.delete(r));
    store.set("rare", [...active]); buildFilters(); render();
  };
  syncSep();
  $("chips").replaceChildren(...ORDER.flatMap(r => {
    const b = document.createElement("button");
    b.className = "chip" + (active.has(r) ? " on" : "");
    b.style.setProperty("--c", COLOR[r]);
    b.setAttribute("aria-pressed", active.has(r));
    b.innerHTML = `${r}<small>${counts[r] || 0}</small>`;
    b.onclick = () => {
      active.has(r) ? active.delete(r) : active.add(r);
      b.classList.toggle("on", active.has(r)); b.setAttribute("aria-pressed", active.has(r));
      store.set("rare", [...active]); syncSep(); render();
    };
    return r === NORMAL[0] ? [sep, b] : [b];
  }));
  $("product").value = "";
  buildProductSelect();
  $("setCount").hidden = !LOADED.length; $("setCount").textContent = LOADED.length;
}
$("sort").value = store.get("sort", "new");

/* ---------- 一覧 ---------- */
// プロモ：カード番号（例 hBP09-032）から元のカードの弾を調べる
function origOf(c){
  if (c.rare !== "P") return "";
  const code = (c.no.match(/^([A-Za-z]+\d*)-/) || [])[1];
  const P = PROD[ED];
  return code && P && P.name[code] ? `${P.name[code]}（${code}）` : "";
}
function cardEl(c, i){
  const el = document.createElement("button");
  el.className = "card"; el.dataset.i = i;
  el.innerHTML = `<div class="imgbox"><img loading="lazy" decoding="async" referrerpolicy="no-referrer" alt=""></div>
    <div class="cap"><span class="badge"></span><span class="nm"></span></div><div class="no"></div>`;
  const img = el.querySelector("img"); img.src = c.img; img.alt = c.name;
  const bd = el.querySelector(".badge"); bd.textContent = c.rare; bd.style.setProperty("--c", COLOR[c.rare] || "#ccc");
  el.querySelector(".nm").textContent = c.name;
  el.querySelector(".no").textContent = c.rare === "P" ? `${c.no}｜${t("promo")}` : `${c.no}｜${c.product}`;
  return el;
}
function showMore(){
  const frag = document.createDocumentFragment();
  const end = Math.min(view.length, shown + STEP);
  for (let i = shown; i < end; i++) frag.appendChild(cardEl(view[i], i));
  $("grid").appendChild(frag);
  shown = end;
  $("more").hidden = shown >= view.length;
}
/* ---------- 検索（ひらがな・カタカナ・ローマ字・英語名・カード番号） ---------- */
// 表記の違いをそろえる：全角半角・大文字小文字・カタカナ→ひらがな・空白や記号を除く
const norm = s => String(s || "").normalize("NFKC").toLowerCase()
  .replace(/[\u30a1-\u30f6]/g, ch => String.fromCharCode(ch.charCodeAt(0) - 0x60))
  .replace(/[\s・･·'’"“”.,\-_=＝!！?？+＋&＆/／()（）「」『』]/g, "");
// ローマ字をひらがなにする（例 kanata → かなた、pekora → ぺこら、suisei → すいせい）
const KANA = (() => {
  const t = {a:"あ",i:"い",u:"う",e:"え",o:"お"};
  const rows = {k:"かきくけこ",s:"さしすせそ",t:"たちつてと",n:"なにぬねの",h:"はひふへほ",m:"まみむめも",y:"や い ゆ いぇ よ",
    r:"らりるれろ",w:"わうぃう うぇを",g:"がぎぐげご",z:"ざじずぜぞ",d:"だぢづでど",b:"ばびぶべぼ",p:"ぱぴぷぺぽ",
    f:"ふぁふぃふふぇふぉ",v:"ゔぁゔぃゔゔぇゔぉ",j:"じゃじじゅじぇじょ",x:"ぁぃぅぇぉ"};
  const V = "aiueo";
  for (const [c, kana] of Object.entries(rows)) {
    const parts = c === "y" ? ["や","い","ゆ","いぇ","よ"] : c === "w" ? ["わ","うぃ","う","うぇ","を"]
      : c === "f" ? ["ふぁ","ふぃ","ふ","ふぇ","ふぉ"] : c === "v" ? ["ゔぁ","ゔぃ","ゔ","ゔぇ","ゔぉ"]
      : c === "j" ? ["じゃ","じ","じゅ","じぇ","じょ"] : [...kana];
    [...V].forEach((v, i) => t[c + v] = parts[i]);
  }
  Object.assign(t, {shi:"し",chi:"ち",tsu:"つ",tu:"つ",si:"し",ti:"ち",hu:"ふ",zi:"じ",di:"ぢ",du:"づ",nn:"ん","n'":"ん",
    sha:"しゃ",shu:"しゅ",she:"しぇ",sho:"しょ",cha:"ちゃ",chu:"ちゅ",che:"ちぇ",cho:"ちょ",ja:"じゃ",ju:"じゅ",jo:"じょ",
    tsa:"つぁ",thi:"てぃ",dhi:"でぃ",dyu:"でゅ",xtu:"っ",ltu:"っ","-":"ー"});
  for (const [c, k] of Object.entries({k:"き",g:"ぎ",s:"し",z:"じ",t:"ち",d:"ぢ",n:"に",h:"ひ",b:"び",p:"ぴ",m:"み",r:"り"}))
    for (const [v, y] of [["a","ゃ"],["u","ゅ"],["o","ょ"],["e","ぇ"]]) t[c + "y" + v] = k + y;
  return t;
})();
function romajiToKana(s){
  s = String(s || "").normalize("NFKC").toLowerCase();
  if (!/[a-z]/.test(s)) return "";
  let out = "", i = 0;
  while (i < s.length) {
    const c = s[i], n = s[i + 1];
    if (c >= "a" && c <= "z" && c === n && c !== "n" && !"aiueo".includes(c)) { out += "っ"; i++; continue; }
    if (c === "n" && n && !"aiueoy'n".includes(n)) { out += "ん"; i++; continue; }
    if (c === "n" && !n) { out += "ん"; i++; continue; }
    let hit = false;
    for (const len of [3, 2, 1]) {
      const k = s.substr(i, len);
      if (KANA[k]) { out += KANA[k]; i += len; hit = true; break; }
    }
    if (!hit) { out += c; i++; }
  }
  return out;
}
function matcher(raw){
  const q = norm(raw);
  if (!q) return null;
  const kana = norm(romajiToKana(raw));
  return c => {
    const hay = c._s || (c._s = norm(c.name) + "|" + norm(c.alt) + "|" + norm(c.no) + "|" + sourcesOf(c).map(x => norm(x.label) + norm(x.page)).join("|"));
    return hay.includes(q) || (kana && kana !== q && hay.includes(kana));
  };
}

function render(){
  const q = $("q").value.trim();
  const hit = matcher(q);
  const prod = $("product").value, sort = $("sort").value;
  store.set("product." + ED, prod); store.set("sort", sort);
  view = CARDS.filter(c => active.has(c.rare)
      && (!prod || c.product === prod)
      && (!hit || hit(c)));
  const loc = LANG === "ja" ? "ja" : "en";
  view.sort({
    new:  (a, b) => pi(a) - pi(b) || a.no.localeCompare(b.no) || rank(a.rare) - rank(b.rare),
    rare: (a, b) => rank(a.rare) - rank(b.rare) || pi(a) - pi(b) || a.no.localeCompare(b.no),
    name: (a, b) => a.name.localeCompare(b.name, loc) || pi(a) - pi(b),
  }[sort]);
  $("grid").replaceChildren(); shown = 0; showMore();
  const em = $("empty");
  em.hidden = view.length > 0;
  if (!LOADED.length) {
    em.innerHTML = `${esc(t("noSets"))}<br><button class="hbtn main" id="emptyPick">${esc(t("pickSets"))}</button>`;
    $("emptyPick").onclick = openSheet;
  } else em.textContent = t("noMatch");
  $("count").textContent = LOADED.length ? `${t("edShort")[ED]} · ${t("count")(view.length)}` : "";
  const nf = (DEFAULT_ON.some(r => !active.has(r)) || [...active].some(r => !DEFAULT_ON.includes(r)) ? 1 : 0) + (prod ? 1 : 0) + (q ? 1 : 0);
  $("fcount").hidden = !nf; $("fcount").textContent = nf;
}
$("more").onclick = showMore;
new IntersectionObserver(es => { if (es[0].isIntersecting && !$("more").hidden) showMore(); }, {rootMargin: "600px"}).observe($("more"));
$("grid").addEventListener("click", e => { const b = e.target.closest(".card"); if (b) openCard(+b.dataset.i, true); });
// 検索欄：入力欄そのものには一切手を加えない（日本語入力・フリック入力の変換を妨げないため）。
// 入力途中のかなでも少し待ってから絞り込む。キーボードの「検索」キーはフォームの送信として受け取る。
let qTimer;
const searchSoon = () => { clearTimeout(qTimer); qTimer = setTimeout(render, 250); };
const syncClear = () => { $("qClear").hidden = !$("q").value; };
$("q").addEventListener("input", () => { syncClear(); searchSoon(); });
$("q").addEventListener("compositionend", searchSoon);
$("q").addEventListener("keydown", e => {
  // Enter（変換の確定ではないもの）で検索してキーボードを閉じる
  if (e.key === "Enter" && !e.isComposing && e.keyCode !== 229) { clearTimeout(qTimer); render(); $("q").blur(); }
});
$("qClear").addEventListener("click", () => {
  const q = $("q");
  q.value = ""; syncClear(); render();
  q.blur(); q.focus();          // iPhone：スクリプトで消したあと日本語キーボードが入力できなくなる不具合への対策
});
$("product").addEventListener("change", render);
$("sort").addEventListener("change", render);
$("ftoggle").onclick = () => $("ftoggle").setAttribute("aria-expanded", $("hdr").classList.toggle("show"));

/* ---------- 拡大表示 ---------- */
function openCard(i, push){
  if (!view.length) return;
  cur = (i + view.length) % view.length;
  const c = view[cur];
  $("mImg").src = c.img; $("mImg").alt = c.name;
  $("mRare").textContent = c.rare; $("mRare").style.setProperty("--c", COLOR[c.rare] || "#ccc");
  $("mName").textContent = c.name;
  $("mNo").textContent = c.no;
  $("mAlt").textContent = c.alt || "";
  $("mProd").textContent = t("setOf")((PROD[ED] && PROD[ED].name[c.product]) || c.product);
  $("mOrig").textContent = origOf(c) ? t("orig")(origOf(c)) : "";
  renderSources(c);
  $("modal").scrollTop = 0;
  $("mLink").href = c.id ? `${SITE[ED]}/cardlist/?id=${encodeURIComponent(c.id)}` : `${SITE[ED]}/cardlist/`;
  $("mPos").textContent = `${cur + 1} / ${view.length}`;
  [cur - 1, cur + 1].forEach(j => { const v = view[(j + view.length) % view.length]; if (v) { const im = new Image(); im.referrerPolicy = "no-referrer"; im.src = v.img; } });
  if (!$("modal").classList.contains("open")) {
    $("modal").classList.add("open"); document.body.classList.add("lock");
    if (push) { try { history.pushState({card: 1}, ""); } catch(e){} }
  }
}
function renderSources(c){
  const box = $("mSrc");
  if (c.rare !== "P") { box.hidden = true; return; }
  box.hidden = false;
  const list = sourcesOf(c);
  const P = PROMO[ED];
  const same = CARDS.filter(x => x.rare === "P" && x.no === c.no).length;
  let body;
  if (list.length) {
    body = "<ul>" + list.map(x => {
      const name = esc(x.label || x.page || "");
      const page = x.page && x.page !== x.label ? ` <small>（${esc(x.page)}）</small>` : "";
      const link = x.url && /^https:\/\//.test(x.url) ? `<a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${name}</a>` : name;
      return `<li>${link}${page}${x.manual ? ` <small>· ${esc(t("srcManual"))}</small>` : ""}</li>`;
    }).join("") + "</ul>" + (same > 1 ? `<div class="note">${esc(t("srcAmbiguous"))}</div>` : "");
  } else {
    body = `<div class="note">${esc(P && P.updating ? t("srcUpdating") : t("srcNone"))}</div>`;
  }
  box.innerHTML = `<b>${esc(t("srcTitle"))}</b>` + body;
  if (!P) ensurePromo(ED).then(() => { if (view[cur] === c) renderSources(c); });
}
function closeCard(fromPop){
  if (!$("modal").classList.contains("open")) return;
  $("modal").classList.remove("open"); document.body.classList.remove("lock");
  const el = $("grid").querySelector(`.card[data-i="${cur}"]`);
  if (el) el.scrollIntoView({block: "nearest"});
  cur = -1;
  if (!fromPop) { try { if (history.state && history.state.card) history.back(); } catch(e){} }
}
addEventListener("popstate", () => closeCard(true));        // スマホの「戻る」で閉じる
$("mClose").onclick = () => closeCard(false);
$("mPrev").onclick = () => openCard(cur - 1);
$("mNext").onclick = () => openCard(cur + 1);
$("modal").addEventListener("click", e => { if (e.target.id === "modal") closeCard(false); });
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && $("upd").classList.contains("open")) { closeUpd(); return; }
  if (e.key === "Escape" && $("sheet").classList.contains("open")) { closeSheet(); return; }
  if (cur < 0) return;
  if (e.key === "Escape") closeCard(false);
  if (e.key === "ArrowLeft") openCard(cur - 1);
  if (e.key === "ArrowRight") openCard(cur + 1);
});
let sx = null, sy = 0;                                         // スワイプで前後へ・下へで閉じる
$("modal").addEventListener("touchstart", e => { const p = e.touches[0]; sx = p.clientX; sy = p.clientY; }, {passive: true});
$("modal").addEventListener("touchend", e => {
  if (sx == null || cur < 0) return;
  const p = e.changedTouches[0], dx = p.clientX - sx, dy = p.clientY - sy;
  sx = null;
  if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.5) openCard(cur + (dx < 0 ? 1 : -1));
  else if (dy > 90 && Math.abs(dy) > Math.abs(dx) * 1.5 && $("modal").scrollTop <= 0) closeCard(false);
}, {passive: true});

/* ---------- カードリストの更新（公開版：ボタンから GitHub の更新処理を直接動かす） ---------- */
// トークンは持ち主の端末の localStorage にだけ置く（公開ページ・リポジトリには一切含めない）
const GH = (() => {
  const m = location.hostname.match(/^([a-z0-9-]+)\.github\.io$/i);
  const repo = location.pathname.split("/").filter(Boolean)[0];
  return m && repo ? {repo: `${m[1]}/${repo}`, run: `https://github.com/${m[1]}/${repo}/actions/workflows/update.yml`} : null;
})();
const GH_API = "https://api.github.com";
const ghTok = () => store.get("ghToken", "");
function ghFetch(path, opt = {}, tok = ghTok()){
  return fetch(GH_API + path, {...opt, cache: "no-store", headers: {
    "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "Authorization": "Bearer " + tok,
    ...(opt.body ? {"Content-Type": "application/json"} : {})}});
}
function ghErr(status){ return t(status === 401 ? "uE401" : status === 403 ? "uE403" : status === 404 ? "uE404" : "uEnet") + (status > 0 && ![401,403,404].includes(status) ? ` (HTTP ${status})` : ""); }

function toast(html, err, sticky){
  $("toastMsg").innerHTML = html; $("toast").classList.toggle("err", !!err); $("toast").hidden = false;
  clearTimeout(toast.tm); if (!sticky) toast.tm = setTimeout(() => $("toast").hidden = true, 9000);
}
$("toastX").onclick = () => $("toast").hidden = true;

async function reloadData(){
  [PROD, setData, PROMO].forEach(o => Object.keys(o).forEach(k => delete o[k]));
  await ensureProducts(sheetEd); buildSheet();
  if (sheetEd !== ED) await ensureProducts(ED);
  if (LOADED.length) await loadSets(ED, LOADED.filter(c => c in PROD[ED].idx), false);
  return GEN[ED] || GEN[sheetEd] || "";
}
$("sReload").addEventListener("click", async () => {
  if (busy) return;
  setProg(t("loading"));
  try { setProg(t("reloaded")(await reloadData()), 1); }
  catch(e) { setProg(t("listFail") + e.message, 0, true); }
});

function openUpd(msg){
  $("uBody").innerHTML = t("uBody")(esc(GH.repo), esc(GH.run));
  $("uTok").value = ""; $("uMsg").textContent = msg || (ghTok() ? t("uSet") : "");
  $("uMsg").style.color = msg ? "" : "var(--sub)";
  $("uDel").hidden = !ghTok();
  $("upd").classList.add("open");
}
const closeUpd = () => $("upd").classList.remove("open");
$("uCancel").onclick = closeUpd;
$("upd").addEventListener("click", e => { if (e.target === $("upd")) closeUpd(); });
$("uDel").onclick = () => {
  try { localStorage.removeItem("holocaHR.ghToken"); } catch(e){}
  showUpdBtn(); openUpd(); $("uMsg").textContent = t("uDeleted");
};
// 更新ボタンは、許可された端末（トークンを登録済み）にだけ出す。登録は ?admin を付けて開いたときだけ受け付ける
const ADMIN = new URLSearchParams(location.search).has("admin");
function showUpdBtn(){ $("ghUpdate").hidden = !(GH && (ghTok() || ADMIN)); }
$("uSave").onclick = async () => {
  const tok = $("uTok").value.trim() || ghTok();
  if (!tok) { $("uMsg").style.color = ""; $("uMsg").textContent = t("uNeed"); return; }
  $("uSave").disabled = true;
  const r = await startUpdate(tok);
  $("uSave").disabled = false;
  if (r === true) { $("uTok").value = ""; closeUpd(); showUpdBtn(); }
  else { $("uMsg").style.color = ""; $("uMsg").textContent = r; }
};
$("ghUpdate").addEventListener("click", async () => {
  if (store.get("upd", null)) { toast(esc(t("uStart"))); return; }       // 実行中なら二重に動かさない
  if (!ghTok()) return openUpd();
  const r = await startUpdate(ghTok());
  if (r !== true) openUpd(r);
});

// 更新処理（GitHub Actions のワークフロー）を動かす。成功なら true、失敗ならエラー文
async function startUpdate(tok){
  const t0 = Date.now();
  let res;
  try { res = await ghFetch(`/repos/${GH.repo}/actions/workflows/update.yml/dispatches`, {method: "POST", body: JSON.stringify({ref: "main"})}, tok); }
  catch(e) { return ghErr(0); }
  if (!res.ok) return ghErr(res.status);
  store.set("ghToken", tok);                         // 更新を始められたトークンだけを、この端末に保存する
  store.set("upd", {t0});
  toast(esc(t("uStart")), false, true);
  watchUpdate();
  return true;
}
// 実行状況を10秒ごとに確かめ、終わったら最新のデータを読み込み直す（ページを開き直しても続きから見守る）
async function watchUpdate(){
  if (watchUpdate.on) return; watchUpdate.on = true;
  const st = store.get("upd", null);
  try {
    while (st) {
      if (Date.now() - st.t0 > 45 * 60e3) { toast(t("uLost")(esc(GH.run)), true, true); break; }
      let run = null;
      try {
        const r = await ghFetch(`/repos/${GH.repo}/actions/workflows/update.yml/runs?event=workflow_dispatch&per_page=5`);
        if (r.status === 401 || r.status === 403 || r.status === 404) { toast(esc(ghErr(r.status)), true, true); break; }
        if (r.ok) run = ((await r.json()).workflow_runs || []).find(x => Date.parse(x.created_at) >= st.t0 - 120e3) || null;
      } catch(e) {}
      if (run && run.status === "completed") {
        if (run.conclusion !== "success") { toast(t("uFail")(esc(run.html_url)), true, true); break; }
        toast(esc(t("uDone")), false, true);
        await new Promise(r => setTimeout(r, 8000));       // 公開サイトへの反映を少し待つ
        try { toast(esc(t("uShown")(await reloadData()))); } catch(e) { toast(esc(t("listFail") + e.message), true, true); }
        break;
      }
      if (run) toast(esc(t("uWait")(Math.max(0, Math.round((Date.now() - st.t0) / 60e3)))), false, true);
      await new Promise(r => setTimeout(r, watchUpdate.every || 10000));
    }
  } finally {
    try { localStorage.removeItem("holocaHR.upd"); } catch(e) {}
    watchUpdate.on = false;
  }
}

/* ---------- 起動 ---------- */
if (STATIC) {
  showUpdBtn();
  if (GH && store.get("upd", null) && ghTok()) watchUpdate();
  if (GH && ADMIN && !ghTok()) openUpd();
  $("sReload").hidden = false;
  $("sRefresh").hidden = true;
  $("refetch").closest("label").hidden = true;
  document.querySelector('.quick [data-q="cached"]').hidden = true;
}
applyLang(); applyCols();
(async () => {
  render();
  try { await ensureProducts(ED); }
  catch(e) { openSheet(); setProg(t("listFail") + e.message, 0, true); return; }
  const saved = store.get("sets." + ED, []).filter(c => c in PROD[ED].idx);
  if (saved.length) { await loadSets(ED, saved, false); }
  else {
    openSheet();
    quickSelect("latest", true);
    setProg(STATIC ? t("pick") : t("pickSrv"));
  }
})();
}
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
