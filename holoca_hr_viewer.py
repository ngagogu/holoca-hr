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
import base64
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
    for name in ICONS:
        (out / name).write_bytes(icon_bytes(name))
    (out / "manifest.webmanifest").write_text(json.dumps(MANIFEST, ensure_ascii=False, indent=1), encoding="utf-8")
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
            elif u.path.lstrip("/") in ICONS:
                self._send(200, icon_bytes(u.path.lstrip("/")), "image/png")
            elif u.path == "/manifest.webmanifest":
                self._send(200, json.dumps(MANIFEST, ensure_ascii=False).encode("utf-8"), "application/manifest+json")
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


# ---------- ホーム画面用のアイコン（オリジナルの図柄。公式のロゴやキャラクターは使っていない） ----------
ICONS = {
    "apple-touch-icon.png": """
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""",
    "icon-192.png": """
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""",
    "icon-512.png": """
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
RU5ErkJggg==""",
}
MANIFEST = {
    # start_url は付けない：ホーム画面に追加したときのアドレス（?admin 付きなど）がそのまま開くように
    "name": "ホロカ ハイレア ビューア", "short_name": "ホロカHR",
    "display": "standalone", "background_color": "#0f1117", "theme_color": "#0f1117",
    "icons": [{"src": "icon-192.png", "sizes": "192x192", "type": "image/png"},
              {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}],
}


def icon_bytes(name):
    return base64.b64decode("".join(ICONS[name].split()))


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
<link rel="apple-touch-icon" href="apple-touch-icon.png">
<link rel="icon" type="image/png" sizes="192x192" href="icon-192.png">
<link rel="manifest" href="manifest.webmanifest">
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
    uBody: (repo, run) => `<p>このボタンで更新を始めるには、GitHubの「トークン」を<b>この端末に一度だけ</b>登録します。トークンはこの端末のブラウザの中にだけ保存され、公開ページやリポジトリには書き込まれません。使えるのはリポジトリ（${repo}）の持ち主だけです。更新ボタンは、末尾に ?admin を付けたアドレスで開いたときだけ表示されます。</p>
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
    uBody: (repo, run) => `<p>To start updates from this button, register a GitHub <b>token on this device once</b>. It is stored only in this browser and is never written to the public page or the repository. Only the owner of ${repo} can use it. The update button appears only when the page is opened with ?admin at the end of the address.</p>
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
// 更新ボタンは ?admin を付けて開いたときだけ出す（普段のアドレスでは、登録済みの端末でも出さない）
const ADMIN = new URLSearchParams(location.search).has("admin");
function showUpdBtn(){ $("ghUpdate").hidden = !(GH && ADMIN); }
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
  if (GH && ADMIN && store.get("upd", null) && ghTok()) watchUpdate();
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
