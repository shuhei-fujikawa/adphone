# 読み方と再現手順

[試験結果](README.md) · [比較画面](results/index.html) · [試験条件](methods.md) · [実機評価票](field-template.csv)

## まず閲覧する

1. ZIP があれば展開してフォルダー構成を保つ。`adphone-pi/docs/field-study/guide.html` が報告書、`adphone-pi/docs/field-study/results/index.html` が比較画面。どちらもローカルファイルとして開ける。比較画面は JavaScript が必要。直接の閲覧だけなら Python、Node.js、GitHub、アドフォンへの接続は不要。
2. 「市域の比較」で、同じ局数・配置・無線条件のまま、従来方式、受付優先、受付優先＋代替承認を順番に比較する。宛先を変更した件数に注意する。「投稿ごとの経路」で未達や中継のあった投稿も調べられる。「宛先の固定」は同じ条件で担当受付を変えず、移動と定期交換間隔を変える追試。
3. 「1件の共有」で取得の時間経過と各試行のばらつき、「分断と復帰」で分断・再起動、24時間の送信量を確認する。「経路を再生」では4局の通信イベントに沿って時刻を動かせる。「通常版」では既存の実験条件に切り替えられる。数値は計算済みで、操作中に電波を送ったり、実際の災害情報を取得したりすることはない。
4. スマホ画面を試す場合は同梱の `adphone/dist/recovery/index.html` をファイルとして開き、訓練を選択する。既存の操作版の訓練用データは今回の市域結果とは別。訓練の表示を現地の安全・通信状態の判断には使えない。ZIP 内のままのプレビュー、一部スマホのファイル閲覧アプリでは JS を実行できないことがある。

## 版と差分

- 神谷さんの `kmytomoki/adphone-pi` の main は `a527044ea0926c7b8a658d490e6caab4d744b2fa`。今回の変更前の Pi 側ローカル版は `94398f1b8b5ac0d4dd4f4266fe96e396d48b5bc8`。
- アプリ側の BLE 復元版は `b3bd726aaee0f0e099171f63e1d88b665b4f5da7`、今回の変更前は `343205f4a9c59c19fbfb1534bf3a91b7079e7f9d`。開発元の develop に差分をそのまま適用できるとは限らない。
- ZIP の `patches` には、今回の作業分と、上記の公開版からの累積変更分を Pi・アプリに分けて収録した。どちらも同じ到達点なので重ねて適用しない。生成済みの結果フォルダーと閲覧用 HTML は別に収録。動作確認は一時的な Git インデックスで行い、作業中のリポジトリのインデックス・ブランチ・リモートを変更していない。
- ZIP の `SHA256SUMS` はファイル単位の整合性確認用。別添の ZIP ハッシュはコピーの破損を調べるためのもの。外部の信頼機関による署名ではない。実機の秘密鍵、個別端末の設定、災害ログ、試験用の個別鍵は含めない。

## 保存済みデータから再集計する

以下は開発用PCでの例。作業場所は `adphone-pi/lpwa`。再集計は Python 3.12 の標準ライブラリで実行できる。

```powershell
python -B -S -m sim.field_report verify
```

[集計器](../../lpwa/sim/field_report.py)は、入力CSV・実験定義・記録済みの再生情報から一時フォルダーで条件別の数表と画面を再生成し、配布内容とバイト単位で照合する。未達を除外した分母、重複試行、局数・乱数の欠落、時間順や署名確認との矛盾、版を比較する条件の相違も検査する。元の無線試験の再実行や、入力ファイルの真正性の証明までは行わない。Git のチェックアウトで改行が変換される場合は展開した ZIP を使う。

## 開発テストを再実行する

今回の環境は Windows x64、PowerShell 7.7、Python 3.12.14、SQLite 3.53.1。Python は `cryptography 50.0.2`、`pyserial 3.5`、`qrcode 8.3.1`、`Pillow 13.0.0`、`numpy 2.3.5`、`matplotlib 3.11.2` を含む開発環境で試験した。実証用 Pi の構成との差に注意する。再シミュレーションや統合テストには依存パッケージが必要。

