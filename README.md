# japanese-unslop-lint

Claude Code と Codex が書く日本語を、少ないトークン消費で整えるための設定一式です。

## 構成

| ファイル | 読み込まれるタイミング | 役割 |
| --- | --- | --- |
| `~/.codex/AGENTS.md` | 毎回（Codex） | 言語、用語、書き方、話し方の基本ルール |
| `~/.claude/CLAUDE.md` | 毎回（Claude Code） | `@~/.codex/AGENTS.md` を読み込む1行だけ |
| `skills/suikou/SKILL.md` | 文章を書く作業のときだけ | 書く前に決めること、書き方、japanese-unslop-lint で拾えない確認項目 |
| `skills/suikou/references/*.md` | 判断に迷ったときだけ | 三原則、Layer1〜4、推敲ルール、直した例 |
| `home/.config/japanese-unslop-lint/japanese-unslop-lint.py` | フックから実行（モデルは読まない） | 辞書と規則で文章を検査する |
| `home/.config/japanese-unslop-lint/prh.yml` | japanese-unslop-lint が読む | 文脈によらず置き換えてよい表現 |
| `home/.config/japanese-unslop-lint/patterns.yml` | japanese-unslop-lint が読む | 文脈によって直し方が変わる表現 |

モデルが毎回読むのは AGENTS.md だけです。語の言い換え一覧はリンターの辞書に置いているので、コンテキストを使いません。

## 入れ方

好きな場所に clone して、その中で install.sh を実行します。

```
git clone https://github.com/atamagaokasii/japanese-unslop-lint.git
cd japanese-unslop-lint
./install.sh
```

片方だけを使う場合は、引数で入れる先を選びます。

| 実行方法 | 入れる先 |
| --- | --- |
| `./install.sh` | Claude Code と Codex の両方 |
| `./install.sh --claude` | Claude Code だけ。`~/.codex` には何も置きません |
| `./install.sh --codex` | Codex だけ。`~/.claude` には何も置きません |

`--claude` のときは、AGENTS.md の中身を `~/.claude/japanese-unslop-lint.md` として置き、`~/.claude/CLAUDE.md` に `@~/.claude/japanese-unslop-lint.md` を追記します。

- install.sh は自分の置き場所を調べ、そこを参照するように設定します。`~/.config/japanese-unslop-lint` はリポジトリ内へのシンボリックリンクになるので、辞書を直すとすぐ反映されます
- リポジトリを移動したときと、スキルや AGENTS.md を直したときは、install.sh を実行し直します
- `~/.claude/settings.json` に `"language": "japanese"` とフックを、`~/.codex/hooks.json` にフックを追記します。元のファイルは `.bak.<日時>` として残ります
- `~/.codex/AGENTS.md` が既にあるときは上書きせず、`AGENTS.unslop-lint.md` として置きます。中身は手で統合してください
- Codex では `/hooks` を開き、追加したフックを信頼するまでフックは動きません
- Python 3.8 以上だけで動きます。PyYAML があれば辞書の読み込みに使います

## 動き方

| フック | 検査する対象 | 指摘の範囲 | 指摘があったとき |
| --- | --- | --- | --- |
| Claude Code `PostToolUse`（Write/Edit/MultiEdit） | 書き込んだ .md .mdx .txt .html | Edit では書き換えた行だけ | 指摘が Claude に渡り、Claude が直す |
| Codex `PostToolUse`（apply_patch） | パッチで追加した行 | 追加した行だけ | ツールの結果が指摘に置き換わる |
| Claude Code・Codex `Stop` | 最後の返答 | 英語の返答と error の語だけ | 返答の書き直しを求める（連続2回まで） |

指摘がない回は何も出力しないので、トークンを使いません。返答への指摘を英語と error に絞っているのは、言い回しの指摘で長い返答を書き直すとトークンを多く使うためです。

ファイルに対する指摘は4段階です。

- `error`: 使わない言葉（比喩、英語の造語）
- `prh`: 置き換え先が決まっている表現
- `warn`: 直し方を文脈で判断する表現、長い文、体言止め
- `info`: 「など」「適切に」のような語。件数だけを1行で表示し、これだけならフックは何も返しません

次の部分は検査しません。

- コードブロック、インラインコード、URL、ファイルパス、`>` の引用
- `CLAUDE.md`、`AGENTS.md`、`SKILL.md`、`references/` の下（悪い例を意図して載せているため）
- 全体が英語のファイル（英語で書く前提のファイルとみなす）
- `<!-- unslop-lint-ignore -->` を付けた行と、`<!-- unslop-lint-disable -->` から `<!-- unslop-lint-enable -->` までの範囲

## 手で実行する

```
python3 ~/.config/japanese-unslop-lint/japanese-unslop-lint.py docs/*.md
gh pr view 123 --json body -q .body | python3 ~/.config/japanese-unslop-lint/japanese-unslop-lint.py --stdin --name "PR 本文"
```

CI では `ci/lint-pr-body.sh <PR 番号>` で PR 本文を検査できます。指摘があると終了コード 1 を返します。

## 辞書を育てる

AI の文章で気になる表現を見つけたら、次の基準で登録先を選びます。

- 常に同じ表現に置き換えてよい: `prh.yml` に `expected` と `pattern` を書く
- 直し方が文脈で変わる: `patterns.yml` に `level` と `message` を書く
- 返答でも必ず止めたい: `patterns.yml` で `level: error` にする

`pattern` は文字列か `/正規表現/` で書きます。`/.../i` で大文字と小文字を区別しません。

## 調整用の環境変数

| 変数 | 既定値 | 内容 |
| --- | --- | --- |
| `UNSLOP_LINT_MAX_SENTENCE` | 100 | 長い文とみなす文字数 |
| `UNSLOP_LINT_MAX_REPORT` | 12 | 1回に表示する指摘の上限 |
| `UNSLOP_LINT_MAX_BLOCKS` | 2 | Stop フックで続けて書き直しを求める回数の上限 |
| `UNSLOP_LINT_DISABLE` | なし | `1` にするとフックをすべて止める |
