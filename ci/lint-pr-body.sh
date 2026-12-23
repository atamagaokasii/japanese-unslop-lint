#!/usr/bin/env bash
# PR 本文を japanese-unslop-lint で検査する。CI やローカルで実行する。
#   使い方: ci/lint-pr-body.sh <PR 番号>
# リポジトリに japanese-unslop-lint を同梱する場合は JLINT にそのパスを指定する。
set -euo pipefail
JLINT="${JLINT:-$HOME/.config/japanese-unslop-lint/japanese-unslop-lint.py}"
gh pr view "${1:?PR 番号を指定してください}" --json body -q .body \
  | python3 "$JLINT" --stdin --name "PR #$1 本文"
