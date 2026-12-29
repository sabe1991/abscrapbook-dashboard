"""GitHub Contents API の薄いラッパー(Python版)。

Android側の`GitHubContentsClient.kt`(ABScrapbookリポジトリ)と同じ考え方で、
このダッシュボードが使う分だけ(単一ファイルの取得・作成/更新)を実装する。
一覧取得・削除はAndroid側(inboxの消し込み)でしか使わないためこちらには無い。
"""
from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass, field

import requests

API_BASE = "https://api.github.com"
PUT_ATTEMPTS = 3


@dataclass(frozen=True)
class RepoConfig:
    repo: str
    token: str = field(repr=False)  # エラー表示などに紛れ込まないようにする
    branch: str = "main"


def get_json(cfg: RepoConfig, path: str) -> tuple[dict | None, str | None]:
    """ファイルを取得してJSONとしてパースする。存在しなければ (None, None) を返す。"""
    url = f"{API_BASE}/repos/{cfg.repo}/contents/{path}"
    resp = requests.get(url, headers=_headers(cfg), params={"ref": cfg.branch}, timeout=20)
    if resp.status_code == 404:
        return None, None
    resp.raise_for_status()
    body = resp.json()
    sha = body["sha"]
    if body.get("content"):
        raw = base64.b64decode(body["content"])
    else:
        # Contents API は1MBを超えるファイルだと content が空になる仕様のため、
        # その場合は Git Blobs API から取り直す(100MBまで対応)。
        blob_resp = requests.get(
            f"{API_BASE}/repos/{cfg.repo}/git/blobs/{sha}", headers=_headers(cfg), timeout=30
        )
        blob_resp.raise_for_status()
        raw = base64.b64decode(blob_resp.json()["content"])
    content = raw.decode("utf-8")
    try:
        return json.loads(content), sha
    except json.JSONDecodeError as e:
        raise RuntimeError(f"{path} の中身がJSONとして読めません({len(content):,}文字)") from e


def put_json(cfg: RepoConfig, path: str, data: dict, message: str, sha: str | None = None) -> None:
    """ファイルを作成/更新する。[sha]は更新時のみ指定する(新規作成時はNone)。

    ほかの端末の書き込みと重なった409や、通信の一時的な失敗は、同じファイル名のまま試し直す。
    名前を変えて送り直すと、応答だけ届かなかった場合に同じ指示が2件できるため。
    """
    url = f"{API_BASE}/repos/{cfg.repo}/contents/{path}"
    payload = {
        "message": message,
        "content": base64.b64encode(
            json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        ).decode("ascii"),
        "branch": cfg.branch,
    }
    if sha:
        payload["sha"] = sha
    for attempt in range(PUT_ATTEMPTS):
        last = attempt == PUT_ATTEMPTS - 1
        try:
            resp = requests.put(url, headers=_headers(cfg), json=payload, timeout=(5, 15))
        except (requests.ConnectionError, requests.Timeout):
            if last:
                raise
        else:
            # 前の試行で書けていて応答だけ届かなかったときは、同名のファイルがあるので422(shaが必要)になる。
            if attempt and not sha and resp.status_code == 422 and "sha" in resp.text:
                return
            if last or resp.status_code not in (409, 500, 502, 503, 504):
                resp.raise_for_status()
                return
        time.sleep(attempt + 1)


def _headers(cfg: RepoConfig) -> dict:
    return {
        "Authorization": f"Bearer {cfg.token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
