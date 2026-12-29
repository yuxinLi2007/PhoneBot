"""PhoneBot 阶段报告的离线合规检查器（REPO-01 起不再直接向 main 上传单文件）。

用法（在仓库根目录）：
    python tools/phonebot_report.py REPO01-migration-v1.md

只做本地检查：文件名、阶段标题、唯一的状态行、大小上限、明显的敏感信息。
打印 "LOCAL OK" 才表示这份报告可以随 Git 分支提交。

自 REPO-01 起，源码、文档和阶段报告统一通过 Git 分支与 PR 同步；旧版通过
GitHub API 往 main 单独上传单个文件的 --send 入口已停用（调用会直接报错），
避免 main 上的历史与分支内容分裂。当前工具仍保留 --send 参数只为给出明确提示。
Python 3.8+。
"""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys

OWNER = "yuxinLi2007"
REPO = OWNER + "/PhoneBot"
ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
API = "repos/" + REPO
DRAFT = "S01-camera-draft.md"
NAMES = r"(?:S0[1-5]|NET(?:0[1-9]|[1-9][0-9])|REPO(?:0[1-9]|[1-9][0-9]))-[a-z0-9-]+-v[1-9][0-9]*\.md"
SENSITIVE = re.compile(
    r"(?i)(?:github_pat_|gh[pousr]_|sk-[a-z0-9]{12}|-----BEGIN .*PRIVATE KEY"
    r"|(?:password|passwd|token|api[_-]?key|ssid|密码|口令|密钥|令牌|wifi|wi-fi)"
    r"\s*[\"']?\s*[=:：]\s*\S|PhoneBot-[a-f0-9]{4}\b|[a-z]:[\\/]Users[\\/]"
    r"|data:image/|!\[|<img\b|https?://[^\s/]+@)"
)


def checked(name):
    if name != DRAFT and not re.fullmatch(NAMES, name):
        raise ValueError("Use an S01..S05, NET01..NET99 or REPO01..REPO99 report filename only, "
                         "e.g. S01-camera-v1.md, NET01-network-v1.md or REPO01-migration-v1.md")
    path = REPORTS / name
    if REPORTS.resolve() != REPORTS or path.is_symlink() or path.resolve().parent != REPORTS:
        raise ValueError("Refusing a redirected report path.")
    if not path.is_file() or not 0 < path.stat().st_size <= 65536:
        raise ValueError("Expected a Markdown report of 1..65536 bytes.")
    data = path.read_bytes()
    text = data.decode("utf-8-sig")
    states = re.findall(r"(?m)^\*\*状态：(待验收|未通过|通过)\*\*[ \t\r]*$", text)
    stage = name.split("-", 1)[0]
    if not text.startswith("# " + stage + " ") or len(states) != 1:
        raise ValueError("Check the stage heading and the single status line.")
    if SENSITIVE.search(text) or "\x00" in text:
        raise ValueError("Possible sensitive text or attachment. Redact before publishing.")
    return data, states[0]


def gh(args, payload=None, missing_ok=False):
    env = dict(os.environ, GH_HOST="github.com", GH_PROMPT_DISABLED="1", GH_PAGER="cat",
               GH_NO_UPDATE_NOTIFIER="1")
    result = subprocess.run(["gh", *args], env=env, capture_output=True, timeout=60,
                            input=None if payload is None else json.dumps(payload).encode("utf-8"))
    if result.returncode:
        if missing_ok and (b"HTTP 404" in result.stderr or
                           re.search(rb'"status"\s*:\s*"404"', result.stdout)):
            return None
        raise RuntimeError("GitHub CLI failed. Check login, network, permissions and remote state.")
    if args[0] == "repo":
        return None
    return json.loads(result.stdout.decode("utf-8"))


def get(path, missing_ok=False):
    return gh(["api", "--hostname", "github.com", path], missing_ok=missing_ok)


def gate(ensure):
    if get("user").get("login", "").lower() != OWNER.lower():
        raise RuntimeError("Wrong GitHub account. No upload.")
    meta = get(API, missing_ok=True)
    if meta is None and ensure:
        gh(["repo", "create", REPO, "--private", "--add-readme"])
        meta = get(API)
    if (not meta or meta.get("full_name", "").lower() != REPO.lower()
            or meta.get("private") is not True or meta.get("visibility") != "private"
            or meta.get("archived") or not meta.get("permissions", {}).get("push")):
        raise RuntimeError("Expected the exact private, writable PhoneBot repository.")


def same(remote, data):
    if not remote or remote.get("type") != "file" or remote.get("encoding") != "base64":
        return False
    return base64.b64decode(remote["content"]) == data


def publish(name, data, ensure):
    gate(ensure)
    dest = API + "/contents/reports/" + name
    remote = get(dest, missing_ok=True)
    if remote is not None:
        if not same(remote, data):
            raise RuntimeError("Different remote content. Keep history and use a new version.")
        hist = get(API + "/commits?path=reports/" + name + "&per_page=1")
        sha = hist[0]["sha"] if hist else ""
    else:
        payload = {"message": "docs: record " + name, "content": base64.b64encode(data).decode("ascii")}
        result = gh(["api", "--hostname", "github.com", "--method", "PUT", dest, "--input", "-"], payload)
        sha = result["commit"]["sha"]
    if not re.fullmatch(r"[0-9a-f]{40,64}", sha) or not same(get(dest + "?ref=" + sha), data):
        raise RuntimeError("No verified receipt. Inspect GitHub before retrying.")
    print("VERIFIED https://github.com/" + REPO + "/blob/" + sha + "/reports/" + name)
    print("COMMIT " + sha)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("filename")
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--ensure-repo", action="store_true", help="Create the exact private repo if absent.")
    args = parser.parse_args()
    data, status = checked(args.filename)
    print("LOCAL OK:", args.filename, len(data), "bytes", "| status:", status)
    if not args.send:
        print("Offline check only. No changes on GitHub or in Git.")
        return
    raise RuntimeError(
        "Legacy single-file upload is retired since REPO-01. "
        "Commit the report on a Git branch and sync it through a pull request instead.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired, KeyError) as exc:
        print("NOT VERIFIED:", exc, file=sys.stderr)
        sys.exit(1)
