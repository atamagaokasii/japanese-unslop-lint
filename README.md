# japanese-unslop-lint

Claude Code と Codex が書く日本語を検査し、比喩（`本丸`、`勝ち筋`）や英語の直訳（`当たります`）を見つけてモデルに直させる設定一式です。言い換えの一覧はプロンプトに入れずにリンターの辞書に置くので、一覧の分のトークンを消費しません。

## 構成

リポジトリには次のファイルがあります。

| リポジトリ内のファイル | 役割 |
| --- | --- |
| `home/.codex/AGENTS.md` | 言語、用語、書き方、話し方の基本ルール |
| `home/.claude/CLAUDE.md` | 基本ルールを読み込む1行。install.sh は、この1行を `~/.claude/CLAUDE.md` に追記します |
| `skills/suikou/SKILL.md` | 書く前に決めること、書き方、japanese-unslop-lint で見つけられない点の確認項目 |
| `skills/suikou/references/*.md` | 文章の書き方の原則、語・文・文章全体のルール、実際に直した例 |
| `home/.config/japanese-unslop-lint/japanese-unslop-lint.py` | 辞書と規則で文章を検査するリンター |
| `home/.config/japanese-unslop-lint/prh.yml` | 文脈によらず置き換えてよい表現の辞書 |
| `home/.config/japanese-unslop-lint/patterns.yml` | 文脈によって直し方が変わる表現の辞書 |

モデルが読むタイミングは、ファイルによって違います。

