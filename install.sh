#!/usr/bin/env bash
# japanese-unslop-lint をホームディレクトリに入れる。
# clone したディレクトリの中で実行する。どこに clone していても動く。
# 既存のファイルは上書きせず、設定ファイルは .bak を残してから追記する。
set -euo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
CONF="$HOME/.config/japanese-unslop-lint"
stamp="$(date +%Y%m%d%H%M%S)"

say() { printf '  %s\n' "$*"; }
echo "japanese-unslop-lint を入れます"

# 1. リンター本体と辞書: リポジトリのディレクトリへのシンボリックリンクにする
#    リポジトリ側で辞書を直すと、そのまま反映される
SRC="$KIT/home/.config/japanese-unslop-lint"
mkdir -p "$HOME/.config"
if [ -L "$CONF" ]; then
  ln -sfn "$SRC" "$CONF"
elif [ -e "$CONF" ]; then
  mv "$CONF" "$CONF.bak.$stamp"
  ln -s "$SRC" "$CONF"
  say "既存の $CONF は $CONF.bak.$stamp に移しました"
else
  ln -s "$SRC" "$CONF"
fi
say "リンター: $CONF -> $SRC"

# 2. スキル（Claude Code と Codex）。スキルを直したら、このスクリプトを実行し直す
for d in "$HOME/.claude/skills" "$HOME/.agents/skills"; do
  mkdir -p "$d"
  rm -rf "$d/suikou"
  cp -R "$KIT/skills/suikou" "$d/suikou"
  say "スキル: $d/suikou"
done

# 3. AGENTS.md と CLAUDE.md
mkdir -p "$HOME/.codex" "$HOME/.claude"
if [ -e "$HOME/.codex/AGENTS.md" ]; then
  cp "$KIT/home/.codex/AGENTS.md" "$HOME/.codex/AGENTS.unslop-lint.md"
  say "~/.codex/AGENTS.md は既にあるため AGENTS.unslop-lint.md として置きました。内容を手で統合してください"
else
  cp "$KIT/home/.codex/AGENTS.md" "$HOME/.codex/AGENTS.md"; say "~/.codex/AGENTS.md を作りました"
fi
if ! grep -qs '^@~/.codex/AGENTS.md' "$HOME/.claude/CLAUDE.md"; then
  [ -e "$HOME/.claude/CLAUDE.md" ] && cp "$HOME/.claude/CLAUDE.md" "$HOME/.claude/CLAUDE.md.bak.$stamp"
  printf '\n@~/.codex/AGENTS.md\n' >> "$HOME/.claude/CLAUDE.md"
  say "~/.claude/CLAUDE.md に @~/.codex/AGENTS.md を追記しました"
fi

# 4. フック設定を JSON として追記する（同じコマンドが既にあれば足さない）
merge() {
  python3 - "$1" "$2" "$stamp" <<'PY'
import json, shutil, sys
from pathlib import Path
dst, src, stamp = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
add = json.loads(src.read_text())
cur = {}
if dst.exists():
    shutil.copy(dst, f"{dst}.bak.{stamp}")
    cur = json.loads(dst.read_text() or "{}")
for k, v in add.items():
    if k != "hooks":
        cur.setdefault(k, v)
hooks = cur.setdefault("hooks", {})
for event, groups in add.get("hooks", {}).items():
    have = {h.get("command") for grp in hooks.get(event, []) for h in grp.get("hooks", [])}
    for g in groups:
        if g["hooks"][0]["command"] not in have:
            hooks.setdefault(event, []).append(g)
dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text(json.dumps(cur, ensure_ascii=False, indent=2) + "\n")
PY
}
merge "$HOME/.claude/settings.json" "$KIT/home/.claude/settings.unslop-lint.json"; say "~/.claude/settings.json にフックと language を追記しました"
merge "$HOME/.codex/hooks.json" "$KIT/home/.codex/hooks.json"; say "~/.codex/hooks.json にフックを追記しました"

echo "完了しました。Claude Code は新しいセッションから、Codex は /hooks でフックを信頼すると有効になります。"
