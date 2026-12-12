# Tools

Human × AI協働のための補助ツール集

## markdown-to-docs.gs

AIが生成したMarkdownテキストをGoogle Docsにコピペしたときに残るアスタリスクや#記号を適切なフォーマットに変換するGoogle Apps Script。

### 対応フォーマット

| Markdown | 変換後 |
|----------|--------|
| `# 見出し` | Heading 1 |
| `## 見出し` | Heading 2 |
| `### 見出し` | Heading 3 |
| `**太字**` | **太字** |

### 使用方法

1. Google Docsを開く
2. 拡張機能 > Apps Script
3. `markdown-to-docs.gs` のコードを貼り付けて保存
4. `convertMarkdownToDocs()` を実行

### 制限事項

- イタリック (`*text*`) は未対応
- リンク (`[text](url)`) は未対応
- リスト (`-`, `1.`) は未対応

拡張が必要な場合はPRをお願いします。

---

## pdf-to-jww/【候補】

CAD から出したベクタ PDF の1頁を Jw_cad の JWW に起こすスクリプト。線は線・円弧に、アウトライン化された文字は
MS ゴシックの手本と照合して文字データに、寸法の●は実点に戻す。起こした要素をレイヤに振り分ける画面
（振り分けアプリ。機械で決まる分は自動で置き、判断のつかない要素は区分ごとに人が選ぶ）も付けた。通したのは図面1枚。詳しくは
[pdf-to-jww/README.md](pdf-to-jww/README.md)。読み取りは [jww-reader/](jww-reader/)（読み取り専用）を使う。

---

## pdf-accounting-manager.gs

Google Drive内のPDF（請求書・領収書・明細書など）を Gemini API で一括解析し、スプレッドシートに一覧・集計するGoogle Apps Script。

大量のPDFでもApps Scriptの実行時間制限（6分）を超えないよう、**途中で中断 → 自動再開**する設計になっている。

### 主な機能

| 機能 | 内容 |
|------|------|
| PDF解析 | Gemini APIで書類種別・発行元・宛先・日付・金額・品目を抽出 |
| 複数書類対応 | 1ファイルに複数書類があれば行を分けて展開 |
| 集計 | 書類種別・発行元・宛先ごとの件数をレポート化 |
| 中断・自動再開 | 実行時間制限の手前で中断し、トリガーで自動再開 |
| 排他制御 | LockService と実行フラグで二重起動を防止 |

### 使用方法

1. 新しいスプレッドシートを作成
2. 拡張機能 > Apps Script
3. `pdf-accounting-manager.gs` のコードを貼り付けて保存
4. APIキーとフォルダIDを設定（下記）
5. メニュー「📄 PDF管理」→「🚀 全件処理を開始」

### 設定（重要）

| 項目 | 設定先 | 説明 |
|------|--------|------|
| `GEMINI_API_KEY` | **スクリプトプロパティ推奨** | [Google AI Studio](https://aistudio.google.com/) で取得 |
| `ROOT_FOLDER_ID` | `CONFIG` | 解析対象のDriveフォルダID |

> **APIキーはソースに直接書かず、スクリプトプロパティ（`GEMINI_API_KEY`）に保存することを推奨します。**
> このファイルを共有・公開する際は、キーやフォルダIDを絶対に含めないでください。

### 制限事項

- 1ファイルあたり20MBまで（Gemini APIの制限）
- 解析精度はGeminiモデルに依存（金額・日付は要確認）
- 出力は人間が確認・補正してから利用する前提

---

*Created with Claude, prompted by Hideki Hirayama (2026-06-27)*

---

## jww-reader/

Jw_cad の `.jww` ファイルを Python だけで読み取り、PDF / SVG に出力する読み取り専用ツール群。Jw_cad 本体も外部変形も使わない。

| ファイル | 内容 |
|----------|------|
| `jwwread.py` | JWW バイナリ → 辞書（中間表現）。依存なし（標準ライブラリのみ） |
| `tosvg.py` | 中間表現 → SVG。依存なし |
| `topdf.py` | 中間表現 → PDF。`reportlab` が必要 |

### 使用方法

```bash
cd tools/jww-reader
pip install reportlab            # PDF 出力のみ必要
python3 tosvg.py input.jww output.svg
python3 topdf.py input.jww output.pdf
```

対応クラスは `CDataSen`（線）・`CDataEnko`（円弧）・`CDataMoji`（文字）・`CDataSolid`（ソリッド。多角形と塗り円の両方）・`CDataTen`（点）・`CDataSunpou`（寸法図形）・`CDataBlock`（ブロック参照）の7つ。`CDataList`（ブロック定義）のみ未対応だが、これはエンティティリストの後ろに続くため走査は完走する。

座標は「図面上の mm」で入っている。実寸に直すには要素の属するレイヤグループの縮尺を掛ける（`実寸mm = 値 × ir['scale'][e['glayer']]`）。レイヤグループごとに縮尺が違うので、全要素を同じ係数で換算してはいけない。

公式データ形式仕様書（http://www.jwcad.net/jwdatafmt.txt ）が公開されており、そこに書かれていない実装上の落とし穴——MFC の番号表をクラスとオブジェクトで共有すること、要素数が 32,766 を超えるとタグが WORD から DWORD に変わること、線種番号 101 以上のソリッドは多角形ではなく塗り円であること、仕様書の `CDataSen::Serialize` の誤記など——は `jww-reader/README.md` にまとめてある。

### 注意

- **実図面と派生成果物（PDF / SVG）はコミットしない。** `.gitignore` で除外済み。
- Jw_cad の利用規約は本体の改変・修正版配布を禁じている。本ツールは本体に一切触れず、出力された `.jww` のみを解析対象とする。
- 出力は人間が確認してから利用する前提。

---

*Created with Claude, prompted by Hideki Hirayama (2026-09-02)*
