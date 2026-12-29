"""AB Scrapbook ダッシュボードの公開用アプリ(Streamlit)。

役割:
  1. GitHub の非公開リポジトリ(`abscrapbook-data`)から記事一覧(latest.json)を取得して表示
  2. 保存・フォルダ移動・削除の操作を、GitHub の非公開リポジトリ(`abscrapbook-inbox`)への
     指示ファイル書き込みとして送信する(実際の反映は次にスマホでAB Scrapbookを開いたとき)

AB Workout ダッシュボード(`../../ワークアウトダッシュボード/dashboard/app.py`)と違い、こちらは
保存・移動・削除という書き込み操作が要るため、`view.html` + JS埋め込み方式ではなく、
素のStreamlitウィジェット(selectbox・button・popover等)で組んでいる
(実装計画フェーズ3の決定どおり)。見た目は、`key`を付けた部品に付くクラス(`st-key-…`)を
手がかりに下のCSSで整えている。書き込み用トークンは常にサーバー側(このスクリプト)だけが持ち、
ブラウザ・ブックマークレットには一切渡さない。

ローカルで動かす場合:
  cd dashboard
  streamlit run app.py
  (GitHub の設定が無いときは、自動的に ../sample-data/latest.json を表示する)
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import time
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from html import escape
from urllib.parse import quote, unquote, urlsplit

import streamlit as st
import streamlit.components.v1 as components

from github_client import RepoConfig, get_json, put_json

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
VIEW_WALL = "壁"
VIEW_LEDGER = "台帳"

# :material/...: の記号は単色でしか出ないため、拡張機能・スマホアプリと同じ絵柄の画像を使う。
FAVICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "favicon.png")
st.set_page_config(page_title="スクラップブックダッシュボード", page_icon=FAVICON, layout="wide", initial_sidebar_state="collapsed")

# 画面は「しおりの壁」: 上の表紙にフォルダのしおりを並べ、下に記事を4列で敷き詰める。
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

THEME_CSS = r"""
/* ==== 土台 ==== */
html, body, .stApp, [data-testid="stMain"] { background: var(--ground) !important; color: var(--ink); color-scheme: var(--scheme); }
.stApp, .stApp p, .stApp label, .stApp input, .stApp [data-testid="stMarkdownContainer"], [data-baseweb="select"], .stApp button, [data-baseweb="popover"], [data-baseweb="popover"] li, [data-testid="stToast"] {
  font-family: "Hiragino Sans", "Noto Sans JP", "Yu Gothic UI", "Meiryo", sans-serif; font-variant-numeric: tabular-nums;
}
/* アイコンは専用フォント(文字の並びが絵柄に変わる)なので、上の書体の指定から外す。 */
[data-testid="stIconMaterial"] { font-family: "Material Symbols Rounded" !important; }
[data-testid="stMainBlockContainer"] { padding: 0 !important; max-width: none !important; }
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] { gap: 0 !important; }
/* st.markdownの下端には-16pxの余白が付き、自前のdivだけを出すと次の要素が食い込む。 */
.stApp [data-testid="stMarkdownContainer"] { margin-bottom: 0 !important; }
/* 標準ヘッダーは表紙に重なるので消す。処理中の印だけは右下に残す。 */
[data-testid="stHeader"] { height: 0 !important; min-height: 0 !important; background: none !important; }
[data-testid="stMainMenu"], [data-testid="stAppDeployButton"], [data-testid="stToolbarActions"],
[data-testid="stExpandSidebarButton"] { display: none !important; }
[data-testid="stStatusWidget"] {
  position: fixed; right: 16px; bottom: 16px; z-index: 200; padding: 4px 10px; border-radius: 8px;
  background: var(--float); color: var(--ink); box-shadow: var(--shadow);
}
[data-testid="stElementContainer"]:has(> [data-testid="stMarkdown"] style) { display: none; }
[data-testid="stElementContainer"]:has(> iframe[height="0"]) { height: 0; overflow: hidden; }

/* ==== 表紙。グラデーションは画面基準で敷き、2段に分けた表紙の継ぎ目が出ないようにする ==== */
.st-key-cover_top, .st-key-cover_tabs {
  background: linear-gradient(100deg, var(--cover-start), var(--cover-end) 75%) fixed; color: var(--on-cover);
}
.st-key-cover_top { padding: 14px 24px; gap: 10px !important; flex-wrap: nowrap !important; align-items: center !important; }
/* stickyの動ける範囲は親要素の高さまで。親は部品と同じ高さの入れ物なので、入れ物の方を固定する。 */
[data-testid="stLayoutWrapper"]:has(> .st-key-cover_top) { position: sticky; top: 0; z-index: 40; }
.sb-brand { display: flex; align-items: center; gap: 8px; font-weight: 700; font-size: 16px; white-space: nowrap; margin-right: 12px; }
.sb-brand::before { content: ""; width: 22px; height: 26px; background: url("__BRAND_MARK__") center/contain no-repeat; }
.st-key-cover_top > :first-child { flex: none !important; width: auto !important; }
.st-key-query { flex: 0 1 270px !important; min-width: 0 !important; }
[class*="st-key-save_url_input_"] { flex: 1 1 200px !important; min-width: 0 !important; margin-left: 12px; }
.st-key-save_button, .st-key-theme_mode { flex: none !important; width: auto !important; }

/* ==== 入力欄・選択欄 ==== */
[data-testid="stTextInputRootElement"], [data-baseweb="select"] > div {
  min-height: 36px !important; border: 0 !important; border-radius: 8px !important; font-size: 13px;
  background: var(--surface) !important; color: var(--ink) !important;
}
[data-testid="stTextInputRootElement"], [data-testid="stSelectbox"] [data-baseweb="select"] > div { height: 36px !important; }
[data-testid="stSelectbox"] [data-baseweb="select"] > div > div { align-items: center; }
[data-testid="stTextInputRootElement"] > div, [data-testid="stTextInputRootElement"] [data-baseweb="base-input"] { background: none !important; }
[data-testid="stTextInputRootElement"] input { font-size: 13px; padding: 0 10px; color: inherit !important; -webkit-text-fill-color: currentColor; caret-color: currentColor; }
[data-testid="stTextInputRootElement"]:focus-within, [data-baseweb="select"] > div:focus-within { outline: 2px solid var(--sel); outline-offset: 1px; }
.st-key-cover_top [data-testid="stTextInputRootElement"] { background: var(--cover-field) !important; color: var(--on-cover) !important; }
.st-key-cover_top input { color: var(--on-cover) !important; }
[data-testid="stTextInputRootElement"] [data-baseweb="base-input"] { color: inherit !important; }
.st-key-cover_top input::placeholder { color: var(--on-cover) !important; opacity: .9 !important; }
.st-key-cover_top [data-testid="stTextInputIcon"] * { color: var(--on-cover) !important; }
[data-testid="InputInstructions"] { display: none; }
[data-baseweb="select"] * { color: var(--ink) !important; }
[data-baseweb="select"] svg { fill: currentColor; }
[data-baseweb="select"] [data-baseweb="tag"] { background: var(--sel) !important; height: 24px; margin: 2px; }
[data-baseweb="select"] [data-baseweb="tag"] * { color: var(--on-sel) !important; }
/* 選択肢の一覧と「⋯」の中身はbody直下に描かれる。 */
[data-baseweb="popover"] > div, [data-baseweb="popover"] ul, [data-baseweb="popover"] [data-testid="stSelectboxVirtualDropdown"],
[data-baseweb="popover"] [data-testid="stMultiSelectDropdown"], [data-testid="stPopoverBody"] {
  background: var(--float) !important; color: var(--ink) !important;
}
[data-baseweb="popover"] li { font-size: 13px; background: none !important; color: var(--ink) !important; }
[data-baseweb="popover"] li * { color: inherit !important; }
[data-baseweb="popover"] li:hover { background: var(--field) !important; }
[data-baseweb="popover"] li[aria-selected="true"] { background: var(--sel) !important; color: var(--on-sel) !important; font-weight: 700; }

