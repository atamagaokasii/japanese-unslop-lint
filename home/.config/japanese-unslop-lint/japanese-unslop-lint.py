#!/usr/bin/env python3
"""japanese-unslop-lint: 日本語の文章を検査する軽量リンター（Python 3.8 以上、標準ライブラリのみ）

使い方:
  japanese-unslop-lint.py FILE...                     ファイルを検査する
  japanese-unslop-lint.py --stdin [--name NAME]       標準入力の Markdown を検査する（PR 本文など）
  japanese-unslop-lint.py --reply --stdin             返答として検査する（言語と error だけを見る）
  japanese-unslop-lint.py --hook claude-post          Claude Code の PostToolUse フック（Write|Edit|MultiEdit）
  japanese-unslop-lint.py --hook claude-stop          Claude Code の Stop フック
  japanese-unslop-lint.py --hook codex-post           Codex の PostToolUse フック（apply_patch）
  japanese-unslop-lint.py --hook codex-stop [--changed]
                                                      Codex の Stop フック（--changed で変更ファイルも検査）

終了コード: 0 = 指摘なし、1 = 指摘あり。フックのときは各ツールの仕様に従う。

環境変数:
  UNSLOP_LINT_MAX_SENTENCE  長い文とみなす文字数（既定 100）
  UNSLOP_LINT_MAX_REPORT    1 回に表示する指摘の上限（既定 12）
  UNSLOP_LINT_MAX_BLOCKS    Stop フックで連続してブロックする上限（既定 2）
  UNSLOP_LINT_DISABLE=1     すべてのフックを止める
"""
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter, namedtuple
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAX_SENTENCE = int(os.environ.get("UNSLOP_LINT_MAX_SENTENCE", "100"))
MAX_REPORT = int(os.environ.get("UNSLOP_LINT_MAX_REPORT", "12"))
MAX_BLOCKS = int(os.environ.get("UNSLOP_LINT_MAX_BLOCKS", "2"))
STATE_DIR = Path(os.environ.get("UNSLOP_LINT_STATE_DIR", str(Path.home() / ".cache" / "japanese-unslop-lint")))

TEXT_EXTS = {".md", ".mdx", ".markdown", ".txt", ".html", ".htm"}
# 悪い例を意図して載せているファイルや、生成物は検査しない
SKIP_NAMES = {"CLAUDE.md", "AGENTS.md", "SKILL.md", "CHANGELOG.md"}
SKIP_DIRS = {"references", "node_modules", ".git", "vendor", "dist", "build"}

JA = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
LATIN = re.compile(r"[A-Za-z]")
NOUN_END = re.compile(r"[\u3400-\u9fff\u30a0-\u30ffー]")

Finding = namedtuple("Finding", "line level text key")
Line = namedtuple("Line", "no text kind")


# ---------------------------------------------------------------- 辞書の読み込み

def _unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return v[1:-1].replace('\\"', '"')
    return v


def _mini_yaml_rules(text):
    """prh 形式の YAML のうち、このキットで使う書き方だけを読む。

    rules:
      - key: value          （インデント 2）
        key: value          （インデント 4）
        key:                （値なし → 次の行からリスト）
          - value           （インデント 6）
    """
    rules, cur, listkey = [], None, None
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        s = raw.strip()
        if indent == 2 and s.startswith("- "):
            cur, listkey = {}, None
            rules.append(cur)
            s = s[2:]
            indent = 4
        if cur is None:
            continue
        if indent >= 6 and s.startswith("- ") and listkey:
            cur[listkey].append(_unquote(s[2:]))
            continue
        if ":" in s:
            k, v = s.split(":", 1)
            k = k.strip()
            if v.strip():
                cur[k], listkey = _unquote(v), None
            else:
                cur[k], listkey = [], k
    return rules


def load_yaml_rules(path):
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # PyYAML があれば使う

        data = yaml.safe_load(text) or {}
        return list(data.get("rules") or [])
    except ImportError:
        return _mini_yaml_rules(text)


def to_regex(p):
    p = str(p)
    if len(p) >= 2 and p.startswith("/") and p.rfind("/") > 0:
        end = p.rfind("/")
        flags = re.I if "i" in p[end + 1:] else 0
        return re.compile(p[1:end], flags)
    return re.compile(re.escape(p))


def load_rules():
    rules = []
    for item in load_yaml_rules(HERE / "prh.yml"):
        pats = item.get("patterns") or [item.get("pattern")]
        exp = str(item.get("expected", ""))
        for p in pats:
            if p:
                rules.append(dict(rx=to_regex(p), expected=re.sub(r"\$(\d)", r"\\\1", exp),
                                  level="prh", msg=str(item.get("prh", ""))))
    for item in load_yaml_rules(HERE / "patterns.yml"):
        pats = item.get("patterns") or [item.get("pattern")]
        for p in pats:
            if p:
                rules.append(dict(rx=to_regex(p), expected=None,
                                  level=str(item.get("level", "warn")), msg=str(item.get("message", ""))))
    return rules


