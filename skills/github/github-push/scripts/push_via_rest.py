# -*- coding: utf-8 -*-
"""REST 兜底推送：git 协议（github.com）全断、仅 api.github.com 可达时的最后通路。

用法:
    python push_via_rest.py <repo本地目录> [分支] [--message MSG] [--dry-run]
        <repo本地目录>  Git 仓库根目录（绝对路径）
        [分支]          默认 main
        --message       同步 commit 的说明（默认自动生成）
        --dry-run       只打印计划（远端基点/变更文件/需重建目录），不写任何东西

定位（github-push SKILL 第 4.5 步）:
    push_with_probe.py 的三条通路（直连/代理/顶 IP）都走 git 智能协议（github.com）。
    本脚本走 REST Git Data API（api.github.com），流程:
        逐文件 POST /git/blobs → 自底向上 POST /git/trees → POST /git/commits
        → PATCH /git/refs/heads/<分支>（force=false 快进）→ GET 复核。
    与真 git push 的差异（用前必读）:
        1. 产出的是**单个同步 commit**（父 = 远端分支当前 HEAD，树 = 本地分支整棵树），
           不保留本地逐条 commit 历史——这是「git 协议全断」这一极端场景下的取舍，
           任何 git 通路可用时优先 push_with_probe.py；
        2. 非快进保护：远端 HEAD 不是本地分支祖先时拒绝执行（远端有本地没有的提交），
           先 fetch/merge 再来，绝不制造覆盖。

【实测硬坑：blob 必须取 git 对象字节，不能读工作区文件】
    Windows 工作区文件是 CRLF、git 对象（受 .gitattributes/autocrlf 规范化）常为 LF，
    直接把工作区字节 base64 上传得到的 blob SHA 与本地 git blob SHA 不一致，
    随后 POST /git/trees 会 422: "tree.sha <工作区算出的sha> is not a valid blob"。
    因此本脚本一律 `git cat-file blob <sha>` 取对象字节，并在每次上传后断言
    服务端返回的 SHA 等于本地 blob SHA，不一致立即中止（宁可失败也不推错树）。

凭证：只读环境变量 GITHUB_TOKEN / 注册表 HKCU\\Environment（与 push_with_probe.py 同源），
不打印、不写文件。api.github.com 连不上时按 probe_github_oneclick 探测结果挂代理（环境变量自动生效）。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com"


def _git(repo: Path, *args: str, binary: bool = False):
    r = subprocess.run(["git", *args], cwd=str(repo), capture_output=True,
                        creationflags=0x08000000 if sys.platform == "win32" else 0)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败: {(r.stderr or b'').decode('utf-8', 'replace')[:300]}")
    return r.stdout if binary else r.stdout.decode("utf-8", "replace").strip()


def _token() -> str:
    """凭证来源：环境变量 GITHUB_TOKEN → 注册表 HKCU\\Environment → gh 自身凭证（`gh auth token` 子进程）。
    全程只在内存中持有，绝不打印、不写文件。"""
    tok = os.environ.get("GITHUB_TOKEN", "")
    if tok and tok not in ("None", "null"):
        return tok
    if sys.platform == "win32":
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment")
            v, _ = winreg.QueryValueEx(k, "GITHUB_TOKEN")
            if v and v not in ("None", "null"):
                return str(v)
        except Exception:
            pass
    # 兜底：gh 已登录时用其凭证（gh 解析自身安装位置，不写死路径）
    try:
        r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=15)
        v = (r.stdout or "").strip()
        if r.returncode == 0 and v and v not in ("None", "null"):
            return v
    except Exception:
        pass
    return ""


class Api:
    def __init__(self, token: str):
        self.h = {
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "github-skill-push-via-rest",
        }

    def call(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(API + path, data=data, method=method,
                                     headers={**self.h, **({"Content-Type": "application/json"} if data else {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read().decode("utf-8", "replace") or "null")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode("utf-8", "replace") or "null")
            except Exception:
                return e.code, None
        # 网络层异常（URLError/timeout）向上抛，由 main 统一提示挂代理


def _remote_slug(repo: Path) -> tuple[str, str]:
    url = _git(repo, "remote", "get-url", "origin")
    # https://github.com/<owner>/<repo>.git 或 git@github.com:<owner>/<repo>.git
    s = url.strip()
    if s.startswith("git@github.com:"):
        s = s[len("git@github.com:"):]
    elif "github.com/" in s:
        s = s.split("github.com/", 1)[1]
    s = s.removesuffix(".git").strip("/")
    parts = s.split("/")
    if len(parts) < 2:
        raise RuntimeError(f"无法从 remote 解析 owner/repo: {url}")
    return parts[-2], parts[-1]


def main() -> int:
    ap = argparse.ArgumentParser(description="REST Git Data API 兜底推送（仅 api.github.com 可达时的最后通路）")
    ap.add_argument("repo_dir", help="Git 仓库根目录（绝对路径）")
    ap.add_argument("branch", nargs="?", default="main", help="分支，默认 main")
    ap.add_argument("--message", default="", help="同步 commit 说明")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不写任何东西")
    args = ap.parse_args()

    repo = Path(args.repo_dir).resolve()
    if not (repo / ".git").exists():
        print(f"[FAIL] 不是 Git 仓库: {repo}")
        return 2
    tok = _token()
    if not tok:
        print("[FAIL] NO_TOKEN：需要环境变量或注册表 HKCU\\Environment 里的 GITHUB_TOKEN（不读文件、不打印）")
        return 4
    api = Api(tok)

    owner, name = _remote_slug(repo)
    slug = f"{owner}/{name}"
    branch = args.branch

    # 0) 连通性 + 权限预检（也顺带验证 token 对该仓库可见）
    try:
        st, info = api.call("GET", f"/repos/{slug}")
    except Exception as exc:
        print(f"[FAIL] api.github.com 不可达（{exc}）：挂 HTTPS_PROXY 后重试；本脚本只兜 git 协议全断的场景")
        return 3
    if st == 404:
        print(f"[FAIL] 仓库不可见或不存在: {slug}（token 无权限？）")
        return 4
    if st != 200:
        print(f"[FAIL] GET /repos/{slug} -> {st}: {str(info)[:200]}")
        return 3
    default_branch = (info or {}).get("default_branch") or "main"
    if branch == "main" and default_branch != "main":
        print(f"[warn] 远端默认分支是 {default_branch}，不是 main；未显式指定时按默认分支推")
        branch = default_branch

    # 1) 远端分支当前 HEAD（同步的父提交）
    st, ref = api.call("GET", f"/repos/{slug}/git/ref/heads/{branch}")
    if st == 404:
        print(f"[FAIL] 远端分支 {branch} 不存在（本兜底只同步已有分支，不建新分支）")
        return 4
    if st != 200:
        print(f"[FAIL] GET ref -> {st}: {str(ref)[:200]}")
        return 3
    remote_head = ref["object"]["sha"]
    local_head = _git(repo, "rev-parse", branch)
    print(f"[base] 远端 {branch}={remote_head[:12]}  本地 {branch}={local_head[:12]}")

    # 2) 非快进保护：远端 HEAD 必须是本地分支的祖先（远端不能有本地缺的提交）
    anc = subprocess.run(["git", "merge-base", "--is-ancestor", remote_head, local_head],
                         cwd=str(repo), capture_output=True)
    if anc.returncode != 0:
        print(f"[FAIL] 远端 {remote_head[:12]} 不是本地 {branch} 的祖先——远端有本地缺的提交。")
        print("       先 fetch/merge 对齐再同步；本脚本不做任何覆盖（不 force）。")
        return 5

    # 3) 变更文件（远端 HEAD..本地分支）
    changed_raw = _git(repo, "diff", "--name-only", remote_head, local_head)
    changed = [p for p in changed_raw.splitlines() if p.strip()]
    if not changed:
        print(f"[OK] 远端与本地 {branch} 内容一致，无需同步（{local_head[:12]}）")
        return 0

    # 需上传的 blob：仅「存在于本地分支」的变更文件（删除的文件随树重建自然消失）
    uploads = []
    for p in changed:
        try:
            sha = _git(repo, "rev-parse", f"{branch}:{p}")
        except RuntimeError:
            continue  # 本地分支里没有（删除）
        uploads.append((p, sha))
    # 变更文件涉及的目录（含根）——这些子树需要重建
    dirs = set()
    for p in changed:
        d = p.rsplit("/", 1)[0] if "/" in p else ""
        while d:
            dirs.add(d)
            d = d.rsplit("/", 1)[0] if "/" in d else ""
    print(f"[plan] 变更 {len(changed)} 个文件，需重建目录 {sorted(dirs) if dirs else '(仅根)'}")

    if args.dry_run:
        print("[dry-run] 未上传任何内容。实际执行将：逐 blob 上传 → 自底向上建树 → 建单条同步 commit → PATCH 引用")
        for p, sha in uploads[:10]:
            print(f"        {p}  ({sha[:12]})")
        if len(uploads) > 10:
            print(f"        ... 共 {len(uploads)} 个 blob")
        return 0

    # 4) 上传 blob：git cat-file blob 取对象字节（硬坑：不能读工作区文件，CRLF≠LF）
    for p, sha in uploads:
        raw = _git(repo, "cat-file", "blob", sha, binary=True)
        st, resp = api.call("POST", f"/repos/{slug}/git/blobs",
                             {"content": base64.b64encode(raw).decode(), "encoding": "base64"})
        if st != 201:
            print(f"[FAIL] blob 上传失败 {p}: {st} {str(resp)[:200]}")
            return 1
        got = (resp or {}).get("sha", "")
        if got != sha:
            # git blob SHA 是内容哈希，服务端返回不一致说明我们送错了字节（绝不能继续推树）
            print(f"[FAIL] blob SHA 不一致 {p}: 本地 {sha[:12]} / 服务端 {got[:12]}——"
                  f"疑似读到了工作区字节而非 git 对象字节，中止（宁失败不推错树）")
            return 6
    print(f"[blobs] 已上传并校验 {len(uploads)} 个 blob（SHA 与本地一致）")

    # 5) 自底向上重建受影响的子树（用本地 ls-tree 的权威条目；变更子树用新 SHA）
    def ls(dirpath: str):
        ref = f"{branch}:{dirpath}" if dirpath else branch
        out = _git(repo, "-c", "core.quotepath=false", "ls-tree", ref)
        ents = []
        for line in out.splitlines():
            if not line.strip():
                continue
            meta, _, nm = line.partition("\t")
            mode, typ, sha = meta.split()
            ents.append({"mode": mode, "type": typ, "sha": sha, "path": nm})
        return ents

    new_tree: dict[str, str] = {}   # 目录路径 -> 新 tree sha（'' 为根）
    for d in sorted(dirs, key=lambda x: -x.count("/")):  # 深的先建
        ents = []
        for e in ls(d):
            child = f"{d}/{e['path']}" if d else e["path"]
            sha = new_tree.get(child, e["sha"]) if e["type"] == "tree" else e["sha"]
            ents.append({"path": e["path"], "mode": e["mode"], "type": e["type"], "sha": sha})
        st, resp = api.call("POST", f"/repos/{slug}/git/trees", {"tree": ents})
        if st != 201:
            print(f"[FAIL] 建树失败 {d or '(root)'}: {st} {str(resp)[:300]}")
            return 1
        new_tree[d] = resp["sha"]

    # 6) 根树（若根本身未在 dirs 里被建——根目录有文件变更时 dirs 含 ''，此处兜底）
    if "" not in new_tree:
        ents = []
        for e in ls(""):
            child = e["path"]
            sha = new_tree.get(child, e["sha"]) if e["type"] == "tree" else e["sha"]
            ents.append({"path": e["path"], "mode": e["mode"], "type": e["type"], "sha": sha})
        st, resp = api.call("POST", f"/repos/{slug}/git/trees", {"tree": ents})
        if st != 201:
            print(f"[FAIL] 建根树失败: {st} {str(resp)[:300]}")
            return 1
        new_tree[""] = resp["sha"]
    root_sha = new_tree[""]
    # 与本地整树核对（内容一致性硬判据）
    local_root = _git(repo, "rev-parse", f"{branch}^{{tree}}")
    if root_sha != local_root:
        print(f"[FAIL] 远端根树 {root_sha[:12]} ≠ 本地根树 {local_root[:12]}——重建有误，中止（不 PATCH 引用）")
        return 6

    # 7) 单条同步 commit（父 = 远端 HEAD；树 = 本地分支整棵树）
    msg = args.message or (f"sync: REST 兜底同步 {len(changed)} 个文件（git 协议不可达，经 api.github.com 提交）")
    st, resp = api.call("POST", f"/repos/{slug}/git/commits",
                        {"message": msg, "tree": root_sha, "parents": [remote_head]})
    if st != 201:
        print(f"[FAIL] 建 commit 失败: {st} {str(resp)[:300]}")
        return 1
    commit_sha = resp["sha"]
    print(f"[commit] {commit_sha[:12]}  {msg[:60]}")

    # 8) 快进更新引用（force=false；远端已动会 422，宁失败不覆盖）
    st, resp = api.call("PATCH", f"/repos/{slug}/git/refs/heads/{branch}",
                        {"sha": commit_sha, "force": False})
    if st != 200:
        print(f"[FAIL] 更新引用失败: {st} {str(resp)[:300]}（远端可能已前进，重跑本脚本会重新对基）")
        return 1

    # 9) 复核（防假绿）
    st, ref = api.call("GET", f"/repos/{slug}/git/ref/heads/{branch}")
    if st == 200 and ref["object"]["sha"] == commit_sha:
        print(f"[OK] 远端 {branch} = {commit_sha[:12]}（REST 通路，防假绿通过）")
        return 0
    print(f"[FAIL] 复核不一致: 远端 {str(ref)[:120]}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
