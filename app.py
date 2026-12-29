"""AB Scrapbook ダッシュボードの公開用アプリ(Streamlit)。

役割:
  1. GitHub の非公開リポジトリ(`abscrapbook-data`)から記事一覧(latest.json)を取得して表示
  2. 保存・フォルダ移動・削除の操作を、GitHub の非公開リポジトリ(`abscrapbook-inbox`)への
     指示ファイル書き込みとして送信する(実際の反映は次にスマホでAB Scrapbookを開いたとき)

AB Workout ダッシュボード(`../../ワークアウトダッシュボード/dashboard/app.py`)と違い、こちらは
保存・移動・削除という書き込み操作が要るため、`view.html` + JS埋め込み方式ではなく、
素のStreamlitウィジェット(selectbox・button・popover等)で組んでいる
(実装計画フェーズ3の決定どおり)。見た目は、`key`を付けた部品に付くクラス(`st-key-…`)を
手がかりに`theme.css`で整えている。書き込み用トークンは常にサーバー側(このスクリプト)だけが持ち、
ブラウザ・ブックマークレットには一切渡さない。

ローカルで動かす場合:
  cd dashboard
  streamlit run app.py
  (GitHub の設定が無いときは、自動的に ../sample-data/latest.json を表示する)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import importlib
import json
import os
import random
import re
import time
import unicodedata
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from html import escape
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import streamlit as st
import streamlit.components.v1 as components

import github_client

# 公開先(Streamlit Cloud)は、更新を反映してもサーバーを動かしたままにするので、読み込み済みの
# モジュールが古いまま残り、app.pyだけが新しくなって起動できないことがある。ファイルと食い違っていたら読み直す。
if getattr(github_client, "LOADED_MTIME", None) != os.path.getmtime(github_client.__file__):
    importlib.reload(github_client)

from github_client import RepoConfig, commit_files, get_json, list_json, put_json  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
# ローカル開発時は dashboard/ の1つ上(プロジェクト直下)、
# 公開用リポジトリでは app.py と同じ階層に sample-data/ を置く運用なので両方を探す。
SAMPLE_CANDIDATES = [
    os.path.join(HERE, "..", "sample-data", "latest.json"),
    os.path.join(HERE, "sample-data", "latest.json"),
]
DATA_PATH = "latest.json"
# 公開先のサーバーの時間帯に関係なく、日付は日本時間で出す。
JST = timezone(timedelta(hours=9))
# 記事のサムネイル画像URL・リンク切れ判定。スマホアプリではなく巡回スクリプト(`../enricher/`、
# データ用リポジトリのGitHub Actionsで毎日実行)が作る別ファイルで、URLをキーにしている。
# 無くても動く(サムネイル・リンク切れ表示が出ないだけ)。
ENRICH_PATH = "enrich.json"
ENRICH_SAMPLE_CANDIDATES = [os.path.join(os.path.dirname(p), "enrich.json") for p in SAMPLE_CANDIDATES]

DELETE_COOLDOWN_SEC = 1.0
CONFIRM_TIMEOUT_SEC = 10.0
CONFIRM_MIN_SEC = 0.6
NOTICE_ICONS = {"error": ":material/error:", "warning": ":material/warning:", "success": ":material/check_circle:"}

FOLDER_ALL = "__all__"
FOLDER_UNCLASSIFIED = "__unclassified__"
# PCで作り、まだスマホに取り込まれていないフォルダ。idが無いので名前で指す。
FOLDER_NEW_PREFIX = "new:"
COMMANDS_DIR = "commands"
VIEW_CARDS = "カード"
VIEW_LEDGER = "台帳"

# :material/...: の記号は単色でしか出ないため、拡張機能・スマホアプリと同じ絵柄の画像を使う。
FAVICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "favicon.png")
st.set_page_config(page_title="スクラップブックダッシュボード", page_icon=FAVICON, layout="wide", initial_sidebar_state="collapsed")

# 上の表紙にフォルダのしおりを並べ、下に記事を4列で敷き詰める。
# 配色はスマホアプリ(ABScrapbook の values/colors.xml・values-night/colors.xml)にそろえている。
# ただしダークの面の色は、PCの大きな画面だとカードと背景の境目が見えないため、アプリより明るくしている。
# カードの縁(edge)は、ライト・ダークとも背景との境目がはっきりする濃さにしている。
# 選択中を示すのは橙の塗り(sel)だけにし、ほかの用途に使わない。
PALETTE = {
    "light": {
        "cover-start": "#B8562C", "cover-end": "#74282A", "on-cover": "#FFFFFF",
        "cover-field": "rgba(58,14,10,.42)", "cream": "#FFF6E4", "on-cream": "#5C1F1C",
        "sel": "#F0A877", "on-sel": "#4A1C0C",
        "ground": "#F8EEE5", "surface": "#FFFFFF", "field": "#F8EEE5", "float": "#FFFBF7",
        "ink": "#241815", "ink-2": "#6B5A52", "line": "#E3D3C7", "edge": "#CDB6A7", "outline": "#8F7A6E", "icon-bg": "transparent",
        "primary": "#8A3A2E", "danger": "#A8001F", "on-danger": "#FFFFFF",
        "shadow": "0 6px 24px rgba(58,14,10,.22)", "scheme": "light",
    },
    "dark": {
        "cover-start": "#83401F", "cover-end": "#481A1C", "on-cover": "#FFFFFF",
        "cover-field": "rgba(20,6,4,.42)", "cream": "#FFDCC8", "on-cream": "#4A1C0C",
        "sel": "#F0A877", "on-sel": "#4A1C0C",
        "ground": "#15100E", "surface": "#2B211D", "field": "#3A2E29", "float": "#352A25",
        "ink": "#EEE2DB", "ink-2": "#B9A79E", "line": "#4D3E37", "edge": "#55453D", "outline": "#8C7A71", "icon-bg": "#EEE2DB",
        "primary": "#F0A877", "danger": "#FF9DAA", "on-danger": "#4D0005",
        "shadow": "0 6px 24px rgba(0,0,0,.6)", "scheme": "dark",
    },
}

# アプリアイコンと同じ、重なった2枚のしおり(ic_launcher_foreground.xml の図形)。
BRAND_MARK = "data:image/svg+xml," + quote(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="33 28 40 50">'
    '<path fill="#F0A877" d="M44,29H67A5,5 0 0 1 72,34V69.5L66,65.5V40A5,5 0 0 0 61,35H39.5A5,5 0 0 1 44,29Z"/>'
    '<path fill="#FFF6E4" d="M39,39H57A5,5 0 0 1 62,44V75.5A1.8,1.8 0 0 1 59,77L48,68.5L37,77'
    'A1.8,1.8 0 0 1 34,75.5V44A5,5 0 0 1 39,39Z"/></svg>'
)


def read_asset(name: str) -> str:
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


def run_js(name: str, seq: int | None = None) -> None:
    """高さ0のiframeからスクリプトを動かす(StreamlitにはJavaScriptを動かす正式な部品が無いため)。

    seqはそのたびに変わる値。生成HTMLが前回と同じだとiframeが作り直されず、2回目が動かない。
    """
    script = read_asset(name)
    if seq is not None:
        script = script.replace("__SEQ__", str(seq))
    components.html(f"<script>\n{script}</script>", height=0)


def build_theme_css(theme_mode: str) -> str:
    palette = PALETTE["dark" if theme_mode == "ダーク" else "light"]
    variables = " ".join(f"--{k}: {v};" for k, v in palette.items())
    return f"<style>:root {{ {variables} }}{read_asset('theme.css').replace('__BRAND_MARK__', BRAND_MARK)}</style>"


def keep_choice(key: str, default, options=None):
    """選択部品の値を、部品を描く前に決め直して返す。

    選択肢の表示に件数が入っているため、移動や削除で件数が変わるとStreamlitは別の部品とみなし、
    選択が初期値に戻ることがある。毎回セッションへ入れ直して、選んだ値を保つ。
    """
    value = st.session_state.get(key, default)
    if options is not None and value not in options:
        value = default
    st.session_state[key] = value
    return value


st.markdown(build_theme_css(keep_choice("theme_mode", "ライト")), unsafe_allow_html=True)


# ---- GitHub 連携の設定 ----

def _repo_cfg(section: str) -> RepoConfig | None:
    """[section] の設定を返す。secrets が無い/不完全なら None(エラーではなく「まだ繋いでいない」状態)。"""
    try:
        cfg = st.secrets[section]
    except Exception:
        return None
    if not cfg.get("repo") or not cfg.get("token"):
        return None
    return RepoConfig(repo=cfg["repo"], token=cfg["token"].strip(), branch=cfg.get("branch", "main"))


def data_cfg() -> RepoConfig | None:
    return _repo_cfg("github_data")


def inbox_cfg() -> RepoConfig | None:
    return _repo_cfg("github_inbox")


@st.cache_data(ttl=60, show_spinner=False)
def fetch_data(cfg: RepoConfig) -> dict:
    data, _sha = get_json(cfg, DATA_PATH)
    if data is None:
        raise RuntimeError(
            "まだ記事データがアップロードされていません。スマホでAB Scrapbookを一度起動してください"
        )
    return data


@st.cache_data(ttl=600, show_spinner=False)
def fetch_enrich(cfg: RepoConfig) -> dict:
    data, _sha = get_json(cfg, ENRICH_PATH)
    return (data or {}).get("items", {})


RETRY_AFTER_FAILURE_SEC = 60


@st.cache_resource
def last_fetched() -> dict:
    """最後に取れたデータと、最後に失敗した時刻。GitHubの不調中も一覧を出し続けるために使う。"""
    return {}


def fetch_or_last(name: str, fetch, cfg: RepoConfig):
    """fetch(cfg)の結果を返す。失敗したら前回分(無ければNone)を返し、しばらくは取り直さない。

    st.cache_dataは失敗を覚えないので、これが無いと障害中は操作のたびに時間切れまで待たされる。
    """
    state = last_fetched().setdefault(name, {})
    if time.time() - state.get("failed_at", 0) >= RETRY_AFTER_FAILURE_SEC:
        try:
            state["data"] = fetch(cfg)
            state.pop("failed_at", None)
            state.pop("error", None)
        except Exception as e:
            state["failed_at"], state["error"] = time.time(), error_text(e)
    return state.get("data"), state.get("error")


def error_text(e: Exception) -> str:
    """画面に出す短い理由。例外の文にはリポジトリ名やトークンが入ることがあるので、そのまま出さない。"""
    code = getattr(getattr(e, "response", None), "status_code", None)
    if code in (401, 403):
        return f"HTTP {code}。トークンの期限・権限か、回数制限を確認してください"
    if code:
        return f"HTTP {code}"
    if type(e) is RuntimeError:  # このアプリが書いた文だけ通す
        return str(e)
    return type(e).__name__


def load_enrich(source: str) -> dict:
    """URL → {"image": 画像URL, "desc": 説明文, "dead": リンク切れか} の辞書。取れなければ空(表示が減るだけ)。"""
    cfg = data_cfg()
    if source == "GitHub" and cfg is not None:
        return fetch_or_last("enrich", fetch_enrich, cfg)[0] or {}
    for path in ENRICH_SAMPLE_CANDIDATES:
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f).get("items", {})
        except FileNotFoundError:
            continue
    return {}


def load_data() -> tuple[dict, str]:
    cfg = data_cfg()
    if cfg is not None:
        data, error = fetch_or_last("data", fetch_data, cfg)
        if data is None:
            # 見本の記事に切り替えると、見本への移動・削除が本物の指示として送られてしまうので、ここで止める。
            st.error(f"記事データを取得できませんでした。1分ほどおいて再読み込みしてください({error})")
            st.stop()
        if error:
            notify("warning", f"GitHubに接続できないため、前回取得した記事を表示しています({error})", toast=False)
        return data, "GitHub"
    for sample_path in SAMPLE_CANDIDATES:
        try:
            with open(sample_path, encoding="utf-8") as f:
                return json.load(f), "サンプルデータ(ローカル)"
        except FileNotFoundError:
            continue
    st.error(
        "GitHubの接続設定(secrets)がまだ登録されていません。\n\n"
        "デプロイ先アプリの **Settings → Secrets** に `[github_data]` "
        "(`repo`・`branch`・`token`)を設定してください。手順は `デプロイ手順.md` の「3. アプリを公開する」を参照してください。"
    )
    st.stop()


def say(text: str, icon: str, duration: str = "short") -> None:
    """右下の通知をためる。小窓(st.dialog)の中のコールバックから直接出すと、Streamlitが画面全体を消してしまうため。"""
    st.session_state.setdefault("toasts", []).append((text, icon, duration))


def flush_toasts() -> None:
    for text, icon, duration in st.session_state.pop("toasts", []):
        st.toast(text, icon=icon, duration=duration)


def notify(kind: str, text: str, toast: bool = True) -> None:
    """知らせを、次に画面を描くとき表紙の下に出す(操作のコールバックの中からでも同じ場所に出すため)。"""
    st.session_state.setdefault("notices", []).append((kind, text))
    if toast:
        # 一覧を下まで送っていると表紙の下は見えないので、固定位置の通知でも知らせる。
        say(text, icon=NOTICE_ICONS[kind], duration="long" if kind == "error" else "short")


def send_commands(commands: list[dict]) -> list[str] | None:
    """`abscrapbook-inbox` に命令ファイルを書き込み、そのパスを返す。送れなければ None。

    ファイル名の先頭はタイムスタンプ(ミリ秒)にして、Android側(`InboxProcessor`)が
    名前の昇順=古い順に処理できるようにしている。2件以上は1つのコミットにまとめ、途中までで止まらないようにする。
    """
    cfg = inbox_cfg()
    if cfg is None:
        notify(
            "error",
            "PCからの保存・移動・削除には、ダッシュボードのSecretsに`[github_inbox]`の設定が必要です。"
            "詳しくは「デプロイ手順.md」を参照してください。"
        )
        return None
    now = int(time.time() * 1000)
    files = {f"{COMMANDS_DIR}/{now + i}-{uuid.uuid4().hex[:8]}.json": c for i, c in enumerate(commands)}
    try:
        if len(files) == 1:
            path, command = next(iter(files.items()))
            put_json(cfg, path, command, f"ダッシュボードからの指示: {command['type']}")
        else:
            commit_files(cfg, files, f"ダッシュボードからの指示: {commands[0]['type']} {len(files)}件")
    except Exception as e:
        notify("error", f"指示を送信できませんでした({error_text(e)})。少しおいてもう一度お試しください")
        return None
    inbox = inbox_store()["commands"]
    for path, command in files.items():
        inbox[path.rsplit("/", 1)[1]] = {"command": command, "gone_at": None}
    return list(files)


INBOX_REFRESH_SEC = 60


@st.cache_resource
def inbox_store() -> dict:
    """送信済みで、まだ`latest.json`に反映されていない指示。{ファイル名: {"command", "gone_at"}}。

    指示はスマホが取り込むまで`latest.json`に反映されない。これを一覧に重ねて見せないと、
    再読み込みしたときに、片付けた記事が元のフォルダに戻って見える。
    """
    return {"commands": {}, "checked_at": 0.0}


def pending_commands(generated_at: str) -> list[dict]:
    """未反映の指示を古い順に返す。generated_atは`latest.json`が作られた時刻(UTC)。"""
    store, cfg = inbox_store(), inbox_cfg()
    if cfg is None:
        return []
    known = store["commands"]
    if time.time() - store["checked_at"] >= INBOX_REFRESH_SEC:
        store["checked_at"] = time.time()
        try:
            found = list_json(cfg, COMMANDS_DIR)
        except Exception:
            found = None  # 読めないときは、分かっている分だけで続ける
        if found is not None:
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
            for name, command in found.items():
                known[name] = {"command": command, "gone_at": None}
            for name in known.keys() - found.keys():
                known[name]["gone_at"] = known[name]["gone_at"] or now
    # スマホが取り込んで消した指示も、そのあとに作られたlatest.jsonが届くまでは重ね続ける。
    for name in [n for n, e in known.items() if e["gone_at"] and generated_at[:19] > e["gone_at"]]:
        del known[name]
    return [known[name]["command"] for name in sorted(known)]


def format_date(saved_at_millis: int) -> str:
    return datetime.fromtimestamp(saved_at_millis / 1000, tz=JST).strftime("%Y/%m/%d")


def is_web_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return False


@lru_cache(maxsize=20000)
def site_domain(url: str) -> str:
    if not is_web_url(url):
        return ""
    host = urlsplit(url).hostname or ""
    return host[4:] if host.startswith("www.") else host


# サイト名(siteName)が入っている記事は全体の1%未満のため、URLから必ず作れるドメイン名とアイコンを
# 「どこの記事か」の手がかりにしている。アイコンのURLは毎日の巡回(enricher)が集めたもの。
@st.cache_data(show_spinner=False, max_entries=2)
def collect_icons(_enrich: dict, stamp: tuple) -> dict[str, str]:
    icons: dict[str, str] = {}
    for url, info in _enrich.items():
        if info.get("icon"):
            icons.setdefault(site_domain(url), info["icon"])
    return icons


@lru_cache(maxsize=4096)
def letter_icon(domain: str) -> str:
    """アイコンの無いサイトに使う、頭文字の札(dataのURL)。色はサイトごとに決まる。"""
    hue = int(hashlib.md5(domain.encode()).hexdigest(), 16) % 360
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="6" fill="hsl({hue},35%,42%)"/>'
        f'<text x="16" y="22.5" font-family="sans-serif" font-size="19" font-weight="700" text-anchor="middle" fill="#fff">{escape(domain[:1].upper())}</text></svg>'
    )
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def icon_url(domain: str) -> str:
    return site_icons.get(domain) or letter_icon(domain)


# 記事の中身と関係なく、どこから来たかを表すだけの目印。enricher/enrich.py とそろえる。
TRACKING_PARAMS = re.compile(r"(utm_[^=]*|source_utm|ref|ncid|gclid|fbclid|yclid|mc_cid|mc_eid)(=.*)?", re.IGNORECASE)


def without_tracking(url: str) -> str:
    """`?ref=rss` のような目印を外したURL。保存版が、外したURLの方にだけあることがある。"""
    parts = urlsplit(url)
    kept = [p for p in parts.query.split("&") if p and not TRACKING_PARAMS.fullmatch(p)]
    return urlunsplit(parts._replace(query="&".join(kept)))


def wayback_url(url: str, saved_at_millis: int) -> str:
    # 保存日を指定すると、Wayback Machineがその日に一番近い保存版へ転送してくれる。
    stamp = datetime.fromtimestamp(saved_at_millis / 1000, tz=timezone.utc).strftime("%Y%m%d")
    return f"https://web.archive.org/web/{stamp}/{url}"


def saved_year_month(saved_at_millis: int) -> tuple[int, int]:
    dt = datetime.fromtimestamp(saved_at_millis / 1000, tz=JST)
    return dt.year, dt.month


def is_raw_url(title: str) -> bool:
    return title.startswith(("http://", "https://"))


def display_title(a: dict) -> str:
    """画面に出す題名。

    題名がドメインだけの記事は、何の記事か見当がつくようにURLの続きを足す。
    題名がURLそのままの記事は、読む役に立たない先頭のhttps://などを外す。
    """
    title = a["title"].strip()
    if is_raw_url(title):
        return re.sub(r"^https?://(www\.)?", "", title)
    if title and title.lower().removeprefix("www.") == site_domain(a["url"]):
        path = unquote(urlsplit(a["url"]).path).strip("/")
        return f"{title}/{path}" if path else title
    return title


KATAKANA_TO_HIRAGANA = str.maketrans({c: c - 0x60 for c in range(0x30A1, 0x30F7)})


@lru_cache(maxsize=20000)
def fold(text: str) -> str:
    """検索用に、全角と半角・大文字と小文字・カタカナとひらがなの違いを無くす。"""
    return unicodedata.normalize("NFKC", text).lower().translate(KATAKANA_TO_HIRAGANA)


def word_hit(word: str, haystack: str) -> bool:
    """部分一致。ただし短い英字の語は、「AI」が「mail」に当たるような無関係な一致を外す。"""
    if word.isascii() and word.isalpha() and len(word) <= 3:
        # 3文字は語の先頭だけを見る(「mac」で「MacBook」も探せるように)。
        tail = r"(?![a-z])" if len(word) <= 2 else ""
        return re.search(rf"(?<![a-z]){word}{tail}", haystack) is not None
    return word in haystack


def matches_words(a: dict, info: dict, words: list[str]) -> bool:
    """検索語をすべて含むか。題名・要約・説明文・タグ・サイト名・ドメインを見る。"""
    haystack = fold(" ".join([
        a["title"], a.get("summary") or "", a.get("excerpt") or "", info.get("desc") or "",
        a.get("siteName") or "", site_domain(a["url"]), *a.get("tags", []),
    ]))
    for word in words:
        if word_hit(word, haystack):
            continue
        # URL全体は雑音が多いので、「/」を含む語(URLを貼り付けたとき)だけ照らす。
        if "/" in word and re.sub(r"^https?://(www\.)?", "", word) in fold(unquote(a["url"])):
            continue
        return False
    return True


def article_text(a: dict, info: dict) -> str:
    """カードに出す文。AI要約(最大3行の箇条書き)→1行要約→巡回で集めた説明文の順に探す。"""
    text = a.get("summary") or a.get("excerpt") or info.get("desc") or ""
    lines = [ln.strip().lstrip("*・-•").strip() for ln in text.splitlines()]
    return " ".join(ln for ln in lines if ln)


def text_width(text: str) -> float:
    """見た目の幅(半角1.2・全角2)。カードの高さを決めるための目安。"""
    return sum(2 if unicodedata.east_asian_width(c) in "FWA" else 1.2 for c in text)


# カードの題名・説明の1行に入る幅の目安(1440px幅・4列のとき)。
TITLE_LINE_WIDTH = 44
TEXT_LINE_WIDTH = 48


def card_size(a: dict, text: str, image: str | None) -> int:
    """カードの高さ(格子の段数)。画像あり=3、説明が1行に収まらない=2、それ以外=1。"""
    if image:
        return 3
    long_title = text_width(display_title(a)) > TITLE_LINE_WIDTH
    if text and (long_title or text_width(text) > TEXT_LINE_WIDTH):
        return 2
    return 1


def article_link(a: dict, info: dict) -> str:
    """記事を新しいタブで開く<a>の属性。リンク切れなら、Wayback Machineの保存版へ飛ばす。"""
    if not is_web_url(a["url"]):
        return ""  # javascript: などをリンクにしない(題名は出るが押せない)
    href = a["url"]
    if info.get("dead"):
        href = wayback_url(without_tracking(href) if info.get("archivedClean") else href, a["savedAt"])
    return f'href="{escape(href)}" target="_blank" rel="noopener noreferrer"'


# 絞り込みの「リンクの状態」。先頭は絞り込まない。
LINK_ANY, LINK_DEAD, LINK_GONE, LINK_OK = "リンクの状態", "リンク切れ", "保存版なし", "リンク切れ以外"


def matches_link_state(info: dict, state: str) -> bool:
    if state == LINK_DEAD:
        return bool(info.get("dead"))
    if state == LINK_GONE:
        return bool(info.get("dead")) and info.get("archived") is False
    if state == LINK_OK:
        return not info.get("dead")
    return True


def dead_html(info: dict, link: str) -> str:
    if not info.get("dead"):
        return ""
    if info.get("archived") is False:
        # 調べたあとで保存版が増えることもあるので、リンクは残す。
        return f'<a class="sb-dead" {link} title="元のページは消えていて、調べた時点では保存版も見つかりませんでした">保存版なし</a>'
    return f'<a class="sb-dead" {link} title="元のページは消えています。Wayback Machineの保存版を開きます">リンク切れ</a>'


def one_line(html: str) -> str:
    # 空行があるとMarkdownがHTMLの途中で段落を切ってしまうため、改行をすべて空白にする。
    return " ".join(html.split())


def picture_html(a: dict, info: dict, css_class: str, link: str) -> str:
    """サイトのアイコンを敷き、その上に記事の画像を重ねる(画像が無い・読めないときはアイコンが見える)。"""
    image = info.get("image")
    img = f'<img src="{escape(image)}" alt="" loading="lazy" referrerpolicy="no-referrer">' if image else ""
    domain = site_domain(a["url"])
    icon = f"url('{escape(icon_url(domain))}')" if domain else "none;--icon-bg:transparent"
    return f'<a class="{css_class}" {link} tabindex="-1" aria-hidden="true" style="--icon:{icon}">{img}</a>'


def row_html(a: dict, info: dict, text: str, mark_year: bool) -> str:
    link = article_link(a, info)
    saved = format_date(a["savedAt"])
    date_html = f"<b>{saved[:4]}</b>{saved[4:]}" if mark_year else saved
    site = escape(a.get("siteName") or site_domain(a["url"]))
    dead = dead_html(info, link)
    raw = " sb-raw" if is_raw_url(a["title"]) else ""
    fav = '<span class="sb-fav" title="お気に入り">★</span>' if a.get("isFavorite") else ""
    desc = f'<div class="sb-desc">{escape(text)}</div>' if text else ""
    return one_line(
        f'<div class="sb-row{" sb-tall" if text or info.get("image") else ""}"><div class="sb-date">{date_html}</div>'
        f'{picture_html(a, info, "sb-slot", link)}'
        f'<div style="min-width:0"><div class="sb-line"><a class="sb-name{raw}" {link}>{escape(display_title(a))}</a>{fav}{dead}</div>{desc}'
        f'<div class="sb-under"><span class="sb-from">{site}</span><span>{saved}</span>{dead}</div></div>'
        f'<div class="sb-from">{site}</div></div>'
    )


def card_html(a: dict, info: dict, size: int, text: str, folder_name: str | None) -> str:
    domain = site_domain(a["url"])
    link = article_link(a, info)
    raw = " sb-raw" if is_raw_url(a["title"]) else ""
    # sb-fは画像が無いときの段数。画像を読めなかったとき、broken_image.jsがこの高さまで詰める。
    parts = [f'<div class="sb-card sb-s{size} sb-f{card_size(a, text, None)}">']
    if size == 3:
        parts.append(picture_html(a, info, "sb-pic", link))
    parts.append(f'<div class="sb-in"><a class="sb-title{raw}" {link}>{escape(display_title(a))}</a>')
    if text:
        long_title = text_width(display_title(a)) > TITLE_LINE_WIDTH
        lines = {1: 1, 2: 5, 3: 2 if long_title else 3}[size]
        parts.append(f'<div class="sb-text sb-l{lines}">{escape(text)}</div>')
    parts.append('<div class="sb-meta">')
    if domain:
        parts.append(f'<img src="{escape(icon_url(domain))}" style="--letter:url({letter_icon(domain)})" alt="" loading="lazy" referrerpolicy="no-referrer"><span class="sb-site">{escape(a.get("siteName") or domain)}</span>')
    parts.append(f'<span>{format_date(a["savedAt"])}</span>')
    if a.get("isFavorite"):
        parts.append('<span class="sb-fav" title="お気に入り">★</span>')
    if folder_name:
        parts.append(f'<span class="sb-folder">{escape(folder_name)}</span>')
    parts.append(dead_html(info, link))
    parts.append("</div></div></div>")
    return one_line("".join(parts))


# ---- データ ----

backup, source = load_data()
enrich = load_enrich(source)
site_icons = collect_icons(enrich, (len(enrich), max((e.get("checkedAt", "") for e in enrich.values()), default="")))

for key, default in (
    ("pending", {}),
    ("new_folders", []),
    ("confirm_delete_id", None),
    ("save_url_input_seq", 0),
    ("page", 1),
):
    if key not in st.session_state:
        st.session_state[key] = default


# ---- 操作(ボタンや選択欄のコールバック) ----
# コールバックが終わるとStreamlitが自動で再実行するため、この中でst.rerun()を呼ばない。

def save_url(url: str) -> bool:
    if len(url) > 4000 or not is_web_url(url):
        notify("warning", "http:// または https:// で始まるURLを入力してください")
        return False
    if not send_commands([{"type": "save", "url": url}]):
        return False
    notify("success", f"保存の指示を送信しました: `{url}`  \n次にスマホでAB Scrapbookを開くと取り込まれます。")
    # 保存成功のたびに入力欄のキーを変えて別の部品扱いにする。同じキーのまま値を消すだけだと、
    # ブラウザ側に残った入力値が復元されて消えないことがあるため。
    st.session_state["save_url_input_seq"] += 1
    # クエリパラメータも消して、リロードしても同じURLが二重に保存されないようにする。
    for key in ("action", "url", "k"):
        st.query_params.pop(key, None)
    return True


def on_save_click(input_key: str) -> None:
    url = st.session_state.get(input_key, "").strip()
    if url:
        save_url(url)
    else:
        notify("warning", "URLを入力してください")


def request_close_popover() -> None:
    """「⋯」の窓を閉じる。記事が1件減ると、開いたままの窓の中身が次の記事に替わってしまうため。"""
    st.session_state["_close_popover"] = st.session_state.get("_close_popover_seq", 0) + 1
    st.session_state["_close_popover_seq"] = st.session_state["_close_popover"]


def article_command(kind: str, a: dict, **fields) -> dict:
    """記事への指示。端末を入れ直すと記事のidが変わるので、スマホ側はidとURLの両方が合うときだけ適用する。"""
    return {"type": kind, "articleId": a["id"], "url": a["url"], **fields}


def set_pending(article_id: int, field: str, value) -> None:
    """送った変更を、このセッションの一覧に重ねる。元の値も覚え、スマホ側で値が変わったら重ねるのをやめる。"""
    original = raw_articles[article_id].get(field) if article_id in raw_articles else None
    st.session_state.pending.setdefault(article_id, {})[field] = (value, original)


def plain(text: str) -> str:
    """Markdownとして解釈される記号を除く(通知や部品の名前用)。"""
    return " ".join(re.sub(r"[\[\]*_`:$~<>#\\]", " ", text).split())


def plain_title(a: dict, limit: int) -> str:
    title = plain(display_title(a))
    return title if len(title) <= limit else title[:limit] + "…"


def folder_target(folder_key) -> dict:
    """指示の中での移動先の書き方。"""
    if isinstance(folder_key, str) and folder_key.startswith(FOLDER_NEW_PREFIX):
        return {"collectionId": None, "collectionName": folder_key[len(FOLDER_NEW_PREFIX):]}
    return {"collectionId": None if folder_key == FOLDER_UNCLASSIFIED else folder_key}


def send_moves(targets: list[tuple[dict, object]]) -> bool:
    """[(記事, 移動先)] をまとめて送る。"""
    if not send_commands([article_command("move", a, **folder_target(key)) for a, key in targets]):
        return False
    for a, key in targets:
        set_pending(a["id"], "collectionId", None if key == FOLDER_UNCLASSIFIED else key)
    st.session_state.confirm_delete_id = None
    request_close_popover()
    return True


def do_move(article_ids: list[int], target_key) -> bool:
    targets = [(arts_by_id[i], target_key) for i in article_ids if i in arts_by_id and current_folder(arts_by_id[i]) != target_key]
    if not targets:
        return True
    before = [(a["id"], current_folder(a)) for a, _key in targets]
    if not send_moves(targets):
        return False
    # 直前の操作だけ「元に戻す」で取り消せるようにする(元のフォルダへの移動をもう一度送る)。
    st.session_state["last_action"] = {"kind": "move", "before": before}
    what = f"「{plain_title(targets[0][0], 20)}」" if len(targets) == 1 else f"{len(targets)}件"
    say(f"{what}を{folder_names.get(target_key, '?')}へ移しました", icon=":material/drive_file_move:")
    return True


def undo_last() -> None:
    action = st.session_state["last_action"]
    if action["kind"] == "move":
        targets = [(arts_by_id[i], key) for i, key in action["before"] if i in arts_by_id]
        if targets and not send_moves(targets):
            return
        say("移動を元に戻しました", icon=":material/undo:")
    else:
        if not undo_delete(action):
            return
    st.session_state.pop("last_action")


def undo_delete(action: dict) -> bool:
    """送った削除の指示を消す。スマホが既に取り込んでいたら、ゴミ箱から戻す指示を送る。"""
    try:
        missing = commit_files(inbox_cfg(), {p: None for p, _a in action["sent"]}, "ダッシュボードからの指示の取り消し")
    except Exception as e:
        notify("error", f"削除を取り消せませんでした({error_text(e)})。少しおいてもう一度お試しください")
        return False
    for path, a in action["sent"]:
        if path not in missing:
            inbox_store()["commands"].pop(path.rsplit("/", 1)[1], None)
            st.session_state.pending.get(a["id"], {}).pop("deleted", None)
    late = [a for path, a in action["sent"] if path in missing]
    if not late:
        say("削除を取り消しました", icon=":material/undo:")
    elif "restore" in phone_commands:
        return restore_articles(late)
    else:
        notify("warning", f"{len(late)}件はスマホに取り込み済みです。スマホのゴミ箱から戻してください")
    return True


def restore_articles(items: list[dict]) -> bool:
    if not send_commands([article_command("restore", a) for a in items]):
        return False
    st.session_state.setdefault("restored", set()).update(a["id"] for a in items)
    what = f"「{plain_title(items[0], 20)}」" if len(items) == 1 else f"{len(items)}件"
    say(f"{what}をゴミ箱から戻します。次にスマホが取り込むと一覧に出ます", icon=":material/undo:")
    return True


def set_tags(a: dict, tags: list[str]) -> bool:
    tags = list(dict.fromkeys(t.strip() for t in tags if t.strip()))
    if tags != a.get("tags", []):
        if not send_commands([article_command("setTags", a, tags=tags)]):
            return False
        set_pending(a["id"], "tags", tags)
        say(f"「{plain_title(a, 20)}」のタグを変えました", icon=":material/sell:")
    return True


def toggle_favorite(article_id: int) -> None:
    a = arts_by_id.get(article_id)
    if a is None:
        return
    value = not a.get("isFavorite")
    if send_commands([article_command("setFavorite", a, value=value)]):
        set_pending(article_id, "isFavorite", value)
        request_close_popover()
        say(f"「{plain_title(a, 20)}」をお気に入り{'に加えました' if value else 'から外しました'}", icon=":material/star:")


def create_folder() -> None:
    name = " ".join(st.session_state.get("new_folder_name", "").split())
    if not name:
        notify("warning", "フォルダの名前を入力してください")
    elif name in folder_names.values():
        notify("warning", f"「{plain(name)}」というフォルダは既にあります")
    elif send_commands([{"type": "createCollection", "name": name}]):
        st.session_state.new_folders.append(name)
        st.session_state["new_folder_name"] = ""
        request_close_popover()
        say(f"フォルダ「{plain(name)}」を作りました", icon=":material/create_new_folder:")


def on_move_select(article_id: int, current_key) -> None:
    # 移動先のセレクトボックスで選んだ時点で即座に移動する(確認ボタンは挟まない)。
    # 送信に失敗したら、選択表示だけ変わったままにならないよう元のフォルダに戻す。
    widget_key = f"move_{article_id}"
    target_key = st.session_state[widget_key]
    if target_key != current_key and not do_move([article_id], target_key):
        st.session_state[widget_key] = current_key


def current_folder(a: dict):
    return a["collectionId"] if a["collectionId"] in folder_names else FOLDER_UNCLASSIFIED


def on_drag_move() -> None:
    """drag.js が隠し入力欄に書いた「記事ID:しおりの番号:連番」の並びを読んで移動する。番号が`trash`なら削除する。

    送信中に続けてドラッグすると、Streamlitは途中の値を飛ばして最後の値だけを渡す。そのため欄には
    直近の数件がいつも入っていて、こちらで処理済みの連番を飛ばす。
    """
    entries = st.session_state.get("drag_move", "")
    st.session_state["drag_move"] = ""
    trashed: list[int] = []
    for entry in entries.split(","):
        try:
            article_id, place, seq = entry.split(":")
            article_id, seq = int(article_id), int(seq)
            index = None if place == "trash" else int(place)
        except ValueError:
            continue
        if seq <= st.session_state.get("_drag_seq", 0) or not (index is None or 1 <= index < len(folder_options)):
            continue
        # 送れなかった分も処理済みにする(失敗は通知で伝わる。次のドラッグのついでに動くと驚くため)。
        st.session_state["_drag_seq"] = seq
        if index is None:
            trashed.append(article_id)
        else:
            do_move([article_id], folder_options[index])
    # 続けて捨てた分は1回にまとめ、「削除を取り消す」で全部戻せるようにする。確認は挟まない。
    if trashed:
        do_delete(list(dict.fromkeys(trashed)))


def ask_delete(article_id: int) -> None:
    # 削除した直後は、窓が閉じるまでの一瞬だけ次の記事の「削除」が同じ場所に出る。
    # 続けて押した勢いで別の記事まで消さないよう、直前の削除から少しの間は受け付けない。
    if time.time() - st.session_state.get("_deleted_at", 0) < DELETE_COOLDOWN_SEC:
        return
    st.session_state.confirm_delete_id = article_id
    st.session_state["_confirm_asked_at"] = time.time()


def is_confirming_delete(article_id: int) -> bool:
    """「本当に削除しますか?」を出すか。押すのをやめて時間がたったら、最初の「削除」に戻す。"""
    asked_at = st.session_state.get("_confirm_asked_at", 0)
    return st.session_state.confirm_delete_id == article_id and time.time() - asked_at < CONFIRM_TIMEOUT_SEC


def on_delete_click(article_id, delete=None) -> None:
    # 放置している間は画面が描き直されず確認ボタンが残るので、期限は押されたときにも確かめる。
    if not is_confirming_delete(article_id):
        ask_delete(article_id)
    # 「削除」と確認は同じ場所に出るので、ダブルクリックで確認まで通り抜けないようにする。
    elif time.time() - st.session_state["_confirm_asked_at"] >= CONFIRM_MIN_SEC:
        delete() if delete else do_delete([article_id])


def do_delete(article_ids: list[int]) -> bool:
    items = [arts_by_id[i] for i in article_ids if i in arts_by_id]
    paths = send_commands([article_command("delete", a) for a in items]) if items else None
    if not paths:
        return False
    for a in items:
        set_pending(a["id"], "deleted", True)
    st.session_state["last_action"] = {"kind": "delete", "sent": list(zip(paths, items))}
    st.session_state.confirm_delete_id = None
    st.session_state["_deleted_at"] = time.time()
    request_close_popover()
    what = f"「{plain_title(items[0], 20)}」" if len(items) == 1 else f"{len(items)}件"
    say(f"{what}を削除しました", icon=":material/delete:")
    return True


# ---- 台帳での複数選択 ----

def selected_ids() -> list[int]:
    return [a["id"] for a in page_articles if st.session_state.get(f"sel_{a['id']}")]


def select_page(checked: bool) -> None:
    for a in page_articles:
        st.session_state[f"sel_{a['id']}"] = checked
    st.session_state["select_all"] = checked


def on_bulk_move() -> None:
    target_key = st.session_state["bulk_target"]
    st.session_state["bulk_target"] = None
    if target_key is not None and do_move(selected_ids(), target_key):
        select_page(False)


def on_bulk_delete() -> None:
    ids = selected_ids()
    # 選び直したら確認からやり直すよう、確認の相手に選んだ記事を含める。
    on_delete_click(("bulk", *ids), lambda: do_delete(ids) and select_page(False))


def open_dialog(name: str, article_id: int | None = None) -> None:
    # ここでは「⋯」の窓を閉じる合図を送らない(小窓まで閉じてしまう)。重なる分はtheme.cssで隠す。
    st.session_state["_dialog"] = (name, article_id)


def clear_filters() -> None:
    st.session_state.update(query="", selected_tags=[], selected_year=0, link_state=LINK_ANY, only_favorite=False)


def search_all_folders() -> None:
    st.session_state["selected_folder"] = FOLDER_ALL


def reshuffle() -> None:
    st.session_state["shuffle_seed"] = random.randrange(1 << 30)


def remember_view() -> None:
    if st.session_state["view_mode"] == VIEW_LEDGER:
        st.query_params["view"] = "list"
    else:
        st.query_params.pop("view", None)
    # 1ページの件数が見せ方で違うので、いま見ている先頭の記事が入るページへ移る。
    st.session_state["page"] = page_start // ARTICLES_PER_PAGE[st.session_state["view_mode"]] + 1


def go_to_page(target: int) -> None:
    st.session_state["page"] = target
    st.session_state["confirm_delete_id"] = None
    seq = st.session_state.get("_scroll_seq", 0) + 1
    st.session_state["_scroll_seq"] = seq
    st.session_state["_scroll_to_list_top"] = seq


# ---- URLを保存(ブックマークレット経由の保存フロー) ----
# ブックマークレットは `?action=save&url=<現在のページURL>` を付けてこのページを新しいタブで開く。
# 開いた時点で自動保存し、「保存する」をもう一度押さなくて済むようにしている。
# トークンはブラウザ側に一切渡らず、書き込みは常にこのサーバー側で行う。
qp = st.query_params
prefill_url = qp.get("url", "").strip() if qp.get("action") == "save" else ""

# 自動保存は1つのURLにつき1回だけ試みる。送信に失敗しても再実行のたびに送り直さないよう
# 試行済みとして記録し、URLは入力欄に残して「保存する」ボタンで手動で再送できるようにする。
# Secretsの`[bookmarklet]`に合言葉(key)があるときは、`&k=`が一致したときだけ自動保存する
# (ほかのサイトのリンクから勝手に保存させられないように)。
def bookmarklet_allowed() -> bool:
    try:
        key = str(st.secrets["bookmarklet"]["key"]).strip()
    except Exception:
        return True
    return not key or hmac.compare_digest(key.encode(), qp.get("k", "").encode())


if prefill_url and st.session_state.get("auto_save_tried") != prefill_url:
    st.session_state["auto_save_tried"] = prefill_url
    if not bookmarklet_allowed():
        notify("warning", "合言葉が合わないため、自動では保存しませんでした。保存するときは、URLを確かめて「保存する」を押してください。")
    elif save_url(prefill_url):
        prefill_url = ""
    elif is_web_url(prefill_url):
        notify("warning", "ブックマークレットから開いたURLの自動保存に失敗しました。「保存する」で再送できます。")


# 指示はまだlatest.jsonには反映されていない(スマホが取り込んだときに反映される)ので、送った内容を一覧に重ねて見せる。
# まず未処理の指示(再読み込みしても残る)、次にこのセッションで送った分(直前の操作がすぐ反映される)の順に重ねる。
raw_articles: dict[int, dict] = {a["id"]: a for a in backup["articles"]}
# スマホが対応している命令。古い版に、知らない命令を送らないようにするため、書き出しに載っているものだけを使う。
phone_commands = set(backup.get("commands", []))

COMMAND_FIELDS = {"move": "collectionId", "delete": "deleted", "setTags": "tags", "setFavorite": "isFavorite"}


def command_value(command: dict):
    if command["type"] == "move":
        name = command.get("collectionName")
        return FOLDER_NEW_PREFIX + name if name else command.get("collectionId")
    return {"delete": True, "setTags": command.get("tags"), "setFavorite": command.get("value")}[command["type"]]


pending_list = pending_commands(str(backup.get("generatedAt", "")))
new_folder_names = [c["name"] for c in pending_list if c.get("type") == "createCollection" and c.get("name")]


def effective_articles() -> list[dict]:
    changes: dict[int, dict] = {}
    for command in pending_list:
        article = raw_articles.get(command.get("articleId"))
        # スマホ側と同じく、URLの合わない指示は別の記事へのものとみなす。
        if command.get("type") in COMMAND_FIELDS and article and command.get("url", article["url"]) == article["url"]:
            changes.setdefault(article["id"], {})[COMMAND_FIELDS[command["type"]]] = command_value(command)
    # 送ったあとで元データの値が変わったら(スマホに反映された、スマホで別に変えた)、重ねるのをやめる。
    pending = {
        i: kept for i, fields in st.session_state.pending.items()
        if i in raw_articles and (kept := {f: v for f, v in fields.items() if raw_articles[i].get(f) == v[1]})
    }
    st.session_state.pending = pending
    for i, fields in pending.items():
        changes.setdefault(i, {}).update({f: v[0] for f, v in fields.items()})
    result = [
        {**a, "collectionId": a.get("collectionId"), **changes.get(a["id"], {})}
        for a in backup["articles"] if not changes.get(a["id"], {}).get("deleted")
    ]
    result.sort(key=lambda a: a["savedAt"], reverse=True)
    return result


arts = effective_articles()

folder_names: dict = {FOLDER_ALL: "すべて", FOLDER_UNCLASSIFIED: "未分類"}
for c in backup["collections"]:
    folder_names[c["id"]] = c["name"]
folder_ids = {name: key for key, name in folder_names.items()}
for name in dict.fromkeys(new_folder_names + st.session_state.new_folders):
    if name not in folder_ids:
        folder_names[FOLDER_NEW_PREFIX + name] = name
# スマホが新しいフォルダを取り込むと本物のidが付くので、名前で指していた記事を付け替える。
for a in arts:
    key = a["collectionId"]
    if isinstance(key, str) and key not in folder_names:
        a["collectionId"] = folder_ids.get(key[len(FOLDER_NEW_PREFIX):])
arts_by_id = {a["id"]: a for a in arts}
folder_options = list(folder_names)

# スマホのアプリの設定に合わせる。設定が書き出しに載っていない古い版では、何も隠さず「未分類」から開く
# (未整理の記事を片付けるのが主な使い方なので)。
hidden_folders = set(backup.get("hiddenCollectionIds", []))


def startup_folder():
    startup = backup.get("startup") or {"mode": "unclassified"}
    key = {"unclassified": FOLDER_UNCLASSIFIED, "collection": startup.get("collectionId")}.get(startup["mode"], FOLDER_ALL)
    return key if key in folder_names else FOLDER_ALL

folder_counts = {k: 0 for k in folder_options}
tag_counts: dict[str, int] = {}
for a in arts:
    folder_counts[FOLDER_ALL] += a["collectionId"] not in hidden_folders
    folder_counts[a["collectionId"] if a["collectionId"] in folder_counts else FOLDER_UNCLASSIFIED] += 1
    for t in a.get("tags", []):
        tag_counts[t] = tag_counts.get(t, 0) + 1


# ---- 表紙 ----

with st.container(key="cover_top", horizontal=True):
    st.markdown('<div class="sb-brand">スクラップブック</div>', unsafe_allow_html=True)
    query = st.text_input(
        "検索", placeholder="題名・要約・タグ・サイト名", key="query", icon=":material/search:", label_visibility="collapsed"
    )
    url_input_key = f"save_url_input_{st.session_state['save_url_input_seq']}"
    st.text_input(
        "保存するページのURL",
        value=prefill_url,
        placeholder="保存するページのURL",
        key=url_input_key,
        label_visibility="collapsed",
    )
    st.button("保存する", key="save_button", on_click=on_save_click, args=(url_input_key,))
    if phone_commands & {"createCollection", "restore"}:
        with st.popover("フォルダを作る・ゴミ箱", icon=":material/more_horiz:"):
            if "createCollection" in phone_commands:
                st.text_input("新しいフォルダ", key="new_folder_name", placeholder="フォルダの名前", max_chars=40)
                st.button("フォルダを作る", key="create_folder", use_container_width=True, on_click=create_folder)
            if "restore" in phone_commands:
                st.button("ゴミ箱を開く", key="open_trash", use_container_width=True, on_click=open_dialog, args=("trash",))
    st.radio("配色", options=["ライト", "ダーク"], key="theme_mode", horizontal=True, label_visibility="collapsed")

with st.container(key="cover_tabs"):
    keep_choice("selected_folder", startup_folder(), folder_options)
    selected_folder = st.radio(
        "フォルダ",
        options=folder_options,
        format_func=lambda k: f"**{folder_counts[k]:,}** {folder_names[k]}",
        key="selected_folder",
        horizontal=True,
        label_visibility="collapsed",
    )

# drag.jsの書き込み先。画面には見せない。
st.text_input("ドラッグ移動の受け取り", key="drag_move", label_visibility="collapsed", on_change=on_drag_move)
run_js("drag.js")
run_js("broken_image.js")

with st.container(key="notices"):
    if source != "GitHub":
        st.info(
            f"現在は{source}を表示しています。本番の記事を出すには、GitHub連携の設定(secrets)が必要です。"
            "詳しくは「デプロイ手順.md」を参照してください。"
        )
    flush_toasts()
    for kind, text in st.session_state.pop("notices", []):
        {"error": st.error, "warning": st.warning, "success": st.success}[kind](text, icon=NOTICE_ICONS[kind])

# ページ送り後にここまでスクロールを戻す。
st.markdown('<div class="sb-list-top"></div>', unsafe_allow_html=True)


# ---- 絞り込みの帯 ----

# 「ふだんは出さないフォルダ」の記事も、言葉やタグで探しているときは出す(スマホのアプリと同じ)。
searching = bool(unquote(query).split() or st.session_state.get("selected_tags"))


def in_folder(a: dict) -> bool:
    if selected_folder == FOLDER_ALL:
        return searching or current_folder(a) not in hidden_folders
    return selected_folder == current_folder(a)


# 年・月・タグの件数は、開いているフォルダの中の数。0件の年やタグも選択肢には残し、
# フォルダを切り替えても選んだものが外れないようにする。
year_counts: dict[int, int] = {}
month_counts: dict[tuple[int, int], int] = {}
folder_tag_counts = dict.fromkeys(tag_counts, 0)
for a in arts:
    y, m = saved_year_month(a["savedAt"])
    hit = 1 if in_folder(a) else 0
    year_counts[y] = year_counts.get(y, 0) + hit
    month_counts[(y, m)] = month_counts.get((y, m), 0) + hit
    for t in a.get("tags", []):
        folder_tag_counts[t] += hit
tag_options = sorted(tag_counts, key=lambda t: (-folder_tag_counts[t], -tag_counts[t], t))

bar = st.container(key="bar", horizontal=True)
with bar:
    count_slot = st.empty()  # 件数は絞り込みの結果が出てから入れる
    if "last_action" in st.session_state:
        undo_label = "移動を元に戻す" if st.session_state["last_action"]["kind"] == "move" else "削除を取り消す"
        st.button(undo_label, key="undo", on_click=undo_last)
    st.session_state["selected_tags"] = [t for t in st.session_state.get("selected_tags", []) if t in tag_counts]
    selected_tags = st.multiselect(
        "タグ",
        options=tag_options,
        format_func=lambda t: f"{t} ({folder_tag_counts[t]:,})",
        placeholder="タグ",
        key="selected_tags",
        label_visibility="collapsed",
    )
    # Streamlitの選択欄はNoneを「未選択」と扱うので、「すべて」は0で表す。
    year_options = [0] + sorted(year_counts, reverse=True)
    keep_choice("selected_year", 0, year_options)
    selected_year = st.selectbox(
        "年",
        options=year_options,
        format_func=lambda y: "すべての年" if y == 0 else f"{y}年 ({year_counts[y]:,})",
        key="selected_year",
        label_visibility="collapsed",
    )
    selected_month = 0
    if selected_year:
        month_options = [0] + sorted(m for y, m in month_counts if y == selected_year)
        month_key = f"selected_month_{selected_year}"
        keep_choice(month_key, 0, month_options)
        selected_month = st.selectbox(
            "月",
            options=month_options,
            format_func=lambda m: "すべての月" if m == 0 else f"{m}月 ({month_counts[(selected_year, m)]:,})",
            key=month_key,
            label_visibility="collapsed",
        )
    link_state = keep_choice("link_state", LINK_ANY, [LINK_ANY, LINK_DEAD, LINK_GONE, LINK_OK])
    if enrich:
        link_state = st.selectbox(
            "リンクの状態", options=[LINK_ANY, LINK_DEAD, LINK_GONE, LINK_OK], key="link_state", label_visibility="collapsed"
        )
    only_favorite = False
    if "setFavorite" in phone_commands:
        only_favorite = st.checkbox("★ お気に入り", key="only_favorite")
    sort_order = st.radio(
        "並び順",
        options=["新しい順", "古い順", "シャッフル"],
        key="sort_order",
        horizontal=True,
        label_visibility="collapsed",
    )
    if sort_order == "シャッフル":
        # 並びはシードで固定し、移動・削除などの再実行のたびに並びが変わらないようにする。
        if "shuffle_seed" not in st.session_state:
            reshuffle()
        st.button("並べ直す", key="reshuffle", on_click=reshuffle)
    # カード=画像を眺める、台帳=1件1行で多く見渡して片付ける。選んだ方はURLに残し、
    # 再読み込みやブックマークでも同じ見せ方で開くようにする。
    keep_choice("view_mode", VIEW_LEDGER if qp.get("view") == "list" else VIEW_CARDS, [VIEW_CARDS, VIEW_LEDGER])
    view_mode = st.radio(
        "見せ方",
        options=[VIEW_CARDS, VIEW_LEDGER],
        key="view_mode",
        horizontal=True,
        label_visibility="collapsed",
        on_change=remember_view,
    )


query_words = fold(unquote(query)).split()


def matches_except_folder(a: dict) -> bool:
    if not matches_link_state(enrich.get(a["url"], {}), link_state):
        return False
    if only_favorite and not a.get("isFavorite"):
        return False
    if selected_tags and not set(selected_tags).issubset(set(a.get("tags", []))):
        return False
    if selected_year:
        y, m = saved_year_month(a["savedAt"])
        if y != selected_year or (selected_month and m != selected_month):
            return False
    return not query_words or matches_words(a, enrich.get(a["url"], {}), query_words)


hits = [a for a in arts if (query_words or in_folder(a)) and matches_except_folder(a)]
visible = [a for a in hits if in_folder(a)]
if sort_order == "古い順":
    visible.reverse()
elif sort_order == "シャッフル":
    # 記事ごとに(シード, 記事ID)から決まる値で並べる。一覧をまとめてshuffleすると、
    # 移動・削除で1件抜けただけで残り全体の並びが入れ替わってしまうため。
    seed = st.session_state["shuffle_seed"]
    visible.sort(key=lambda a: hashlib.blake2b(f"{seed}-{a['id']}".encode(), digest_size=8).digest())

# 記事が数千件規模になると、1件ごとにポップオーバー等の重いウィジェットを持つカードを
# 一度に全件描画すると画面が固まったようになるため、ページ送りで表示件数を区切る。
# 移動・削除のたびにも描き直すので、待たされない件数に抑える(8,000件での計測: カード200件・台帳200件で1秒を超える)。
# 台帳は1件ごとの部品が多く重いので少なめにする。
ARTICLES_PER_PAGE = {VIEW_CARDS: 150, VIEW_LEDGER: 100}
per_page = ARTICLES_PER_PAGE[view_mode]
filter_key = (
    selected_folder, tuple(sorted(selected_tags)), tuple(query_words),
    selected_year, selected_month, link_state, only_favorite, sort_order, st.session_state.get("shuffle_seed"),
)
if st.session_state.get("_filter_key") != filter_key:
    st.session_state["_filter_key"] = filter_key
    st.session_state["confirm_delete_id"] = None
    st.session_state["page"] = 1

total_pages = max(1, -(-len(visible) // per_page))
page = min(max(st.session_state["page"], 1), total_pages)
st.session_state["page"] = page
page_start = (page - 1) * per_page
page_articles = visible[page_start : page_start + per_page]

count_text = f"{len(visible):,}件中 {page_start + 1:,}–{page_start + len(page_articles):,}件" if visible else "0件"
count_slot.markdown(f'<div class="sb-count">{count_text}</div>', unsafe_allow_html=True)


def render_pager(position: str) -> None:
    with st.container(key=f"pager_{position}", horizontal=True):
        st.button("前へ", disabled=page <= 1, key=f"prev_{position}", on_click=go_to_page, args=(page - 1,))
        st.markdown(f'<div class="sb-page">{page} / {total_pages}</div>', unsafe_allow_html=True)
        st.button("次へ", disabled=page >= total_pages, key=f"next_{position}", on_click=go_to_page, args=(page + 1,))


with bar:
    render_pager("top")


# ---- 記事 ----

move_options = [k for k in folder_options if k != FOLDER_ALL]

# 1つのフォルダを開いていると、検索してもほかのフォルダにある記事に気づけない。件数を添えて知らせる。
if len(hits) > len(visible):
    st.button(f"すべてのフォルダから探す ({len(hits):,}件)", key="search_all", on_click=search_all_folders)

if not visible:
    filtered = bool(query_words or selected_tags or selected_year or only_favorite or link_state != LINK_ANY)
    if filtered:
        empty_text = "条件に一致する記事がありません。"
    elif selected_folder == FOLDER_UNCLASSIFIED:
        empty_text = "未分類の記事はありません。すべて片付いています。"
    else:
        empty_text = "このフォルダに記事はありません。"
    st.markdown(f'<div class="sb-none">{empty_text}</div>', unsafe_allow_html=True)
    if filtered:
        st.button("絞り込みを解除", key="clear_filters", on_click=clear_filters)


# 移動先の候補。同じタグ・同じサイトの、整理済みの記事が多く入っているフォルダを選ぶ。
# 手元の記事で確かめると、4件に3件は実際の整理先と一致した。外れもあるので、勝手には動かさない。
SUGGEST_MIN_ARTICLES = 3


@st.cache_data(show_spinner=False, max_entries=2)
def folder_habits(_articles: list[dict], stamp: str) -> tuple[dict, dict]:
    by_tag: dict[str, Counter] = {}
    by_site: dict[str, Counter] = {}
    for a in _articles:
        if a.get("collectionId") is None:
            continue
        for t in a.get("tags", []):
            by_tag.setdefault(t, Counter())[a["collectionId"]] += 1
        by_site.setdefault(site_domain(a["url"]), Counter())[a["collectionId"]] += 1
    return by_tag, by_site


def suggest_folder(a: dict):
    by_tag, by_site = folder_habits(backup["articles"], str(backup.get("generatedAt", "")))
    votes: Counter = Counter()
    for counts in [by_tag.get(t) for t in a.get("tags", [])] + [by_site.get(site_domain(a["url"]))]:
        total = sum(counts.values()) if counts else 0
        if total >= SUGGEST_MIN_ARTICLES:
            for key, n in counts.items():
                votes[key] += n / total
    best = votes.most_common(1)[0][0] if votes else None
    return best if best in folder_names else None


def render_move_select(a: dict, show_label: bool) -> None:
    current = current_folder(a)
    suggested = suggest_folder(a) if current == FOLDER_UNCLASSIFIED else None
    options = move_options
    if suggested is not None:
        options = [current, suggested] + [k for k in move_options if k not in (current, suggested)]
    # 選択欄は前の値を覚えているので、ドラッグでの移動やスマホ側の変更に合わせて毎回入れ直す。
    st.session_state[f"move_{a['id']}"] = current
    st.selectbox(
        "フォルダ" if show_label else f"フォルダ: {plain_title(a, 40)}",
        options=options,
        format_func=lambda k: folder_names.get(k, "?") + (" (候補)" if k == suggested else ""),
        key=f"move_{a['id']}",
        label_visibility="visible" if show_label else "collapsed",
        on_change=on_move_select,
        args=(a["id"], current),
    )


def render_delete_button(a: dict) -> None:
    # 確認中も同じkeyのボタンのまま文字だけ替える。別のボタンに差し替えると、キーボード操作のフォーカスが失われる。
    # 赤くするCSSは、太字(strong)を目印にしている。
    st.button(
        "**本当に削除しますか?**" if is_confirming_delete(a["id"]) else "削除",
        key=f"del_{a['id']}",
        use_container_width=True,
        on_click=on_delete_click,
        args=(a["id"],),
    )


def render_article_actions(a: dict) -> None:
    """「⋯」の中の、移動以外の操作。タグとお気に入りは、スマホのアプリが対応しているときだけ出す。"""
    if "setFavorite" in phone_commands:
        st.button(
            "お気に入りから外す" if a.get("isFavorite") else "お気に入りに加える",
            key=f"fav_{a['id']}", use_container_width=True, on_click=toggle_favorite, args=(a["id"],),
        )
    if "setTags" in phone_commands:
        st.button("タグを編集", key=f"tag_{a['id']}", use_container_width=True, on_click=open_dialog, args=("tags", a["id"]))
    render_delete_button(a)


def render_bulk_bar() -> None:
    """台帳で選んだ記事をまとめて移動・削除する。長い一覧のどこにいても使えるよう、画面の下に固定する。"""
    ids = selected_ids()
    with st.container(key="bulk", horizontal=True):
        st.session_state["select_all"] = len(ids) == len(page_articles)
        st.checkbox("このページをすべて選ぶ", key="select_all", on_change=lambda: select_page(st.session_state["select_all"]))
        st.markdown(f'<div class="sb-count">{len(ids)}件を選択中</div>', unsafe_allow_html=True)
        st.selectbox(
            "選んだ記事の移動先", options=move_options, index=None, format_func=lambda k: folder_names.get(k, "?"),
            placeholder="移動先を選ぶ", key="bulk_target", label_visibility="collapsed", disabled=not ids, on_change=on_bulk_move,
        )
        confirming = is_confirming_delete(("bulk", *ids))
        st.button(
            f"**本当に{len(ids)}件を削除しますか?**" if confirming else "まとめて削除",
            key="del_bulk", disabled=not ids, on_click=on_bulk_delete,
        )


def render_cards() -> None:
    with st.container(key="wall"):
        for a in page_articles:
            info = enrich.get(a["url"], {})
            text = article_text(a, info)
            size = card_size(a, text, info.get("image"))
            # フォルダで絞っているときは、どの記事も同じフォルダなので名前を出さない。
            folder_label = folder_names[current_folder(a)] if selected_folder == FOLDER_ALL else None
            # keyの数字(段数)をCSSが読み、格子の高さを決める。
            with st.container(key=f"card{size}_{a['id']}"):
                st.markdown(card_html(a, info, size, text, folder_label), unsafe_allow_html=True)
                with st.popover(f"移動・削除: {plain_title(a, 40)}", icon=":material/more_horiz:"):
                    render_move_select(a, show_label=True)
                    render_article_actions(a)


def render_ledger() -> None:
    previous_year = None
    with st.container(key="ledger"):
        for a in page_articles:
            info = enrich.get(a["url"], {})
            year, _month = saved_year_month(a["savedAt"])
            # 年が変わる行だけ年を太字にする。シャッフル中は毎行変わって意味が無いので付けない。
            mark_year = year != previous_year and sort_order != "シャッフル"
            previous_year = year
            with st.container(key=f"row_{a['id']}"):
                st.checkbox(f"選ぶ: {plain_title(a, 40)}", key=f"sel_{a['id']}", label_visibility="collapsed")
                st.markdown(row_html(a, info, article_text(a, info), mark_year), unsafe_allow_html=True)
                render_move_select(a, show_label=False)
                with st.popover(f"操作: {plain_title(a, 40)}", icon=":material/more_horiz:"):
                    render_article_actions(a)


if page_articles:
    if view_mode == VIEW_LEDGER:
        render_ledger()
        render_bulk_bar()
    else:
        render_cards()

if total_pages > 1:
    render_pager("bottom")


# ---- 小窓(タグの編集・ゴミ箱) ----

def on_save_tags(a: dict) -> None:
    st.session_state["_tags_saved"] = set_tags(a, st.session_state[f"edit_tags_{a['id']}"])


@st.dialog("タグを編集")
def tags_dialog(a: dict) -> None:
    st.markdown(f'<div class="sb-text">{escape(display_title(a))}</div>', unsafe_allow_html=True)
    st.multiselect(
        "タグ", options=list(dict.fromkeys(a.get("tags", []) + tag_options)), default=a.get("tags", []),
        key=f"edit_tags_{a['id']}", placeholder="選ぶか、新しいタグを入力", accept_new_options=True,
    )
    # 送れなかったときは、編集した内容が消えないよう小窓を開いたままにする。
    if st.button("保存する", key="save_tags", on_click=on_save_tags, args=(a,)):
        if st.session_state.pop("_tags_saved", False):
            st.rerun()
        flush_toasts()


TRASH_SHOWN = 50


@st.dialog("ゴミ箱")
def trash_dialog() -> None:
    restored = st.session_state.get("restored", set())
    waiting = {c.get("articleId") for c in pending_list if c.get("type") == "restore"}
    items = [t for t in backup.get("trash", []) if t["id"] not in restored | waiting]
    items.sort(key=lambda t: t.get("deletedAt") or 0, reverse=True)
    if not items:
        st.markdown('<div class="sb-text">ゴミ箱は空です。</div>', unsafe_allow_html=True)
        return
    st.markdown(
        '<div class="sb-text">スマホのゴミ箱にある記事です。戻すと、次にスマホが取り込んだときに一覧へ出ます。'
        + (f"新しい{TRASH_SHOWN}件だけ出しています(全{len(items):,}件)。" if len(items) > TRASH_SHOWN else "")
        + "</div>", unsafe_allow_html=True,
    )
    for t in items[:TRASH_SHOWN]:
        with st.container(key=f"trash_{t['id']}", horizontal=True):
            st.markdown(f'<div class="sb-name">{escape(display_title(t))}</div>', unsafe_allow_html=True)
            if st.button("戻す", key=f"restore_{t['id']}", on_click=restore_articles, args=([t],)):
                open_dialog("trash")  # 続けて戻せるよう、描き直したあとも開いておく
                st.rerun()


dialog, dialog_id = st.session_state.pop("_dialog", (None, None))
if dialog == "trash":
    trash_dialog()
elif dialog == "tags" and dialog_id in arts_by_id:
    tags_dialog(arts_by_id[dialog_id])


close_seq = st.session_state.pop("_close_popover", None)
if close_seq is not None:
    run_js("close_popover.js", close_seq)

# ページ送りの直後だけ、記事一覧の先頭までスクロールし直す。すべて描画し終えてから
# 動かしたいので、スクリプトの最後で呼ぶ。
scroll_seq = st.session_state.pop("_scroll_to_list_top", None)
if scroll_seq is not None:
    run_js("scroll_to_list_top.js", scroll_seq)