# ---------------------------------------------------------------- 前処理

def _keep_newlines(m):
    return " " + "\n" * m.group(0).count("\n")


def html_to_text(text):
    text = re.sub(r"(?is)<(script|style|pre|code)\b.*?</\1>", _keep_newlines, text)
    text = re.sub(r"(?s)<!--.*?-->", lambda m: m.group(0) if "unslop-lint" in m.group(0) else _keep_newlines(m), text)
    text = re.sub(r"(?s)<[^>]+>", _keep_newlines, text)
    return html.unescape(text)


def clean_inline(s):
    s = re.sub(r"<!--.*?-->", " ", s)
    s = re.sub(r"`[^`]*`", " ", s)
    s = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"https?://\S+", " ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"(?<![A-Za-z0-9])[~.]?/?[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.*-]+)+", " ", s)
    return s


LIST_RX = re.compile(r"^(?:[-*+]|\d+[.)])\s+")


def extract(text, is_html=False):
    """検査対象の行を (行番号, 本文, 種類) で返す。コードブロック、引用、無効化範囲は除く。"""
    if is_html:
        text = html_to_text(text)
    lines = text.split("\n")
    out, fence, disabled, in_comment = [], None, False, False
    start = 0
    if lines and lines[0].strip() == "---":
        for j in range(1, len(lines)):
            if lines[j].strip() in ("---", "..."):
                start = j + 1
                break
    for n in range(start, len(lines)):
        s = lines[n].strip()
        if fence:
            if s.startswith(fence):
                fence = None
            continue
        m = re.match(r"(`{3,}|~{3,})", s)
        if m:
            fence = m.group(1)[:3]
            continue
        if "unslop-lint-disable" in s:
            disabled = True
            continue
        if "unslop-lint-enable" in s:
            disabled = False
            continue
        if disabled or "unslop-lint-ignore" in s:
            continue
        if in_comment:
            if "-->" in s:
                in_comment = False
                s = s.split("-->", 1)[1].strip()
            else:
                continue
        if "<!--" in s and "-->" not in s.split("<!--", 1)[1]:
            in_comment = True
            s = s.split("<!--", 1)[0].strip()
        if not s or s.startswith(">"):
            continue  # 引用は原文のまま残すので検査しない
        if s.startswith("#"):
            kind, body = "heading", s.lstrip("#").strip()
        elif s.startswith("|"):
            if re.fullmatch(r"[|:\-\s]+", s):
                continue
            kind, body = "table", s
        elif LIST_RX.match(s) or is_html:
            kind, body = "list", LIST_RX.sub("", s)
        else:
            kind, body = "prose", s
        body = clean_inline(body)
        if body.strip():
            out.append(Line(n + 1, body, kind))
    return out


# ---------------------------------------------------------------- 検査

def ja_ratio(text):
    ja, lat = len(JA.findall(text)), len(LATIN.findall(text))
    return ja, lat, (ja / (ja + lat) if ja + lat else 1.0)


def paragraphs(lines):
    paras, cur, prev = [], [], None
    for ln in lines:
        if ln.kind in ("heading", "table") or (prev is not None and ln.no != prev + 1):
            if cur:
                paras.append(cur)
            cur = []
        if ln.kind not in ("heading", "table"):
            cur.append(ln)
        prev = ln.no
    if cur:
        paras.append(cur)
    return paras


def check_language(lines, mode):
    finds = []
    whole = " ".join(ln.text for ln in lines)
    ja, lat, r = ja_ratio(whole)
    if mode == "reply" and ja + lat >= 40 and r < 0.3:
        return [Finding(lines[0].no if lines else 1, "error",
                        "返答が英語で書かれています。ユーザー向けの文章は日本語で書く", "lang")]
    if mode == "file" and r < 0.3:
        return []  # 全体が英語のファイルは、英語で書く前提のものとみなす
    for para in paragraphs(lines):
        ja, lat, r = ja_ratio(" ".join(ln.text for ln in para))
        if lat >= 60 and r < 0.15:
            finds.append(Finding(para[0].no, "error", "英語の段落です。日本語で書く", "lang"))
    return finds


def split_sentences(s):
    return [x for x in re.split(r"(?<=[。！？])", s) if x.strip()]