```powershell
python -B -m unittest discover -s tests
python -B -m unittest tests.test_map_dispatch tests.test_map_ledger tests.test_map_fleet tests.test_map_recall
python -B -m unittest tests.test_city_campaign tests.test_field_study tests.test_outbox_spacing
```

後の2行は先頭の全体実行に含まれる。障害を発生させるテストでは試験用の通信失敗や警告が記録される。実機用のブリッジ、無線設定・セットアップ、診断コマンドは起動しない。

## 小さく再実行する

既存ファイルを上書きしない。以下の例は出力先がまだ存在しない場所で実行する。実際の局名簿・鍵・位置記録・デバイスは不要。

```powershell
python -B -m sim.process_lab --modes change --seeds 17 --out sample-process.jsonl
python -B -m sim.map_faults --modes quiet dispatch --intervals 240 --seeds 1 --out sample-faults.csv
python -B -m sim.map_campaign --cases crowd256 --modes quiet dispatch --seeds 83 --jobs 1 --out sample-city
python -B -m sim.map_day --short --seeds 17 --modes dispatch durable --out sample-hours.csv
```

`--short` は評価用の24時間を4時間へ短縮する。`process_lab` は1地区あたり4プロセスを別々に起動し、一時領域に人工の局状態を作り、終了時に破棄する。`map_day` も台帳を使う条件では一時 SQLite に書き込む。十分な余裕のある開発用 PC で実行する。

## 距離固定の比較を再実行する

```powershell
python -B -m sim.link_check --example --spacing-m 300 --seeds 50 --out example-radio-copy
python -B -m unittest tests.test_link_check tests.test_explog
```

上の例は架空の表を作り、計480試行を実行する。通常の1万局の比較とは独立。`sim.field_report verify` の範囲外なので、[別添](example-radio/model.json)と同じファイル名で出る4ファイルを比較する。補足の計算を含め無線機、実際の設定、投稿ログは使わない。

将来、承認された実測がある場合に限り、別の入力経路を使用できる。`--example` の代わりに `--worksheet` と `--strong-m` を指定する。入力は [例](example-radio/synthetic.csv) と列の順序をそろえた UTF-8 のCSV。`source` は `measured` とし、実際に直接送信したと独立に確認できるものを、欠損も含めて各200件ずつ記録する。日番号は1と2、連番は各日・各距離1〜200。受信時は `received=1` と受信強度、欠損は0で強度は空欄。同じ送信電力・フレーム長・SF7又は9・125 kHz、両日同じ4〜6距離に限る。強いリンクとみなす距離上限を先に決める。局間距離 `--spacing-m` に測定範囲外の値は使えない。既存の `tx` ログだけでは電波の送出は証明できない。

さらに、実験番号・版・無線・配置・障害・論理遮断・時計・観測終了条件を人が照合した上で、任意で `--observed` から [試行表](example-radio/link_trials.csv) と同じ列の確認済み集計だけを渡せる。試行は `source=measured`、各条件で重複しない仮番号、投稿20件、到達件数、制御を含む全送信、到達分の片道遅延中央値（全損時は空欄）とする。比較しない場合は比較対象を空欄にする。`--example` との併用を拒否する。入力の出所・条件の一致を自動証明する機能はない。

通常版の実験用ログでは設定の保存範囲も見直した。[変更版](../../lpwa/mesh/explog.py)では無線の `encryption_key` と `group_key_hex` を伏せ、自由記述、未知の項目、パスなどを設定本文から外す。実験ログの別項目にファイルパス・局番号・時刻等が含まれ得る。古いログはそのまま。原本を外部に提供せず、必要な集計だけを利用する。

## 全実験を作り直す

```powershell
python -B -m sim.field_report commands
```

このコマンドは実行するコマンドの一覧だけを表示する。出力の先頭は比較用の **別の** `lpwa` ディレクトリで実行する。新しい `raw` フォルダーを用意し、比較元の `compat_reference.csv` が同じフォルダーに入るよう、出力パスのプレースホルダーを絶対パスに置き換える。