/* ==== ボタン ==== */
.stApp button[data-testid^="stBaseButton-"], [data-testid="stPopoverBody"] button {
  min-height: 36px; height: 36px; padding: 0 12px; border: 0; border-radius: 8px; box-shadow: none; white-space: nowrap;
  background: var(--surface); color: var(--ink);
}
.stApp button[data-testid^="stBaseButton-"] p, [data-testid="stPopoverBody"] button p { font-size: 13px; color: inherit; }
.stApp button:focus-visible, [data-testid="stPopoverBody"] button:focus-visible { outline: 2px solid var(--sel) !important; outline-offset: 2px; }
.stApp button:disabled { background: none !important; color: var(--outline) !important; }
.st-key-cover_top .st-key-save_button button { background: var(--cream) !important; color: var(--on-cream) !important; }
.st-key-save_button button p { font-weight: 600; }

/* ==== 横並びの切り替え(明暗・並び順・見せ方)とフォルダのしおり。どちらも中身はst.radio ==== */
[data-baseweb="radio"] { margin: 0 !important; cursor: pointer; }
[data-baseweb="radio"] > div:first-child { display: none; }
[data-baseweb="radio"] > div:last-child { padding: 0 !important; color: inherit !important; }
[data-baseweb="radio"] p { color: inherit !important; font-size: 12.5px; white-space: nowrap; }
[data-baseweb="radio"]:has(input:checked) { background: var(--sel) !important; color: var(--on-sel) !important; }
[data-baseweb="radio"]:has(input:checked) p { font-weight: 700; }
[data-baseweb="radio"]:has(input:focus-visible) { outline: 2px solid var(--cream); outline-offset: -3px; }
:is(.st-key-theme_mode, .st-key-sort_order, .st-key-view_mode) [role="radiogroup"] {
  height: 36px; min-height: 36px; padding: 3px; gap: 0; border-radius: 8px; background: var(--surface); flex-wrap: nowrap;
}
.st-key-theme_mode [role="radiogroup"] { background: var(--cover-field); }
:is(.st-key-theme_mode, .st-key-sort_order, .st-key-view_mode) [data-baseweb="radio"] { flex: 1; height: 30px; padding: 0 10px; border-radius: 6px; justify-content: center; align-items: center; }

/* スマホアプリと同じ、横に寝かせたリボン。右端がV字に切れ込む。長さは名前に合わせ、入りきらなければ折り返す。 */
.st-key-cover_tabs { padding: 0 24px 14px; flex: none !important; height: auto !important; position: relative; z-index: 11; }
.st-key-cover_tabs :is([data-testid="stElementContainer"], .stRadio) { width: 100% !important; }
.st-key-cover_tabs [role="radiogroup"] { display: flex; flex-wrap: wrap; gap: 9px 6px; width: 100%; }
.st-key-cover_tabs [data-baseweb="radio"] {
  height: 32px; padding: 0 24px 0 12px; border-radius: 4px 0 0 4px; background: var(--cover-field);
  display: flex; align-items: center; clip-path: polygon(0 0, 100% 0, calc(100% - 11.5px) 50%, 100% 100%, 0 100%);
}
html:not(.sb-dragging) .st-key-cover_tabs [data-baseweb="radio"]:not(:has(input:checked)):hover {
  background: linear-gradient(rgba(255,246,228,.14) 0 0), var(--cover-field);
}
.st-key-cover_tabs [data-baseweb="radio"] p { display: flex; align-items: baseline; gap: 7px; font-size: 14px; font-weight: 600; }
/* 件数は名前の後ろに小さく出す。 */
.st-key-cover_tabs [data-baseweb="radio"] strong { order: 1; font-size: 12px; font-weight: 600; }

/* ==== 記事をしおりへドラッグして移動する(DRAG_JSがクラスを付け外しする) ==== */
.st-key-drag_move { position: absolute !important; width: 1px !important; height: 1px; overflow: hidden; clip-path: inset(50%); }
/* 一覧を下まで送っていても落とせるよう、ドラッグ中だけしおりの段を上に固定する。 */
.sb-dragging [data-testid="stLayoutWrapper"]:has(> .st-key-cover_tabs) { position: sticky; top: 64px; z-index: 30; }
.sb-dragging .st-key-cover_tabs { box-shadow: var(--shadow); }
.sb-dragging .st-key-cover_tabs [data-baseweb="radio"] * { pointer-events: none; }
.sb-dragging .st-key-cover_tabs [data-baseweb="radio"]:not(.sb-droppable) { opacity: .45; }
.st-key-cover_tabs [data-baseweb="radio"].sb-over { background: var(--cream) !important; color: var(--on-cream) !important; }
.sb-dragged { opacity: .4; }
/* ドラッグ中にポインタへ付いてくる小さな札。ブラウザが絵として写し取るので、画面の外に置く。 */
.sb-ghost { position: fixed; top: -200px; left: 0; padding: 24px 0 0 12px; pointer-events: none; }
.sb-ghost-chip {
  display: flex; align-items: center; gap: 6px; box-sizing: border-box; max-width: 168px; height: 36px; padding: 4px 8px 4px 4px;
  border-radius: 8px; background: var(--float); color: var(--ink); border: 1px solid var(--outline);
  font: 600 12px/1.3 "Hiragino Sans", "Noto Sans JP", "Yu Gothic UI", "Meiryo", sans-serif;
}
.sb-ghost-chip img { flex: none; width: 38px; height: 26px; object-fit: cover; border-radius: 5px; }
.sb-ghost-chip img.sb-ghost-icon { width: 18px; height: 18px; margin-left: 4px; object-fit: contain; }
.sb-ghost-chip span { min-width: 0; padding-left: 2px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
[class*="st-key-card"][draggable="true"], [class*="st-key-row_"][draggable="true"] { cursor: grab; }

/* ==== 絞り込みの帯 ==== */
[data-testid="stElementContainer"]:has(.sb-list-top) { height: 0; }
[data-testid="stLayoutWrapper"]:has(> .st-key-bar) { position: sticky; top: 60px; z-index: 10; }
.st-key-bar { background: var(--ground); padding: 14px 24px 8px; gap: 8px !important; align-items: center !important; flex-wrap: nowrap !important; }
.st-key-bar > * { flex: none !important; width: auto !important; }
.st-key-bar > :first-child { margin-right: auto; }
.st-key-bar > .st-key-selected_tags { width: 190px !important; }
.st-key-bar > .st-key-selected_year { width: 164px !important; }
.st-key-bar > [class*="st-key-selected_month_"] { width: 140px !important; }
.st-key-bar > .st-key-link_state { width: 144px !important; }
/* タグを何個選んでも、固定の帯の高さを変えない(あふれた札は欄の中で送る)。 */
.st-key-selected_tags [data-baseweb="select"] > div { max-height: 36px; overflow-y: auto; scrollbar-width: none; }
.sb-count { font-size: 13px; white-space: nowrap; }
:is(.st-key-pager_top, .st-key-pager_bottom) { gap: 4px !important; align-items: center !important; flex-wrap: nowrap !important; width: auto !important; }
:is(.st-key-pager_top, .st-key-pager_bottom) > * { flex: none !important; width: auto !important; }
.sb-page { font-size: 13px; font-weight: 600; padding: 0 6px; white-space: nowrap; }
.st-key-pager_bottom { justify-content: flex-end; padding: 0 24px 24px; }
.st-key-search_all { padding: 0 24px 8px; }
.st-key-clear_filters { display: flex; justify-content: center; width: 100% !important; }
.st-key-clear_filters :is(.stButton, button) { width: auto !important; }
.sb-none { padding: 56px 16px 20px; text-align: center; color: var(--ink-2); }
.st-key-notices { padding: 24px 24px 0; }
.st-key-notices:empty, [data-testid="stLayoutWrapper"]:has(> .st-key-notices:empty) { display: none; }
[data-testid="stAlertContainer"] { background: var(--surface) !important; color: var(--ink) !important; border: 1px solid var(--outline); }
[data-testid="stAlertContainer"] * { color: inherit !important; }
[data-testid="stAlertContainer"] p { margin: 0 !important; font-size: 13px; }
/* 種類は左の線とアイコンで見分ける。 */
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]) { border-left: 4px solid var(--primary); }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]) { border-color: var(--danger); border-left-width: 4px; }
/* 通知は右下へ。標準の右上だと、続けてドラッグするときに右端のしおりを隠す。 */
[data-testid="stToastContainer"] { inset: auto 16px 56px auto !important; }
[data-testid="stToast"] { background: var(--float) !important; color: var(--ink) !important; box-shadow: var(--shadow); }
[data-testid="stToast"] * { color: inherit !important; }