def check_structure(lines):
    finds = []
    for ln in lines:
        if ln.kind not in ("prose", "list"):
            continue
        for sent in split_sentences(ln.text):
            n = len(re.sub(r"\s", "", sent))
            if n > MAX_SENTENCE:
                finds.append(Finding(ln.no, "warn", f"長い文（{n}字）: 短い文に分ける", "long"))
            if ln.kind == "prose" and sent.rstrip().endswith("。"):
                core = re.sub(r"[）」』】)\]*\s]+$", "", sent.rstrip()[:-1])
                if core and NOUN_END.match(core[-1]):
                    finds.append(Finding(ln.no, "warn",
                                         f"体言止め「…{core[-8:]}。」: 箇条書き以外では述語で終える", "taigen"))
    return finds


def check_rules(lines, rules, mode):
    finds = []
    for ln in lines:
        for r in rules:
            if mode == "reply" and r["level"] != "error":
                continue
            for m in r["rx"].finditer(ln.text):
                hit = m.group(0)
                if r["level"] == "prh":
                    exp = m.expand(r["expected"])
                    if exp == hit:
                        continue
                    msg = f"「{hit}」→「{exp}」" + (f"（{r['msg']}）" if r["msg"] else "")
                    finds.append(Finding(ln.no, "prh", msg, hit))
                else:
                    finds.append(Finding(ln.no, r["level"], f"「{hit}」: {r['msg']}", hit))
    return finds


def lint_text(text, mode="file", is_html=False, rules=None):
    rules = load_rules() if rules is None else rules
    lines = extract(text, is_html)
    finds = check_language(lines, mode) + check_rules(lines, rules, mode)
    if mode == "file":
        finds += check_structure(lines)
    order = {"error": 0, "prh": 1, "warn": 2, "info": 3}
    return sorted(finds, key=lambda f: (f.line, order.get(f.level, 9)))


def blocking(finds):
    return [f for f in finds if f.level != "info"]


def format_report(name, finds, cap=MAX_REPORT):
    main = blocking(finds)
    out = [f"unslop-lint {name}:"]
    for f in main[:cap]:
        out.append(f"L{f.line} [{f.level}] {f.text}")
    if len(main) > cap:
        out.append(f"…ほか {len(main) - cap} 件")
    info = Counter(f.key for f in finds if f.level == "info")
    if info:
        out.append("参考: " + "、".join(f"「{k}」×{v}" for k, v in info.most_common(6))
                   + "（具体的に書けるなら書き直す）")
    return "\n".join(out)


# ---------------------------------------------------------------- ファイル

def lintable(path):
    if not path:
        return False
    p = Path(path)
    if p.suffix.lower() not in TEXT_EXTS or p.name in SKIP_NAMES:
        return False
    if any(part in SKIP_DIRS for part in p.parts):
        return False
    return p.is_file()


def lint_file(path, rules=None):
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="replace")
    return lint_text(text, "file", p.suffix.lower() in (".html", ".htm"), rules)


def lines_of(text, needle):
    """needle が text のどの行にあるかを返す（Edit で書き換えた範囲だけを検査するため）。"""
    if not needle:
        return set()
    i = text.find(needle)
    if i < 0:
        return set()
    first = text.count("\n", 0, i) + 1
    return set(range(first, first + needle.count("\n") + 1))


# ---------------------------------------------------------------- フック

HINT = "意図した表現なら、その行の末尾に <!-- unslop-lint-ignore --> を付ける。"


def read_stdin_json():
    try:
        return json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return {}


def hook_claude_post(data):
    ti = data.get("tool_input") or {}
    path = ti.get("file_path") or ti.get("path")
    if not lintable(path):
        return 0
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    finds = lint_text(text, "file", Path(path).suffix.lower() in (".html", ".htm"))
    tool = data.get("tool_name", "")
    if tool in ("Edit", "MultiEdit"):
        news = [ti.get("new_string")] if tool == "Edit" else [e.get("new_string") for e in ti.get("edits") or []]
        touched = set().union(*(lines_of(text, s) for s in news)) if news else set()
        finds = [f for f in finds if f.line in touched]
    if not blocking(finds):
        return 0
    sys.stderr.write(format_report(path, finds) + "\n" + HINT + "\n")
    return 2  # PostToolUse: stderr が Claude に渡る