1. 比較元は神谷さんの上記コミットの変更前の状態。まず全体テストを行った。比較実行用には [compat_campaign.py](../../lpwa/sim/compat_campaign.py) だけをその `sim` に追加し、`--panel common` を実行する。
2. 以降は開発版の `adphone-pi/lpwa` で実行する。市域の [campaigns.json](campaigns.json) は条件・乱数・集計の単位を指定している。複数の実行にまたがっているコントロールは投稿明細まで一致する場合に限り1回にまとめる。
3. `sim.map_mixed` は通常、手元の Git から以前の Pi 版の指定した7ファイルだけを読む。Git 履歴のない ZIP から実行するときは同コマンドに `--reference ../../references/pi-94398f1/mesh` を加える。SHA-256 がコード内の期待値と異なる場合は中止する。
4. 最後に `python -B -m sim.field_report assemble --raw raw --out rebuilt`、続いて `python -B -m sim.field_report verify --out rebuilt`。各実験の順序・実行マシンにより計算時間は変わる。1万局の試行と多数の条件は長時間を要し、少数の並列実行でもメモリを多く使用する。実際の計算ではファイル名の接頭辞を付けて別領域に保存した。`--prefix` で同じ形式を読み込める。
5. 文書の HTML は `docs/field-study` で PowerShell 7 の `./build-guide.ps1` により作る。集計画面とは独立しており、標準の `ConvertFrom-Markdown` を使う。自分の管理する文書だけを入力とする。

## アプリとブラウザ

アプリは Node.js 24.24、Vitest 3.2.6、Playwright Core 1.62.1 と PC 上の Chrome で確認した。実行場所は完全な依存関係を用意した `adphone` 作業ツリー。ZIP の抜粋には `node_modules` やブラウザを含めていない。Python は上のテスト環境を指定する。手元では `PYTHONUTF8=1` で実行した。

```powershell
$env:PYTHON = (Get-Command python).Source
$env:PYTHONUTF8 = '1'
$env:ADPHONE_LPWA_TEST_ROOT = (Resolve-Path ../adphone-pi/lpwa).Path
node node_modules/typescript/bin/tsc --noEmit --pretty false
node node_modules/vitest/vitest.mjs run --maxWorkers=1 --minWorkers=1 --no-file-parallelism
node scripts/build-recovery.mjs
node scripts/check-recovery.mjs
node scripts/check-field-report.mjs ../adphone-pi/docs/field-study/results/index.html
node scripts/check-study-guide.mjs ../adphone-pi/docs/field-study/guide.html
```

環境変数 `ADPHONE_LPWA_TEST_ROOT` がない場合は Python 連携のテストが1件省略される。比較元にも向けて確認したのは `recovery/stationHealth.test.ts` の5件。アプリの型検査とコンポーネントの試験は実機での動作確認とは区別する。

2つの模擬ブラウザから Python のゲートウェイに接続する試験は、以下のいずれも `node scripts/check-recovery-mesh.mjs ../adphone-pi/lpwa` に各引数を続ける。

| 目的 | 追加引数 |
|---|---|
| 通常版の個別・全体連絡、一覧、再接続 | なし、`--directory`、`--municipal`、`--return`、`--desks` |
| QR での手渡し、移動、局の観測区画 | `--stations` 単独、および `--municipal`、`--return`、`--desks` のそれぞれと `--stations` の組 |
| 地図版の SF7 と分断 | `--map --fetch=off`、`--map --fetch=invited`、`--map --fetch=priority`、`--map --fetch=invited --rejoin` |
| 地図版の SF9 と経路変更 | `--map --service=dispatch`、`--map --service=dispatch_compact`、`--map --service=community`、`--map --service=contact`、`--map --service=notice` |

テストはファイルとテスト専用のループバックサーバーに限定。GPS、Web Bluetooth、QR に使うカメラ入力、局の電波を模擬した。Web Bluetooth を実際に使う場面でのブラウザ対応、権限、Bluetooth 受信、画面ロック、端末の互換性はこの手順では評価できない。