| ファイル | モデルが読むタイミング |
| --- | --- |
| 基本ルール | セッションごとに毎回 |
| SKILL.md | 文章を書く作業のときだけ |
| references/*.md | SKILL.md を読んでも判断に迷ったときだけ |
| リンターと辞書 | モデルは読みません。フックがリンターを実行し、指摘だけをモデルに渡します |

## 入れ方

好きな場所に clone して、clone したディレクトリで install.sh を実行します。

```
git clone https://github.com/atamagaokasii/japanese-unslop-lint.git
cd japanese-unslop-lint
./install.sh
```

Claude Code か Codex の一方だけに入れるときは、install.sh に `--claude` か `--codex` を付けます。

| コマンド | インストール先 | 基本ルールの置き場所 |
| --- | --- | --- |
| `./install.sh` | Claude Code と Codex | `~/.codex/AGENTS.md`。Claude Code は `~/.claude/CLAUDE.md` からこのファイルを読み込みます |
| `./install.sh --claude` | Claude Code だけ。`~/.codex` には何も置きません | `~/.claude/japanese-unslop-lint.md`。`~/.claude/CLAUDE.md` からこのファイルを読み込みます |
| `./install.sh --codex` | Codex だけ。`~/.claude` には何も置きません | `~/.codex/AGENTS.md` |

install.sh は次のことを行います。

- `~/.config/japanese-unslop-lint` に、リポジトリ内の `home/.config/japanese-unslop-lint` へのシンボリックリンクを作ります。prh.yml と patterns.yml を直すと、次にフックが動いたときから反映されます
- `skills/suikou` の下のファイルと基本ルールは、リポジトリからホームディレクトリへコピーします。これらを直したときと、リポジトリを移動したときは、install.sh を実行し直します
- `~/.claude/CLAUDE.md` に、基本ルールを読み込む1行を追記します（`--codex` のときを除く）
- `~/.claude/settings.json` に `"language": "japanese"` とフックを追記します（`--codex` のときを除く）
- `~/.codex/hooks.json` にフックを追記します（`--claude` のときを除く）
- 設定ファイルを書き換える前に、元のファイルを `.bak.<日時>` としてコピーします

注意点が3つあります。

- `--claude` を付けずに実行したとき、`~/.codex/AGENTS.md` が既にあれば上書きせず、`~/.codex/AGENTS.unslop-lint.md` として置きます。`AGENTS.unslop-lint.md` の内容を、手で `AGENTS.md` に統合してください
- Codex では、`/hooks` を開いて追加したフックを信頼するまで、フックは動きません
- リンターに必要なのは Python 3.8 以上だけで、ほかのパッケージは要りません。PyYAML が入っていればリンターは辞書の読み込みに PyYAML を使い、入っていなければ同梱の簡易パーサーで読みます

## 動き方

リンターの指摘は4段階です。

- `error`: どの文脈でも使わない語（比喩、英語の造語）
- `prh`: 置き換え先が決まっている表現
- `warn`: 直し方を文脈で判断する表現、長い文、体言止め
- `info`: <!-- unslop-lint-ignore -->「など」「適切に」のような語。件数だけを1行で表示します。info の指摘しかないときは、フックは何も返しません

フックは次のタイミングでリンターを実行します。

| フック | 検査する対象 | 指摘する範囲 | 指摘があったとき |
| --- | --- | --- | --- |
| Claude Code `PostToolUse`（Write/Edit/MultiEdit） | 書き込んだ .md .mdx .txt .html | Write ではファイル全体、Edit と MultiEdit では書き換えた行だけ | 指摘が Claude に渡り、Claude がファイルを直す |
| Codex `PostToolUse`（apply_patch） | パッチで追加した行 | 追加した行だけ | ツールの結果の代わりに指摘がモデルに渡り、モデルがファイルを直す |
| Claude Code・Codex `Stop` | 最後の返答 | 英語で書いた返答と、`error` の語だけ | 返答の書き直しを求める（連続2回まで） |

指摘がないときはフックが何も出力しないので、モデルのトークンを消費しません。返答の検査を英語と `error` に絞っているのは、言い回しの指摘を受けて長い返答を書き直すと、トークンを多く消費するためです。

次の部分は検査しません。

- コードブロック、インラインコード、URL、ファイルパス、`>` の引用
- `CLAUDE.md`、`AGENTS.md`、`SKILL.md`、`references/` の下（悪い例を意図して載せているため）
- 全体が英語のファイル（英語で書く前提のファイルとみなす）
- `<!-- unslop-lint-ignore -->` を付けた行と、`<!-- unslop-lint-disable -->` から `<!-- unslop-lint-enable -->` までの範囲

リンターが見つけるのは、辞書に登録した語と、長い文や体言止めのように形で判定できるものだけです。指示語が何を指すのか、手順に具体的な操作が書いてあるかは判定できません。これらは、SKILL.md の確認項目に沿ってモデルが読み直して確認します。

## 手で実行する

```
python3 ~/.config/japanese-unslop-lint/japanese-unslop-lint.py docs/*.md
gh pr view 123 --json body -q .body | python3 ~/.config/japanese-unslop-lint/japanese-unslop-lint.py --stdin --name "PR 本文"
```

CI では `ci/lint-pr-body.sh <PR 番号>` で PR 本文を検査できます。指摘があると、スクリプトは終了コード 1 を返します。

## 辞書を育てる

AI の文章で気になる表現を見つけたら、次の基準で登録先を選びます。

- 常に同じ表現に置き換えてよい: `prh.yml` に `expected` と `pattern` を書く
- 直し方が文脈で変わる: `patterns.yml` に `level` と `message` を書く
- 返答に含まれていたら必ず書き直しを求めたい: `patterns.yml` で `level: error` にする

辞書に登録できるのは、文字列か正規表現で見つけられる表現だけです。「片方」が何を指すのかのように、前後の文を読まないと問題かどうかが決まらない書き方は、辞書ではなく SKILL.md の確認項目か `references/slop-examples.md` の例に足します。

`pattern` は文字列か `/正規表現/` で書きます。`/.../i` のように末尾に `i` を付けると、大文字と小文字を区別しません。

## 調整用の環境変数

| 変数 | 既定値 | 内容 |
| --- | --- | --- |
| `UNSLOP_LINT_MAX_SENTENCE` | 100 | 長い文とみなす文字数 |
| `UNSLOP_LINT_MAX_REPORT` | 12 | 1回に表示する指摘の上限 |
| `UNSLOP_LINT_MAX_BLOCKS` | 2 | Stop フックで続けて書き直しを求める回数の上限 |
| `UNSLOP_LINT_DISABLE` | なし | `1` にするとフックをすべて止める |