def hook_codex_post(data):
    """apply_patch の後に、追加・変更された行だけを検査する。"""
    patch = (data.get("tool_input") or {}).get("command") or ""
    if isinstance(patch, list):
        patch = "\n".join(map(str, patch))
    cwd = Path(data.get("cwd") or os.getcwd())
    files, cur = {}, None
    for ln in patch.splitlines():
        m = re.match(r"\*\*\* (?:Add|Update) File: (.+)", ln)
        if m:
            cur = files.setdefault(m.group(1).strip(), set())
            continue
        if ln.startswith("*** "):
            cur = None
        elif cur is not None and ln.startswith("+"):
            cur.add(ln[1:].strip())
    parts = []
    for rel, added in files.items():
        p = Path(rel) if Path(rel).is_absolute() else cwd / rel
        if not lintable(p):
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        touched = {i + 1 for i, s in enumerate(text.split("\n")) if s.strip() and s.strip() in added}
        finds = [f for f in lint_file(p) if f.line in touched]
        if blocking(finds):
            parts.append(format_report(rel, finds))
    if parts:
        print(json.dumps({"decision": "block", "reason": "\n".join(parts) + "\n" + HINT}, ensure_ascii=False))
    return 0


def last_text_from_transcript(path):
    """最後のツール呼び出しより後に書かれた assistant の本文を集める。"""
    segs = []
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as fh:
            for raw in fh:
                try:
                    e = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                msg = e.get("message") or {}
                content = msg.get("content")
                if e.get("type") == "user":
                    if isinstance(content, str) or any(
                            isinstance(c, dict) and c.get("type") == "text" for c in content or []):
                        segs = []
                elif e.get("type") == "assistant" and isinstance(content, list):
                    for c in content:
                        if c.get("type") == "tool_use":
                            segs = []
                        elif c.get("type") == "text":
                            segs.append(c.get("text", ""))
    except OSError:
        return ""
    return "\n\n".join(segs)


def _state_path(data):
    key = data.get("session_id") or os.getcwd()
    return STATE_DIR / (hashlib.sha1(str(key).encode()).hexdigest()[:16] + ".json")


def load_state(data):
    try:
        return json.loads(_state_path(data).read_text())
    except (OSError, json.JSONDecodeError):
        return {"blocks": 0}


def save_state(data, st):
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        _state_path(data).write_text(json.dumps(st))
    except OSError:
        pass


def changed_files(cwd, since):
    try:
        out = subprocess.run(["git", "-C", cwd, "status", "--porcelain", "-uall"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    files = []
    for ln in out.splitlines():
        p = Path(cwd) / ln[3:].split(" -> ")[-1].strip('"')
        if lintable(p) and p.stat().st_mtime > since:
            files.append(p)
    return files


def hook_stop(data, tool, with_files):
    st = load_state(data)
    msg = data.get("last_assistant_message")
    if msg is not None and not isinstance(msg, str):
        msg = json.dumps(msg, ensure_ascii=False)
    if not msg and data.get("transcript_path"):
        msg = last_text_from_transcript(data["transcript_path"])
    rules = load_rules()
    parts = []
    finds = lint_text(msg or "", "reply", rules=rules)
    if blocking(finds):
        parts.append(format_report("返答", finds))
    if with_files:
        since = st.get("last", time.time() - 600)
        for p in changed_files(data.get("cwd") or os.getcwd(), since):
            ff = lint_file(p, rules)
            if blocking(ff):
                parts.append(format_report(str(p), ff))
    st["last"] = time.time()
    if parts and st.get("blocks", 0) < MAX_BLOCKS:
        st["blocks"] = st.get("blocks", 0) + 1
        save_state(data, st)
        reason = "\n".join(parts) + "\n指摘された箇所だけを直してください。返答の指摘なら、返答を日本語で書き直してください。" + (
            "\n" + HINT if with_files else "")
        print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
        return 0
    st["blocks"] = 0
    save_state(data, st)
    return 0


# ---------------------------------------------------------------- CLI

def main(argv):
    if "--hook" in argv:
        if os.environ.get("UNSLOP_LINT_DISABLE") == "1":
            return 0
        kind = argv[argv.index("--hook") + 1]
        data = read_stdin_json()
        try:
            if kind == "claude-post":
                return hook_claude_post(data)
            if kind == "codex-post":
                return hook_codex_post(data)
            if kind in ("claude-stop", "codex-stop"):
                return hook_stop(data, kind, "--changed" in argv)
        except Exception as e:  # フックの不具合で作業を止めない
            sys.stderr.write(f"unslop-lint: 内部エラー {e!r}\n")
            return 0
        return 0
    mode = "reply" if "--reply" in argv else "file"
    if "--stdin" in argv:
        name = argv[argv.index("--name") + 1] if "--name" in argv else "stdin"
        finds = lint_text(sys.stdin.read(), mode)
        if blocking(finds) or finds:
            print(format_report(name, finds))
        return 1 if blocking(finds) else 0
    paths = [a for a in argv if not a.startswith("--")]
    if not paths:
        print(__doc__)
        return 0
    rules, bad = load_rules(), False
    for p in paths:
        finds = lint_file(p, rules)
        if finds:
            print(format_report(p, finds))
        bad = bad or bool(blocking(finds))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
