#!/usr/bin/env bash
# japanese-unslop-lint をホームディレクトリに入れる。
# clone したディレクトリの中で実行する。どこに clone していても動く。
# 既存のファイルは上書きせず、設定ファイルは .bak を残してから追記する。
#
#   ./install.sh           Claude Code と Codex の両方に入れる
#   ./install.sh --claude  Claude Code だけに入れる
#   ./install.sh --codex   Codex だけに入れる
set -euo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
CONF="$HOME/.config/japanese-unslop-lint"
stamp="$(date +%Y%m%d%H%M%S)"

usage() { sed -n '6,8s/^#   //p' "$0"; }
claude=1 codex=1
case "${1:-}" in
  "") ;;
  --claude) codex=0 ;;
  --codex) claude=0 ;;
  -h|--help) usage; exit 0 ;;
  *) echo "不明な引数です: $1" >&2; usage >&2; exit 2 ;;
esac

say() { printf '  %s\n' "$*"; }
if [ "$claude" = 1 ] && [ "$codex" = 1 ]; then target="Claude Code と Codex"
elif [ "$claude" = 1 ]; then target="Claude Code"
else target="Codex"; fi
echo "japanese-unslop-lint を $target に入れます"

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

# 2. スキル（Claude Code は ~/.claude/skills、Codex は ~/.agents/skills）
#    スキルを直したら、このスクリプトを実行し直す
dirs=()
[ "$claude" = 1 ] && dirs+=("$HOME/.claude/skills")
[ "$codex" = 1 ] && dirs+=("$HOME/.agents/skills")
for d in "${dirs[@]}"; do
  mkdir -p "$d"
  rm -rf "$d/suikou"
  cp -R "$KIT/skills/suikou" "$d/suikou"
  say "スキル: $d/suikou"
done

# 3. 基本ルール
#    両方: ~/.codex/AGENTS.md に置き、CLAUDE.md から読み込む
#    Claude Code だけ: ~/.claude/japanese-unslop-lint.md に置き、CLAUDE.md から読み込む
if [ "$codex" = 1 ]; then
  mkdir -p "$HOME/.codex"
  if [ -e "$HOME/.codex/AGENTS.md" ]; then
    cp "$KIT/home/.codex/AGENTS.md" "$HOME/.codex/AGENTS.unslop-lint.md"
    say "~/.codex/AGENTS.md は既にあるため AGENTS.unslop-lint.md として置きました。内容を手で統合してください"
  else
    cp "$KIT/home/.codex/AGENTS.md" "$HOME/.codex/AGENTS.md"; say "~/.codex/AGENTS.md を作りました"
  fi
fi
if [ "$claude" = 1 ]; then
  mkdir -p "$HOME/.claude"
  if [ "$codex" = 1 ]; then
    import='@~/.codex/AGENTS.md'
  else
    cp "$KIT/home/.codex/AGENTS.md" "$HOME/.claude/japanese-unslop-lint.md"
    say "~/.claude/japanese-unslop-lint.md を置きました"
    import='@~/.claude/japanese-unslop-lint.md'
  fi
  # どちらかの読み込み行が既にあれば足さない
  if ! grep -qsxE '@~/\.codex/AGENTS\.md|@~/\.claude/japanese-unslop-lint\.md' "$HOME/.claude/CLAUDE.md"; then
    [ -e "$HOME/.claude/CLAUDE.md" ] && cp "$HOME/.claude/CLAUDE.md" "$HOME/.claude/CLAUDE.md.bak.$stamp"
    printf '\n%s\n' "$import" >> "$HOME/.claude/CLAUDE.md"
    say "~/.claude/CLAUDE.md に $import を追記しました"
  fi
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
if [ "$claude" = 1 ]; then
  merge "$HOME/.claude/settings.json" "$KIT/home/.claude/settings.unslop-lint.json"; say "~/.claude/settings.json にフックと language を追記しました"
fi
if [ "$codex" = 1 ]; then
  merge "$HOME/.codex/hooks.json" "$KIT/home/.codex/hooks.json"; say "~/.codex/hooks.json にフックを追記しました"
fi

msg=()
[ "$claude" = 1 ] && msg+=("Claude Code は新しいセッションから")
[ "$codex" = 1 ] && msg+=("Codex は /hooks でフックを信頼すると")
if [ "${#msg[@]}" = 2 ]; then echo "完了しました。${msg[0]}、${msg[1]}有効になります。"
else echo "完了しました。${msg[0]}有効になります。"; fi
