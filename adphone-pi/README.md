# アドフォンのLPWA通信と移動中継の検証

[アプリと試験の概要](../README.md)　[経路制御](lpwa/mesh/mapdispatch.py)　[市域試験](lpwa/sim/map_campaign.py)　[試験条件](docs/field-study/campaigns.json)　[テスト](lpwa/tests/)

このディレクトリには [kmytomoki/adphone-pi の a527044](https://github.com/kmytomoki/adphone-pi/tree/a527044ea0926c7b8a658d490e6caab4d744b2fa) を基にした、開発PCで動かすための通信処理、シミュレーター、試験と記録を収録しています。Fujikawaの検証版です。実証機用の配布物は含めていません。チーム側の配布版や実機の運用設定は更新していません。

**[試験結果](docs/field-study/README.md)**　[製品構成](docs/field-study/system.md)　[過去の開発](docs/field-study/prior.md)　[実装](docs/field-study/protocol.md)　[測定条件](docs/field-study/methods.md)　[実機評価計画](docs/field-study/evaluation.md)　[保存済みのCSVとJSON](docs/field-study/results/)

[検証用ZIP（約7.5 MB）](https://raw.githubusercontent.com/shuhei-fujikawa/adphone/refs/heads/main/downloads/AdPhone-Field-Study-Local.zip) を展開して `START.html` を開くと、比較画面と訓練地図をオフラインで操作できます。ZIP中の `patches/adphone-pi-from-a527044.patch` は公開版からの累積変更、`patches/adphone-pi-from-94398f1.patch` は前回の開発版からの追加変更です。同じ到達点を基にした差分なので重ねて適用しないでください。

## 機材と互換性

| 区間 | 調査した構成 | この版での扱い |
|---|---|---|
| スマホと手元の局 | BLE GATT v2、BlueZ、Raspberry Pi 4B | 通常版の対応局ではGNSSの状態と推定送信時間を照会。スマホだけでLPWAに直接参加することはできません |
| 局と局 | E220-900T22S(JP)系のLoRa、920 MHz帯 | 通常版は既存のフレームを維持。地図専用版では毎回、次の登録局を1台指定します |
| 位置 | スマホのGPS、局に任意搭載のL76K | 本人が確認した報告地点、局の直近の測位、保存した設置位置を区別。全局の位置を経路計算に配りません |
| 製品化の構想 | IF-Rev.0、保持電源、CM4等 | 基板・電池・量産機の性能は未確認です |

[機材の記録](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/hardware/productization/current_state.md)　[目標構成](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/hardware/productization/target_architecture.md)　[評価計画](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/research/experiment_plan.md)

通常版の `routed` は論理的に個別の宛先を扱いますが、無線の全局宛て送信も使います。再接続時の送信箱の再投入を分散する設定を加え、既定は従来の動作を維持しました。地図専用の `routing=map` は別の通信方式です。両方式の局が互いをそのまま中継することはできません。

地図専用版は、信頼できる経路で事前登録した局と受付の名簿を使います。署名付きの経路情報を周囲の局も聞いて学習します。本文を区間ごとに暗号化し、報告元と受領元の署名を確認します。登録された中継局には本文が読めます。署名から災害情報の真偽や担当者の対応を判定することはできません。

## 開発PCで試す

このリポジトリを取得してルートから実行します。以下はPowerShellの例です。集計の照合には Python 3.12 の標準ライブラリだけを使います。実機の設定や秘密鍵は不要です。

```powershell
Set-Location adphone-pi/lpwa
python -B -S -m sim.field_report verify
```

シミュレーションを新たに実行する場合は、続けて開発環境を用意します。仮想環境はリポジトリの外に作ります。

```powershell
python -m venv ../../../adphone-test-env
$py = (Resolve-Path ../../../adphone-test-env/Scripts/python.exe).Path
& $py -m pip install cryptography pyserial qrcode Pillow numpy matplotlib
& $py -B -m unittest discover -s tests
```

開発時に使用したバージョンは Python 3.12.14、cryptography 50.0.2、pyserial 3.5、qrcode 8.3.1、Pillow 13.0.0、numpy 2.3.5、matplotlib 3.11.2。上のインストール例はバージョンを固定していません。

### 小規模の確認

続けて `adphone-pi/lpwa` から実行します。出力先には未使用の名前を指定してください。

```powershell
& $py -B -m sim.map_campaign --cases crowd256 --modes quiet dispatch --seeds 83 --jobs 1 --out sample-city
& $py -B -m sim.process_lab --modes change --seeds 17 --out sample-process.jsonl
```

最初の試験は256局、16受付、25投稿、SF9、仮の基準距離200 mです。乱数83では、従来方式 `quiet` が180秒以内に6件到着・2件確認、受付優先 `dispatch` が11件到着・6件確認でした。`sample-city/runs.csv` で各試行、`sample-city/posts.csv` で未達を含む投稿別の結果を確認できます。後者のコマンドは4局を別々のプロセスで動かし、中継経路を切り替えます。

### 1万局での比較

```powershell
& $py -B -m sim.map_campaign --cases wards10000 town10000 --modes quiet dispatch dispatch_choice --seeds 107 109 113 --sf 9 --radius 200 --budget 4096 --jobs 1 --out city-10000
```

仮想無線を使った18試行です。計算時間とメモリを多く使います。実際に1万台を同時稼働させた試験は行っていません。以下の各行は3試行で投稿3,000件です。受付到達は指定した受付が検証済みの情報を取得した件数で、地図差分の取得も含みます。受領確認は署名付き返信が投稿元に届いた件数です。どちらも投稿後180秒以内で集計しました。

| 移動と方式 | 到達 | 受領確認 | 宛先変更 | 全送信 |
|---|---:|---:|---:|---:|
| 地区内中心・従来 | 2,057 | 1,673 | 0 | 353,660 |
| 地区内中心・受付優先 | 2,262 | 2,062 | 0 | 243,402 |
| 地区内中心・代替受付許可 | 2,752 | 2,473 | 682 | 243,674 |
| 全域自由・従来 | 9 | 5 | 0 | 357,644 |
| 全域自由・受付優先 | 13 | 9 | 0 | 221,798 |
| 全域自由・代替受付許可 | 2,012 | 1,707 | 2,457 | 224,096 |

- **配置と負荷**　約7.67 km四方、受付625局、固定中継局なし。地区内中心では各地区の受付と担当12局が地区内を歩き、担当3局が全域を歩きます。全域自由では受付を含む全局が市域を移動します。起動180秒後から0.6秒間隔で1,000件を投稿します。
- **無線の仮定**　SF9、125 kHz、基準距離200 m、1局60秒あたりの送信予算4,096 B。半二重、干渉や受信変動をモデル化しました。200 mで確実に通信できるという意味はありません。
- **代替受付**　元の経路が不明で候補がある場合、全員が署名前に変更を承認する仮定です。全域自由での到達2,012件のうち2,003件は変更先です。元の担当への引き継ぎは確認していません。
- **全員への共有**　別の1,000局試験では、1件の情報が999局すべてに届いた試行は75回中0回でした。全員への即時配信も最短経路も保証できません。

## 追加した主な処理

- [受付優先の中継](lpwa/mesh/mapdispatch.py) は経路が途切れた報告を最大12件、最長45秒保留します。本送信は最大3試行で、受付の署名がなければ受領済みにしません。
- [個別の案内](lpwa/mesh/mapnotice.py) と[再取得](lpwa/mesh/maprecall.py) は、受付への送信と周囲への地図共有を分けて評価するための機能です。
- [送信台帳](lpwa/mesh/mapledger.py) は再起動をまたいで送信枠の消費を記録します。報告本文やGPSの永続保存には使いません。
- [名簿の検査](lpwa/mesh/map_fleet.py) は局番号、鍵の名簿、受付、変調や受信設定の不一致を確認します。
- [距離表の比較](lpwa/sim/fixed_target.py) と[1局へ預ける追加試験](lpwa/sim/relay_search.py) は、宛先を変えずに移動時の到達を調べます。預け入れは試験専用です。

[詳細な再現手順](docs/field-study/reproduce.md) は試験時にアプリとPiのフォルダーを並べて置いた構成です。このリポジトリのルートでアプリの統合試験を行う場合は、手順中の `../adphone-pi/` を `./adphone-pi/` に置き換えてください。比較用の別バージョンが必要な `sim.map_mixed` と `sim.compat_campaign` の公開元の試験には、展開したZIPの `references/` が使えます。

実機のモニター受信、衝突、測位、同時接続、電源断、消費電力や法令適合の確認が残ります。試験結果は実際の避難判断には使えません。