/* ==== 記事の壁。1段86pxの格子に、題名だけ=1段・説明あり=2段・画像あり=3段で詰める ==== */
.st-key-wall { display: grid !important; grid-template-columns: repeat(4, minmax(0, 1fr)); grid-auto-rows: 86px; grid-auto-flow: dense; gap: 10px !important; padding: 4px 24px 20px; }
.st-key-wall > :has(> [class*="st-key-card2_"]) { grid-row: span 2; }
.st-key-wall > :has(> [class*="st-key-card3_"]) { grid-row: span 3; }
/* 格子の高さいっぱいまで、間に挟まる入れ物ごとカードを伸ばす。 */
.st-key-wall > [data-testid="stLayoutWrapper"], .st-key-wall [class*="st-key-card"],
.st-key-wall [class*="st-key-card"] > [data-testid="stElementContainer"]:first-child,
.st-key-wall [class*="st-key-card"] :is([data-testid="stMarkdown"], [data-testid="stMarkdownContainer"]) {
  display: grid !important; grid-template: minmax(0, 1fr) / minmax(0, 1fr); width: 100% !important; height: 100% !important;
}
.st-key-wall [class*="st-key-card"] { position: relative; gap: 0 !important; background: var(--surface); border-radius: 10px; }
/* 縁は画像の上にも出るよう、カードにかぶせて描く。 */
.st-key-wall [class*="st-key-card"]::after { content: ""; position: absolute; inset: 0; border: 1px solid var(--edge); border-radius: 10px; pointer-events: none; }
.sb-card { display: flex; flex-direction: column; min-width: 0; min-height: 0; height: 100%; }
.stApp :is(.sb-card, .sb-row) a { color: inherit; text-decoration: none; }
.stApp :is(.sb-card, .sb-row) a:hover { text-decoration: underline; }
.stApp :is(.sb-card, .sb-row) a:focus-visible { outline: 2px solid var(--sel); outline-offset: 1px; }
/* 画像の後ろにサイトのアイコンを敷き、画像を読み込めないときはそれが見えるようにする。 */
.sb-pic { position: relative; height: 154px; flex: none; display: block; overflow: hidden; border-radius: 10px 10px 0 0; background: var(--field) var(--icon) center/32px 32px no-repeat; }
.sb-pic img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; border-radius: 0; }
/* 読めなかった画像にだけ::afterが描かれるので、壊れた画像の印をサイトのアイコンで覆う。 */
.sb-pic img::after, .sb-slot img::after { content: ""; position: absolute; inset: 0; background: var(--field) var(--icon) center/32px 32px no-repeat; }
.sb-slot img::after { background: var(--surface) var(--icon) center/20px 20px no-repeat; }
.sb-in { flex: 1; min-height: 0; overflow: hidden; min-width: 0; display: flex; flex-direction: column; padding: 9px 12px 5px; }
.sb-title, .sb-text { display: -webkit-box; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; flex: none; }
.sb-title { font-weight: 600; font-size: 14px; line-height: 1.42; -webkit-line-clamp: 2; }
.sb-text { font-size: 12.5px; line-height: 1.55; color: var(--ink-2); margin-top: 3px; flex: 0 1 auto; min-height: 0; }
.sb-l1 { -webkit-line-clamp: 1; } .sb-l2 { -webkit-line-clamp: 2; } .sb-l3 { -webkit-line-clamp: 3; } .sb-l5 { -webkit-line-clamp: 5; }
.sb-meta { display: flex; align-items: center; gap: 6px; height: 26px; margin-top: auto; padding-right: 32px; font-size: 12px; color: var(--ink-2); white-space: nowrap; flex: none; }
.sb-meta > * { flex: none; }
/* 透過のアイコンは暗い面で見えなくなるので、ダークだけ明るい下地(icon-bg)を敷く。 */
.sb-meta img { width: 16px; height: 16px; border-radius: 3px; object-fit: contain; background: var(--icon-bg); box-shadow: 0 0 0 1px var(--icon-bg); }
.sb-meta .sb-site { flex: 0 1 auto; min-width: 24px; overflow: hidden; text-overflow: ellipsis; }
.sb-meta .sb-folder { color: var(--ink); font-weight: 600; margin-left: 4px; }
.stApp :is(.sb-card, .sb-row) a.sb-dead { color: var(--primary); font-weight: 600; }
.st-key-wall [class*="st-key-card"] > :has([data-testid="stPopover"]) { position: absolute; right: 6px; bottom: 5px; width: auto !important; }
/* 「⋯」だけを見せる。名前(移動・削除)は読み上げ用に残し、開閉の矢印は消す。 */
.stApp [data-testid="stPopoverButton"] {
  position: relative; width: 32px; min-width: 32px; height: 26px; min-height: 26px; padding: 0; border: 0;
  border-radius: 8px; box-shadow: none; background: none; color: var(--ink-2); justify-content: center;
}
/* 見た目はそのままで、押せる範囲だけ広げる。 */
.st-key-wall [data-testid="stPopoverButton"]::before { content: ""; position: absolute; inset: -5px -6px; }
[data-testid="stPopover"] > div:first-child { display: flex; }
.stApp [data-testid="stPopoverButton"]:hover { background: var(--field); }
.stApp [data-testid="stPopoverButton"] > span { margin: 0; }
.stApp [data-testid="stPopoverButton"] > [data-testid="stMarkdownContainer"] { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
.stApp [data-testid="stPopoverButton"] > div:last-child { display: none; }
[data-testid="stPopoverBody"] { width: 240px !important; min-width: 0 !important; padding: 12px !important; border: 1px solid var(--line) !important; border-radius: 12px !important; box-shadow: var(--shadow) !important; }
[data-testid="stPopoverBody"] [data-testid="stVerticalBlock"] { gap: 8px !important; }
[data-testid="stPopoverBody"] [data-testid="stWidgetLabel"] p { font-size: 12.5px; color: var(--ink); }
[data-testid="stPopoverBody"] [data-baseweb="select"] > div, [data-testid="stPopoverBody"] button { background: var(--surface) !important; border: 1px solid var(--outline) !important; }
[data-testid="stPopoverBody"] [class*="st-key-del_"] button:has(strong) { background: var(--danger) !important; color: var(--on-danger) !important; border-color: transparent !important; }
.st-key-bar .st-key-undo button p { font-weight: 600; }

/* ==== 台帳。1件1行で、フォルダを行の右端で直接変える ==== */
.st-key-ledger { gap: 0 !important; margin: 4px 24px 20px; width: auto !important; background: var(--surface); border-radius: 10px; outline: 1px solid var(--edge); outline-offset: -1px; }
[class*="st-key-row_"] {
  display: grid !important; grid-template-columns: minmax(0, 1fr) 160px 32px; gap: 0 12px !important; align-items: center !important;
  min-height: 41px; padding: 4px 12px; border-bottom: 1px solid var(--line);
}
.st-key-ledger > :last-child [class*="st-key-row_"] { border-bottom: 0; }
[class*="st-key-row_"] > * { width: 100% !important; min-width: 0 !important; }
[class*="st-key-row_"] [data-baseweb="select"] > div { min-height: 32px !important; height: 32px !important; font-size: 12.5px; background: var(--field) !important; }
.stApp [class*="st-key-row_"] [data-testid="stPopoverButton"] { height: 32px; }
.sb-row { display: grid; grid-template-columns: 78px 60px minmax(0, 1fr) 168px; gap: 0 12px; align-items: center; }
.sb-date { font-size: 12.5px; color: var(--ink-2); text-align: right; white-space: nowrap; }
.sb-date b { color: var(--ink); }
.sb-slot { position: relative; display: block; height: 32px; border-radius: 5px; overflow: hidden; background: var(--icon) center/20px 20px no-repeat, linear-gradient(var(--icon-bg) 0 0) center/24px 24px no-repeat; }
.sb-tall .sb-slot { height: 42px; }
.sb-slot img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; border-radius: 0; }
.sb-line { display: flex; gap: 10px; align-items: baseline; min-width: 0; }
.sb-row :is(.sb-name, .sb-desc, .sb-from) { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.sb-name { font-weight: 600; font-size: 14px; }
.sb-desc, .sb-from { font-size: 12.5px; color: var(--ink-2); }
.sb-row .sb-dead { font-size: 12px; flex: none; }
.sb-under { display: none; }
/* 題名がURLのままの記事は、本物の題名より控えめにする。 */
.stApp :is(.sb-card, .sb-row) a.sb-raw { font-weight: 400; color: var(--ink-2); }

/* 説明文の無い画像カードは、余った高さを画像に回す。 */
@media (min-width: 701px) {
  .sb-s3:not(:has(.sb-text)) .sb-pic { flex: 1 1 154px; height: auto; min-height: 154px; }
  .sb-s3:not(:has(.sb-text)) .sb-in { flex: none; }
}

/* ==== 幅が狭いとき ==== */
@media (max-width: 1200px) {
  .st-key-wall { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (max-width: 1540px) { .st-key-bar { flex-wrap: wrap !important; } }
/* しおりを小さめにする幅。1200px以下のほか、1920px前後でも、そのままだと最後の1〜2枚だけが2行目に落ちるため。 */
@media (max-width: 1200px), (min-width: 1800px) and (max-width: 2100px) {
  .st-key-cover_tabs [role="radiogroup"] { gap: 8px 5px; }
  .st-key-cover_tabs [data-baseweb="radio"] { padding: 0 19px 0 9px; }
  .st-key-cover_tabs [data-baseweb="radio"] p { font-size: 13px; gap: 5px; }
  .st-key-cover_tabs [data-baseweb="radio"] strong { font-size: 11px; }
}
/* しおりが1行に収まる幅では、しおりの行も表紙の上段(64px)のすぐ下に固定し、絞り込みの帯をその下(+54px)にずらす。
   フォルダが増えても2行にせず、しおりを縮めて1行を保つ(2行になると帯に重なるため)。 */
@media (min-width: 1800px) {
  [data-testid="stLayoutWrapper"]:has(> .st-key-cover_tabs),
  .sb-dragging [data-testid="stLayoutWrapper"]:has(> .st-key-cover_tabs) { position: sticky; top: 64px; z-index: 30; }
  [data-testid="stLayoutWrapper"]:has(> .st-key-bar) { top: 118px; }
  .st-key-cover_tabs [role="radiogroup"] { flex-wrap: nowrap; }
  .st-key-cover_tabs [data-baseweb="radio"], .st-key-cover_tabs [data-baseweb="radio"] > div:last-child { min-width: 0; overflow: hidden; }
}
@media (min-width: 701px) and (max-width: 1400px) {
  .st-key-bar > [data-testid="stLayoutWrapper"]:has(> .st-key-pager_top) { margin-left: auto; }
}
@media (max-width: 900px) { .st-key-wall { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 700px) {
  [data-testid="stLayoutWrapper"]:has(> .st-key-cover_top), [data-testid="stLayoutWrapper"]:has(> .st-key-bar) { position: static; }
  .sb-dragging [data-testid="stLayoutWrapper"]:has(> .st-key-cover_tabs) { top: 0; }
  .st-key-cover_top { flex-wrap: wrap !important; padding: 10px 12px; gap: 8px !important; }
  .sb-brand { margin: 0; }
  .st-key-theme_mode { order: 1; margin-left: auto; }
  .st-key-query { order: 2; flex: 1 0 100% !important; }
  [class*="st-key-save_url_input_"] { order: 3; margin: 0; flex: 1 1 0 !important; }
  .st-key-save_button { order: 4; }
  .st-key-cover_tabs { padding: 0 0 14px 12px; }
  .st-key-cover_tabs [role="radiogroup"] { display: grid; grid-template-rows: 32px 32px; grid-auto-flow: column; grid-auto-columns: max-content; overflow-x: auto; scrollbar-width: none; }
  .st-key-bar { padding: 14px 12px 8px; }
  .st-key-bar > :first-child { order: -2; }
  .st-key-bar > [data-testid="stLayoutWrapper"]:has(> .st-key-pager_top) { order: -1; }
  .st-key-bar > .st-key-selected_tags, .st-key-bar > .st-key-selected_year, .st-key-bar > .st-key-link_state, .st-key-bar > [class*="st-key-selected_month_"] { flex: 1 1 40% !important; width: auto !important; min-width: 0; }
  .st-key-bar > .st-key-sort_order { flex: 1 1 100% !important; order: 1; }
  .st-key-bar > .st-key-reshuffle { order: 2; }
  .st-key-notices { padding: 24px 12px 0; }
  .st-key-pager_bottom { padding: 0 12px 24px; }
  .st-key-wall { grid-template-columns: minmax(0, 1fr); grid-auto-rows: auto; gap: 8px !important; padding: 4px 12px 20px; }
  .st-key-wall > [data-testid="stLayoutWrapper"] { grid-row: auto !important; }
  .st-key-wall > [data-testid="stLayoutWrapper"], .st-key-wall [class*="st-key-card"],
  .st-key-wall [class*="st-key-card"] > [data-testid="stElementContainer"]:first-child,
  .st-key-wall [class*="st-key-card"] :is([data-testid="stMarkdown"], [data-testid="stMarkdownContainer"]) { grid-template-rows: auto; }
  .sb-card { min-height: 84px; }
  .sb-s3 { flex-direction: row; min-height: 104px; }
  .sb-s3 .sb-pic { width: 112px; height: auto; border-radius: 10px 0 0 10px; }
  .sb-s3 .sb-text { display: none; }
  .sb-s3 .sb-meta:has(.sb-folder) .sb-site { display: none; }
  .sb-text { -webkit-line-clamp: 2; }
  .sb-meta { height: 32px; padding-right: 40px; }
  .stApp [data-testid="stPopoverButton"], .stApp [class*="st-key-row_"] [data-testid="stPopoverButton"] { width: 40px; height: 36px; }
  .st-key-ledger { margin: 4px 12px 20px; }
  /* 題名の下の行に、日付・フォルダの選択欄・「⋯」を並べる。 */
  [class*="st-key-row_"] { display: block !important; position: relative; padding: 6px 10px; }
  [class*="st-key-row_"] > :nth-child(2) { position: absolute; right: 48px; bottom: 5px; width: 116px !important; }
  [class*="st-key-row_"] > :nth-child(3) { position: absolute; right: 4px; bottom: 3px; width: 40px !important; }
  .sb-row { grid-template-columns: 60px minmax(0, 1fr); gap: 0 10px; }
  .sb-row > .sb-date, .sb-row > .sb-from, .sb-desc, .sb-line .sb-dead { display: none; }
  .sb-name { white-space: normal !important; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow-wrap: anywhere; line-height: 1.4; }
  .sb-under .sb-from { display: none; }
  /* 右側に選択欄が重なるので、日付の幅で折り返して「リンク切れ」を下に出す。 */
  .sb-under { display: flex; flex-wrap: wrap; align-content: center; align-items: center; width: 84px; height: 34px; gap: 0 6px; line-height: 16px; font-size: 12px; color: var(--ink-2); white-space: nowrap; }
}
"""


def build_theme_css(theme_mode: str) -> str:
    palette = PALETTE["dark" if theme_mode == "ダーク" else "light"]
    variables = " ".join(f"--{k}: {v};" for k, v in palette.items())
    return f"<style>:root {{ {variables} }}{THEME_CSS.replace('__BRAND_MARK__', BRAND_MARK)}</style>"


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


def notify(kind: str, text: str, toast: bool = True) -> None:
    """知らせを、次に画面を描くとき表紙の下に出す(操作のコールバックの中からでも同じ場所に出すため)。"""
    st.session_state.setdefault("notices", []).append((kind, text))
    if toast:
        # 一覧を下まで送っていると表紙の下は見えないので、固定位置の通知でも知らせる。
        st.toast(text, icon=NOTICE_ICONS[kind], duration="long" if kind == "error" else "short")


def queue_command(command: dict) -> bool:
    """`abscrapbook-inbox` に命令ファイルを1つ書き込む。設定が無ければ False(通信しない)。

    ファイル名の先頭はタイムスタンプ(ミリ秒)にして、Android側(`InboxProcessor`)が
    名前の昇順=古い順に処理できるようにしている。
    """
    cfg = inbox_cfg()
    if cfg is None:
        notify(
            "error",
            "PCからの保存・移動・削除には、ダッシュボードのSecretsに`[github_inbox]`の設定が必要です。"
            "詳しくは「デプロイ手順.md」を参照してください。"
        )
        return False
    filename = f"commands/{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}.json"
    try:
        put_json(cfg, filename, command, f"ダッシュボードからの指示: {command['type']}")
        return True
    except Exception as e:
        notify("error", f"指示を送信できませんでした({error_text(e)})。少しおいてもう一度お試しください")
        return False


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


def favicon_url(domain: str) -> str:
    # サイト名(siteName)が入っている記事は全体の1%未満のため、URLから必ず作れる
    # ドメイン名とファビコンを「どこの記事か」の手がかりにしている。
    return f"https://www.google.com/s2/favicons?domain={quote(domain)}&sz=64"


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


def matches_words(a: dict, info: dict, words: list[str]) -> bool:
    """検索語をすべて含むか。題名・要約・説明文・タグ・サイト名・ドメインを見る。"""
    haystack = fold(" ".join([
        a["title"], a.get("summary") or "", a.get("excerpt") or "", info.get("desc") or "",
        a.get("siteName") or "", site_domain(a["url"]), *a.get("tags", []),
    ]))
    for word in words:
        if word in haystack:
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
TEXT_LINE_WIDTH = 50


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
    href = wayback_url(a["url"], a["savedAt"]) if info.get("dead") else a["url"]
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
    icon = f"url({favicon_url(domain)})" if domain else "none;--icon-bg:transparent"
    return f'<a class="{css_class}" {link} tabindex="-1" aria-hidden="true" style="--icon:{icon}">{img}</a>'


def row_html(a: dict, info: dict, text: str, mark_year: bool) -> str:
    link = article_link(a, info)
    saved = format_date(a["savedAt"])
    date_html = f"<b>{saved[:4]}</b>{saved[4:]}" if mark_year else saved
    site = escape(a.get("siteName") or site_domain(a["url"]))
    dead = dead_html(info, link)
    raw = " sb-raw" if is_raw_url(a["title"]) else ""
    desc = f'<div class="sb-desc">{escape(text)}</div>' if text else ""
    return one_line(
        f'<div class="sb-row{" sb-tall" if text or info.get("image") else ""}"><div class="sb-date">{date_html}</div>'
        f'{picture_html(a, info, "sb-slot", link)}'
        f'<div style="min-width:0"><div class="sb-line"><a class="sb-name{raw}" {link}>{escape(display_title(a))}</a>{dead}</div>{desc}'
        f'<div class="sb-under"><span class="sb-from">{site}</span><span>{saved}</span>{dead}</div></div>'
        f'<div class="sb-from">{site}</div></div>'
    )


def card_html(a: dict, info: dict, size: int, text: str, folder_name: str | None) -> str:
    domain = site_domain(a["url"])
    link = article_link(a, info)
    raw = " sb-raw" if is_raw_url(a["title"]) else ""
    parts = [f'<div class="sb-card sb-s{size}">']
    if size == 3:
        parts.append(picture_html(a, info, "sb-pic", link))
    parts.append(f'<div class="sb-in"><a class="sb-title{raw}" {link}>{escape(display_title(a))}</a>')
    if text:
        long_title = text_width(display_title(a)) > TITLE_LINE_WIDTH
        lines = {1: 1, 2: 5, 3: 2 if long_title else 3}[size]
        parts.append(f'<div class="sb-text sb-l{lines}">{escape(text)}</div>')
    parts.append('<div class="sb-meta">')
    if domain:
        parts.append(f'<img src="{favicon_url(domain)}" alt="" referrerpolicy="no-referrer"><span class="sb-site">{escape(a.get("siteName") or domain)}</span>')
    parts.append(f'<span>{format_date(a["savedAt"])}</span>')
    if folder_name:
        parts.append(f'<span class="sb-folder">{escape(folder_name)}</span>')
    parts.append(dead_html(info, link))
    parts.append("</div></div></div>")
    return one_line("".join(parts))


# ---- データ ----

backup, source = load_data()
enrich = load_enrich(source)

for key, default in (
    ("pending_moves", {}),
    ("pending_deletes", set()),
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
    if not queue_command({"type": "save", "url": url}):
        return False
    notify("success", f"保存の指示を送信しました: `{url}`  \n次にスマホでAB Scrapbookを開くと取り込まれます。")
    # 保存成功のたびに入力欄のキーを変えて別の部品扱いにする。同じキーのまま値を消すだけだと、
    # ブラウザ側に残った入力値が復元されて消えないことがあるため。
    st.session_state["save_url_input_seq"] += 1
    # クエリパラメータも消して、リロードしても同じURLが二重に保存されないようにする。
    for key in ("action", "url"):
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


def article_url(article_id: int) -> str | None:
    """指示に添えるURL。端末を入れ直すと記事のidが変わるので、スマホ側はidとURLの両方が合うときだけ適用する。"""
    return next((a["url"] for a in arts if a["id"] == article_id), None)


def plain_title(a: dict, limit: int) -> str:
    """Markdownとして解釈される記号を除いた短い題名(通知や部品の名前用)。"""
    title = " ".join(re.sub(r"[\[\]*_`:$~<>#\\]", " ", display_title(a)).split())
    return title if len(title) <= limit else title[:limit] + "…"


def do_move(article_id: int, target_key) -> bool:
    target_collection_id = None if target_key == FOLDER_UNCLASSIFIED else target_key
    command = {"type": "move", "articleId": article_id, "url": article_url(article_id), "collectionId": target_collection_id}
    if not queue_command(command):
        return False
    article = next(a for a in arts if a["id"] == article_id)
    title = plain_title(article, 20)
    # 直前の1件だけ「元に戻す」で取り消せるようにする(元のフォルダへの移動をもう一度送る)。
    st.session_state["last_move"] = (article_id, current_folder(article))
    original = next((a.get("collectionId") for a in backup["articles"] if a["id"] == article_id), None)
    st.session_state.pending_moves[article_id] = (target_collection_id, original)
    st.session_state.confirm_delete_id = None
    request_close_popover()
    st.toast(f"「{title}」を{folder_names.get(target_key, '?')}へ移しました", icon=":material/drive_file_move:")
    return True


def undo_move() -> None:
    article_id, folder_key = st.session_state["last_move"]
    if any(a["id"] == article_id for a in arts) and do_move(article_id, folder_key):
        st.session_state.pop("last_move")


def on_move_select(article_id: int, current_key) -> None:
    # 移動先のセレクトボックスで選んだ時点で即座に移動する(確認ボタンは挟まない)。
    # 送信に失敗したら、選択表示だけ変わったままにならないよう元のフォルダに戻す。
    widget_key = f"move_{article_id}"
    target_key = st.session_state[widget_key]
    if target_key != current_key and not do_move(article_id, target_key):
        st.session_state[widget_key] = current_key


def current_folder(a: dict):
    return a["collectionId"] if a["collectionId"] in folder_names else FOLDER_UNCLASSIFIED


def on_drag_move() -> None:
    """DRAG_JS が隠し入力欄に書いた「記事ID:しおりの番号:連番」を読んで移動する。"""
    parts = st.session_state.get("drag_move", "").split(":")
    st.session_state["drag_move"] = ""
    try:
        article_id, index = int(parts[0]), int(parts[1])
        target_key = folder_options[index]
    except (ValueError, IndexError):
        return
    article = next((a for a in arts if a["id"] == article_id), None)
    if article is None or index < 1 or target_key == current_folder(article):
        return
    do_move(article_id, target_key)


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


def on_delete_click(article_id: int) -> None:
    # 放置している間は画面が描き直されず確認ボタンが残るので、期限は押されたときにも確かめる。
    if not is_confirming_delete(article_id):
        ask_delete(article_id)
    # 「削除」と確認は同じ場所に出るので、ダブルクリックで確認まで通り抜けないようにする。
    elif time.time() - st.session_state["_confirm_asked_at"] >= CONFIRM_MIN_SEC:
        do_delete(article_id)


def do_delete(article_id: int) -> None:
    if queue_command({"type": "delete", "articleId": article_id, "url": article_url(article_id)}):
        st.session_state.pending_deletes.add(article_id)
        if st.session_state.get("last_move", (None,))[0] == article_id:
            st.session_state.pop("last_move")
        st.session_state.confirm_delete_id = None
        st.session_state["_deleted_at"] = time.time()
        request_close_popover()
        title = next((plain_title(a, 20) for a in arts if a["id"] == article_id), "")
        st.toast(f"「{title}」を削除しました(スマホのゴミ箱から戻せます)", icon=":material/delete:")


def clear_filters() -> None:
    st.session_state.update(query="", selected_tags=[], selected_year=0, link_state=LINK_ANY)


def search_all_folders() -> None:
    st.session_state["selected_folder"] = FOLDER_ALL


def reshuffle() -> None:
    st.session_state["shuffle_seed"] = random.randrange(1 << 30)


def remember_view() -> None:
    if st.session_state["view_mode"] == VIEW_LEDGER:
        st.query_params["view"] = "list"
    else:
        st.query_params.pop("view", None)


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
if prefill_url and st.session_state.get("auto_save_tried") != prefill_url:
    st.session_state["auto_save_tried"] = prefill_url
    if save_url(prefill_url):
        prefill_url = ""
    elif is_web_url(prefill_url):
        notify("warning", "ブックマークレットから開いたURLの自動保存に失敗しました。「保存する」で再送できます。")


# 移動・削除の指示はまだGitHub上のlatest.jsonには反映されない(スマホが次に起動したときに反映される
# ため)。送信直後から一覧に反映して見えるよう、このセッション内だけで見た目上の状態を上書きする。
def effective_articles(data: dict) -> list[dict]:
    # 送ったあとで元データのフォルダが変わったら(スマホに反映された、スマホで別に動かした)、上書きをやめる。
    raw = {a["id"]: a.get("collectionId") for a in data["articles"]}
    moves = {i: v for i, v in st.session_state.pending_moves.items() if i in raw and raw[i] == v[1]}
    st.session_state.pending_moves = moves
    st.session_state.pending_deletes &= raw.keys()
    deletes = st.session_state.pending_deletes  # session_stateの読み出しは遅いので、ループの外で1回だけ
    result = []
    for a in data["articles"]:
        if a["id"] in deletes:
            continue
        collection_id = moves[a["id"]][0] if a["id"] in moves else a.get("collectionId")
        result.append({**a, "collectionId": collection_id})
    result.sort(key=lambda a: a["savedAt"], reverse=True)
    return result


arts = effective_articles(backup)

folder_names: dict = {FOLDER_ALL: "すべて", FOLDER_UNCLASSIFIED: "未分類"}
for c in backup["collections"]:
    folder_names[c["id"]] = c["name"]
folder_options = list(folder_names)

folder_counts = {k: 0 for k in folder_options}
tag_counts: dict[str, int] = {}
for a in arts:
    folder_counts[FOLDER_ALL] += 1
    folder_counts[a["collectionId"] if a["collectionId"] in folder_counts else FOLDER_UNCLASSIFIED] += 1
    for t in a.get("tags", []):
        tag_counts[t] = tag_counts.get(t, 0) + 1


# 記事のカード(行)を上のしおりへドラッグして移動する。Streamlitにはドラッグの部品が無いため、
# 親ドキュメントで操作を受け取り、結果を隠し入力欄(drag_move)に書き込んでPython側へ渡す。
# 書き込み用トークンはブラウザに渡らず、送信はいつもどおりサーバー側のdo_moveが行う。
# iframeが作り直されたときに二重に反応しないよう、前回の登録を外してから付け直す。
DRAG_JS = """
<script>
(function () {
  var win = window.parent, doc = win.document, root = doc.documentElement;
  if (win.__sbDragCleanup) { try { win.__sbDragCleanup(); } catch (e) {} }
  var item = null, ghost = null, seq = Date.now();
  // Streamlitの画面は英語(lang="en")扱いなので、読み上げのために日本語と示す。
  root.lang = 'ja';
  // 見えない受け渡し用の欄とこのiframeには、Tabキーで止まらないようにする。
  var sink = doc.querySelector('.st-key-drag_move input');
  if (sink) { sink.tabIndex = -1; sink.setAttribute('aria-hidden', 'true'); }
  if (window.frameElement) { window.frameElement.tabIndex = -1; }
  var ITEM = '[class*="st-key-card"], [class*="st-key-row_"]';
  function closest(target, selector) { return target && target.closest ? target.closest(selector) : null; }
  function tabs() { return Array.prototype.slice.call(doc.querySelectorAll('.st-key-cover_tabs [data-baseweb="radio"]')); }
  // しおりの隙間や切れ込みの上でも、すぐ隣(6pxまで)のしおりに落とせるようにする。
  function tabAt(e) {
    if (!closest(e.target, '.st-key-cover_tabs')) { return null; }
    return tabs().filter(function (t) {
      var b = t.getBoundingClientRect(), m = 6;
      return t.classList.contains('sb-droppable') && e.clientX >= b.left - m && e.clientX <= b.right &&
        e.clientY >= b.top - m && e.clientY <= b.bottom + m;
    })[0] || null;
  }
  function mark(tab) { tabs().forEach(function (t) { t.classList.toggle('sb-over', t === tab); }); }
  function articleId(el) { var m = /st-key-(?:card\\d|row)_(\\d+)/.exec(el.className); return m && m[1]; }
  function makeGhost(el) {
    var wrap = doc.createElement('div'), chip = doc.createElement('div'), name = doc.createElement('span');
    wrap.className = 'sb-ghost'; chip.className = 'sb-ghost-chip';
    // 読み込めている画像だけを使い、無ければサイトのアイコンにする。
    var img = Array.prototype.slice.call(el.querySelectorAll('.sb-pic img, .sb-slot img, .sb-meta img'))
      .filter(function (i) { return i.complete && i.naturalWidth > 0; })[0];
    if (img) {
      var small = img.cloneNode(); small.removeAttribute('loading');
      if (img.closest('.sb-meta')) { small.className = 'sb-ghost-icon'; }
      chip.appendChild(small);
    }
    var title = el.querySelector('.sb-title, .sb-name');
    name.textContent = title ? title.textContent : '';
    chip.appendChild(name); wrap.appendChild(chip); doc.body.appendChild(wrap);
    return wrap;
  }
  function onDown(e) {
    var el = closest(e.target, ITEM);
    // 入力欄やボタンの上から始めた操作は、ドラッグにしない。
    if (el) { el.draggable = !closest(e.target, 'button, input, [data-baseweb="select"]'); }
  }
  function onStart(e) {
    var el = closest(e.target, ITEM);
    if (!el || !articleId(el)) { return; }
    item = el;
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', articleId(el));
    // カードのままだと大きくてしおりが隠れるので、小さな札に替える。札の左上の余白の角を
    // ポインタに合わせ、札がポインタの右下に来るようにする(狙う場所を隠さないため)。
    ghost = makeGhost(el);
    e.dataTransfer.setDragImage(ghost, 0, 0);
    // dragstartの最中に見た目を変えるとChromeがドラッグを取り消すことがあるので、一拍おく。
    win.setTimeout(function () {
      if (!item) { return; }
      root.classList.add('sb-dragging'); item.classList.add('sb-dragged');
      // 「すべて」(先頭)と、いま開いているフォルダには落とせない。
      tabs().forEach(function (t, i) { t.classList.toggle('sb-droppable', i > 0 && !t.querySelector('input').checked); });
    }, 0);
  }
  function onOver(e) {
    if (!item) { return; }
    var tab = tabAt(e); mark(tab);
    if (tab) { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; }
  }
  function finish() {
    if (ghost) { ghost.remove(); ghost = null; }
    root.classList.remove('sb-dragging');
    if (item) { item.classList.remove('sb-dragged'); item.draggable = false; }
    tabs().forEach(function (t) { t.classList.remove('sb-over', 'sb-droppable'); });
    item = null;
  }
  function onDrop(e) {
    if (!item) { return; }
    var tab = tabAt(e), id = articleId(item), index = tabs().indexOf(tab);
    if (tab) { e.preventDefault(); }
    finish();
    var input = doc.querySelector('.st-key-drag_move input');
    if (!tab || !input) { return; }
    // Reactに変更として気づかせるため、標準のsetterで書いてからinputイベントを送る。
    Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype, 'value').set.call(input, id + ':' + index + ':' + (++seq));
    input.dispatchEvent(new win.Event('input', { bubbles: true }));
    // st.text_inputは、欄からフォーカスが外れたときに値を確定してPython側へ送る。
    win.setTimeout(function () { input.dispatchEvent(new win.FocusEvent('focusout', { bubbles: true })); }, 50);
  }
  var events = [['pointerdown', onDown], ['dragstart', onStart], ['dragover', onOver], ['drop', onDrop], ['dragend', finish]];
  events.forEach(function (x) { doc.addEventListener(x[0], x[1], true); });
  win.__sbDragCleanup = function () { finish(); events.forEach(function (x) { doc.removeEventListener(x[0], x[1], true); }); };
})();
</script>
"""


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
    st.radio("配色", options=["ライト", "ダーク"], key="theme_mode", horizontal=True, label_visibility="collapsed")

with st.container(key="cover_tabs"):
    # 未整理の記事を片付けるのが主な使い方なので、初回表示は「すべて」ではなく「未分類」を選ぶ。
    keep_choice("selected_folder", FOLDER_UNCLASSIFIED, folder_options)
    selected_folder = st.radio(
        "フォルダ",
        options=folder_options,
        format_func=lambda k: f"**{folder_counts[k]:,}** {folder_names[k]}",
        key="selected_folder",
        horizontal=True,
        label_visibility="collapsed",
    )

# DRAG_JSの書き込み先。画面には見せない。
st.text_input("ドラッグ移動の受け取り", key="drag_move", label_visibility="collapsed", on_change=on_drag_move)
components.html(DRAG_JS, height=0)

with st.container(key="notices"):
    if source != "GitHub":
        st.info(
            f"現在は{source}を表示しています。本番の記事を出すには、GitHub連携の設定(secrets)が必要です。"
            "詳しくは「デプロイ手順.md」を参照してください。"
        )
    for kind, text in st.session_state.pop("notices", []):
        {"error": st.error, "warning": st.warning, "success": st.success}[kind](text, icon=NOTICE_ICONS[kind])

# ページ送り後にここまでスクロールを戻す。
st.markdown('<div class="sb-list-top"></div>', unsafe_allow_html=True)


# ---- 絞り込みの帯 ----

def in_folder(a: dict) -> bool:
    return selected_folder in (FOLDER_ALL, current_folder(a))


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
    if "last_move" in st.session_state:
        st.button("移動を元に戻す", key="undo", on_click=undo_move)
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
    # 壁=画像を眺める、台帳=1件1行で多く見渡して片付ける。選んだ方はURLに残し、
    # 再読み込みやブックマークでも同じ見せ方で開くようにする。
    keep_choice("view_mode", VIEW_LEDGER if qp.get("view") == "list" else VIEW_WALL, [VIEW_WALL, VIEW_LEDGER])
    view_mode = st.radio(
        "見せ方",
        options=[VIEW_WALL, VIEW_LEDGER],
        key="view_mode",
        horizontal=True,
        label_visibility="collapsed",
        on_change=remember_view,
    )


query_words = fold(unquote(query)).split()


def matches_except_folder(a: dict) -> bool:
    if not matches_link_state(enrich.get(a["url"], {}), link_state):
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
ARTICLES_PER_PAGE = 50
filter_key = (
    selected_folder, tuple(sorted(selected_tags)), tuple(query_words),
    selected_year, selected_month, link_state, sort_order, st.session_state.get("shuffle_seed"),
)
if st.session_state.get("_filter_key") != filter_key:
    st.session_state["_filter_key"] = filter_key
    st.session_state["confirm_delete_id"] = None
    st.session_state["page"] = 1

total_pages = max(1, -(-len(visible) // ARTICLES_PER_PAGE))
page = min(max(st.session_state["page"], 1), total_pages)
st.session_state["page"] = page
page_start = (page - 1) * ARTICLES_PER_PAGE
page_articles = visible[page_start : page_start + ARTICLES_PER_PAGE]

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

# 初回は未分類を開くため、検索してもほかのフォルダにある記事に気づけない。件数を添えて知らせる。
if len(hits) > len(visible):
    st.button(f"すべてのフォルダから探す ({len(hits):,}件)", key="search_all", on_click=search_all_folders)

if not visible:
    filtered = bool(query_words or selected_tags or selected_year or link_state != LINK_ANY)
    if filtered:
        empty_text = "条件に一致する記事がありません。"
    elif selected_folder == FOLDER_UNCLASSIFIED:
        empty_text = "未分類の記事はありません。すべて片付いています。"
    else:
        empty_text = "このフォルダに記事はありません。"
    st.markdown(f'<div class="sb-none">{empty_text}</div>', unsafe_allow_html=True)
    if filtered:
        st.button("絞り込みを解除", key="clear_filters", on_click=clear_filters)


def render_move_select(a: dict, show_label: bool) -> None:
    current = current_folder(a)
    # 選択欄は前の値を覚えているので、ドラッグでの移動やスマホ側の変更に合わせて毎回入れ直す。
    st.session_state[f"move_{a['id']}"] = current
    st.selectbox(
        "フォルダ" if show_label else f"フォルダ: {plain_title(a, 40)}",
        options=move_options,
        format_func=lambda k: folder_names.get(k, "?"),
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


def render_wall() -> None:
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
                    render_delete_button(a)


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
                st.markdown(row_html(a, info, article_text(a, info), mark_year), unsafe_allow_html=True)
                render_move_select(a, show_label=False)
                with st.popover(f"削除: {plain_title(a, 40)}", icon=":material/more_horiz:"):
                    render_delete_button(a)


if page_articles:
    if view_mode == VIEW_LEDGER:
        render_ledger()
    else:
        render_wall()

if total_pages > 1:
    render_pager("bottom")


# StreamlitにはPython側から画面のスクロール位置を動かすAPIが無いため、高さ0のiframe
# (components.html)を挿し込み、その中から親ドキュメント(=アプリ本体。srcdocのiframeなので
# 同一オリジンとして触れる)を操作している。
# __SEQ__ はページ送りのたびに変わる使い捨ての値。これが無いと生成HTMLが前回と同一になり、
# Streamlitがiframeを作り直さないため、2回続けてページ送りしたときに2回目が効かない。
SCROLL_TO_LIST_TOP_JS = """
<script>
(function () {
  var seq = __SEQ__;
  var parentWin = window.parent;
  var doc = parentWin.document;
  var tries = 0;
  function scrollToListTop() {
    var anchor = doc.querySelector(".sb-list-top");
    if (!anchor) {
      // 描画が終わる前に走ることがあるので、見つかるまで少し待って繰り返す。
      if (tries++ < 40) { parentWin.setTimeout(scrollToListTop, 50); }
      return;
    }
    // 表紙の上段としおりの行は、画面の幅によって上部に固定表示(sticky)される。
    // 固定されているものの高さのぶん手前で止めないと、一覧の先頭が隠れてしまう。
    var offset = 0;
    [".st-key-cover_top", ".st-key-cover_tabs"].forEach(function (selector) {
      var part = doc.querySelector(selector);
      if (part && parentWin.getComputedStyle(part.parentElement).position === "sticky") {
        offset += part.getBoundingClientRect().height;
      }
    });
    // スクロールしている器はwindowではなくStreamlitの本文領域なので、
    // アンカーから遡って実際にスクロールできる祖先を探す。
    var box = anchor.parentElement;
    while (box && box !== doc.body) {
      var style = parentWin.getComputedStyle(box);
      if (/(auto|scroll)/.test(style.overflowY) && box.scrollHeight > box.clientHeight) { break; }
      box = box.parentElement;
    }
    if (box && box !== doc.body) {
      var top = anchor.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop - offset;
      box.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
    } else {
      var y = anchor.getBoundingClientRect().top + parentWin.scrollY - offset;
      parentWin.scrollTo({ top: Math.max(0, y), behavior: "smooth" });
    }
  }
  scrollToListTop();
})();
</script>
"""

# 窓の外を押したのと同じ合図を送って、「⋯」の窓を閉じる(Python側から閉じる手段が無いため)。
CLOSE_POPOVER_JS = """
<script>
(function () {
  var seq = __SEQ__, win = window.parent;
  ["pointerdown", "mousedown", "mouseup", "click"].forEach(function (type) {
    win.document.body.dispatchEvent(new win.MouseEvent(type, { bubbles: true }));
  });
})();
</script>
"""

close_seq = st.session_state.pop("_close_popover", None)
if close_seq is not None:
    components.html(CLOSE_POPOVER_JS.replace("__SEQ__", str(close_seq)), height=0)

# ページ送りの直後だけ、記事一覧の先頭までスクロールし直す。すべて描画し終えてから
# 動かしたいので、スクリプトの最後で呼ぶ。
scroll_seq = st.session_state.pop("_scroll_to_list_top", None)
if scroll_seq is not None:
    components.html(SCROLL_TO_LIST_TOP_JS.replace("__SEQ__", str(scroll_seq)), height=0)
