# 馬場日和（公開版）

JRA 全10競馬場（札幌・函館・福島・新潟・東京・中山・中京・京都・阪神・小倉）の天気と、
開催場の馬場情報（馬場状態・クッション値・含水率・レース別情報）を1画面で確認できる
ダッシュボードの、GitHub Pages 向け静的スナップショット版です。

公開ページ: https://yashimo12.github.io/baba-biyori/

## 仕組み

- `generate.py`（Python 3 標準ライブラリのみ）が VM 上でデータを取得し、
  `state.json`（前回取得データの保持用。リポジトリには含めない）にマージ保存して、
  静的ページ `index.html` を生成します。
- 生成のたびに `index.html` の変更を commit / push し、GitHub Pages が配信します。
- 推奨運用: cron 等で25分間隔に `python3 generate.py` を実行する。

## データ取得

- 天気: Open-Meteo（無料・キー不要・CC BY 4.0）。全10場の緯度経度をカンマ区切りで
  並べ、1回の呼び出しで取得する。
- 馬場情報: JRA 公式の馬場情報ページ（https://www.jra.go.jp/keiba/baba/ の
  index.html / index2.html / index3.html、Shift_JIS）。`data-current-course` と
  見出しから場・開催名・日付を読み、馬場状態（芝・ダート）を取る。
- クッション値・含水率: 同ページが読み込む断片 `_data_cushion.html` /
  `_data_moist.html` をキャッシュバスター（`?_=<現在時刻>`）付きで取得し、
  `id="rc<場の英字>"` ブロックの最初の unit から読む。測定日時も保持し、
  断片が前日分の間は「前日測定」と明記して表示する。
- 当日分の上書き: kaisai_info（JRADB accessJ へ `CNAME=pw01iwtS3/CD` を POST）を
  取得し、静的見出しの日付以降で最も早いエントリを当日分として、見出し・日付・
  天候・芝／ダート馬場状態を上書きする（空値では上書きしない）。kaisai_info には
  当日分と翌日分が同居するため、場ごとに複数エントリを開催日順で扱う。
- レース: 発走時刻・レース名・芝ダート・距離は JRA 公式の出馬表（JRADB accessD）。
  一覧 CNAME は kaisai_info の `decided_link_para` を優先し、無い場は選択ページ
  （入口 CNAME `pw01dli00/F3`）に埋め込まれたチェックサム付き CNAME を辿る。
  詳細ページ（pw01dde01…）から各レースを読む。CNAME は自前で組み立てない。

## 取得失敗時のルール

- 天気・馬場情報・レース情報は独立にマージする。レース情報は場ごと。
  失敗した取得結果で正常だった前回データを上書きしない。
- 前回データを表示するときは、その旨を画面に明示する（バナー／パネル内注記）。
- 保持に日付制限は付けない。次に正常取得できるまで保持する。
- JRA は一時的に 403 を返すことがあるため、取得はバックオフ付きで再試行する。

## 実行方法

```
cd ~/workspace/baba-biyori-public
python3 generate.py                  # 取得→生成→commit/push
BABABIYORI_NO_PUBLISH=1 python3 generate.py   # 生成のみ（公開しない）
```

障害試験用に `BABABIYORI_JRA_BABA_BASE` / `BABABIYORI_OPEN_METEO_URL` /
`BABABIYORI_ACCESSJ_URL` で取得先を差し替えられる。

## 仕様との差異・未検証事項

- レース結果（accessS）経由の過去分レース取得は未実装。過去の開催分については
  state.json に保持された前回データを表示する（保持ルールでカバー）。
  当日・翌日分は出馬表（accessD）で取得する。
- 「開催当日の朝、静的ページが前日表示のままの時間帯」での当日分切り替わりは、
  kaisai_info 上書きとして実装済みだが、その時間帯での実地検証は未実施
  （初回実行は 2026-12-12 10時台で、静的ページも当日分に切替済みだった）。
- 2回目表示の即時性は静的ページのためブラウザキャッシュ依存（Pages 配信）。
- スマホ実機でのフォント表示の最終確認は未実施（CSS 値は仕様どおり固定px）。

## 出典

- 天気データ出典：Open-Meteo（CC BY 4.0）
- 馬場情報・レース情報出典：JRA公式サイト
