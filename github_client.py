"""GitHub Contents API の薄いラッパー(Python版)。

Android側の`GitHubContentsClient.kt`(ABScrapbookリポジトリ)と同じ考え方で、
このダッシュボードが使う分だけを実装する。
未処理の指示の一覧(`list_json`)と、まとめ送り・取り消し(`commit_files`)も持つ。
"""
from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import dataclass, field

import requests

# 読み込んだときのファイルの更新時刻。app.pyが、古い版を使い続けていないかを確かめる。
LOADED_MTIME = os.path.getmtime(__file__)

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


def list_json(cfg: RepoConfig, directory: str) -> dict[str, dict]:
    """フォルダの中のJSONをまとめて読む。{ファイル名: 中身}。1件ずつ取ると遅いのでGraphQLで1回にする。"""
    owner, name = cfg.repo.split("/", 1)
    query = (
        "query($owner:String!,$name:String!,$expr:String!){repository(owner:$owner,name:$name){object(expression:$expr)"
        "{... on Tree{entries{name object{... on Blob{text}}}}}}}"
    )
    variables = {"owner": owner, "name": name, "expr": f"{cfg.branch}:{directory}"}
    resp = requests.post(
        f"{API_BASE}/graphql", headers=_headers(cfg), json={"query": query, "variables": variables}, timeout=(5, 15)
    )
    resp.raise_for_status()
    body = resp.json()
    if body.get("errors") or not (body.get("data") or {}).get("repository"):
        raise RuntimeError(f"{directory} の一覧を読めません")
    tree = body["data"]["repository"]["object"] or {}  # フォルダが空だとフォルダごと無くなる
    result = {}
    for entry in tree.get("entries", []):
        try:
            data = json.loads(entry["object"]["text"])
        except (KeyError, TypeError, ValueError):
            continue
        if isinstance(data, dict):
            result[entry["name"]] = data
    return result


def commit_files(cfg: RepoConfig, changes: dict[str, dict | None], message: str) -> set[str]:
    """複数のファイルの作成・削除を1つのコミットで行う(途中までで止まることが無い)。

    changesは{パス: 中身}。中身がNoneなら削除する。削除しようとして既に無かったパスを返す。
    ほかの端末の書き込みと重なったら、先頭を取り直してやり直す(早送りできるときだけ反映するので、上書きはしない)。
    """
    base = f"{API_BASE}/repos/{cfg.repo}/git"

    def call(method: str, path: str, **kwargs) -> dict:
        resp = requests.request(method, f"{base}/{path}", headers=_headers(cfg), timeout=(5, 20), **kwargs)
        resp.raise_for_status()
        return resp.json()

    for attempt in range(PUT_ATTEMPTS):
        try:
            head = call("GET", f"ref/heads/{cfg.branch}")["object"]["sha"]
            tree = call("GET", f"commits/{head}")["tree"]["sha"]
            missing: set[str] = set()
            if None in changes.values():
                existing = {e["path"] for e in call("GET", f"trees/{tree}", params={"recursive": "1"})["tree"]}
                missing = {p for p, data in changes.items() if data is None and p not in existing}
            entries = []
            for path, data in changes.items():
                if path in missing:
                    continue
                entry = {"path": path, "mode": "100644", "type": "blob"}
                if data is None:
                    entry["sha"] = None
                else:
                    entry["content"] = json.dumps(data, ensure_ascii=False, indent=2)
                entries.append(entry)
            if entries:
                new_tree = call("POST", "trees", json={"base_tree": tree, "tree": entries})["sha"]
                commit = call("POST", "commits", json={"message": message, "tree": new_tree, "parents": [head]})["sha"]
                call("PATCH", f"refs/heads/{cfg.branch}", json={"sha": commit, "force": False})
            return missing
        except (requests.ConnectionError, requests.Timeout):
            if attempt == PUT_ATTEMPTS - 1:
                raise
        except requests.HTTPError as e:
            # 422は、読んでから書くまでの間に別のコミットが入って早送りできないとき。
            if attempt == PUT_ATTEMPTS - 1 or e.response.status_code not in (409, 422, 500, 502, 503, 504):
                raise
        time.sleep(attempt + 1)
    raise RuntimeError("送信できませんでした")
