# ADREN / アドフォンの製品構成と実装の境界

2026年12月23日（UTC）に公開ソース、実証記録、設計資料を照合した。変更と試験は開発PC内で完結している。実証機の構成読み出し、無線送信、実機・本番サービスの起動や停止、配布は行っていない。試験後にコードと報告をFujikawaの個人フォークで共有した。

## どの版を調べたか

| 対象 | 確認したこと | 判断に使える範囲 |
|---|---|---|
| 神谷さんの [adphone-pi の main](https://github.com/kmytomoki/adphone-pi/tree/a527044ea0926c7b8a658d490e6caab4d744b2fa) | `a527044`。手元の分岐元と一致。調査時の `feature/node-gnss` は別コミットでファイルツリーは同一 | 公開ソースと既存のシミュレーター。各実証機に入った版は不明 |
| [11月の実証記録](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/deploy/2026-11-21_drill_update.md#L358-L366) | 11/24 に pi1・2・4・7 の設定確認の記載あり。pi1 と pi7、pi2 と pi4 の間で受信した記録。pi1・2・4 は GNSS ポート設定あり、pi7 はなし | 当時の部分的な疎通記録。GNSS の測位精度、全局同時運用、スマホまで届いた率の証拠にはならない |
| [配布手順](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/deploy/setup_guide.md)・[統合記録 #2](https://github.com/kmytomoki/adphone-pi/pull/2) | 11/27 配布版は `cefaa03`。広告名 `Adphone-<node_name>`、hop_limit 上限10。旧コード整理は `aa1bb39`。12/7 版は統合記録に実機未確認と明記 | 案内された配布版、現在の main、実装済み、実地で合格済みを区別する。古い Pi が混在すると中継数8以上で互換性に問題がある |
| スマホの [Okinawa-Rewave/adphone の develop](https://github.com/Okinawa-Rewave/adphone/blob/532ae359c897e2fd1f25cd5717fb49ac89acedec/lib/ble2.ts) | `532ae35` の `BleContext` が使う `lib/ble2.ts` はスキャンと接続を無効化したスタブ。[BLE 復元ブランチ](https://github.com/Okinawa-Rewave/adphone/tree/b3bd726aaee0f0e099171f63e1d88b665b4f5da7) は `b3bd726` | 資料にある別作業ツリーや11月のプレビュー APK と同じ実装かは不明。アプリの README だけでは相互動作を判断できない |
| 会話中のローカル版 | Pi `94398f1`、スマホ `343205f` を今回の変更前の基準にした。後者は BLE 復元ブランチを含む | 再送時の中継取り消しの修正、移動局、自治体向け分散受付、GPS 共有、地図専用モード、Web 訓練版など。神谷さんの main にこれらが入っているという意味ではない |
| 今回のローカル版 | 通常版の送信箱に間隔制御、地図版に移動中継・経路照会・取得優先度・送信枠の復元・設定照合。スマホ側は通常版の局診断、地図の宛先や送信停止の表示など | 経路制御の既定は従来動作。実機向けの推奨設定・製品版は未決定 |

### 過去の開発記録との照合

10月の[システム監査](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/research/system_audit.md)には、当時の未実装事項と後からの追記が混在する。[実装タスク](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/research/implementation_tasks.md)と現行コードを照合した。

- 障害と復帰のモデル P0-1、通常版の送信箱を通す試験 P0-2、実験ログ P0-3、分析 P1-4、校正前の一括実行 P1-5、実験での鍵の事前共有 P1-8 は既存の実装を利用した。今回の新機能に含めない。
- 実験用ノード P0-4、受信側の論理遮断 P1-1 はコードがあり、資料の進捗欄では予備機確認が残る。局そのものの停止、電波が届かない状態、受信後にソフトで捨てる状態は影響が異なる。
- 送信箱から再投入すると通常は無線用の投稿番号が変わる。返信だけを失うと同じ内容が再び届き得るため、実験用の共通番号、無線の重複、受信箱への追加を分けて集計した。地図専用版の中継保留や再取得は、通常版の中継局が本文の保存責任を引き受ける機能とは異なる。

## 現在の機材とソフトウェア

[機材調査](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/hardware/productization/current_state.md) は10月時点。購入依頼や BOM の記載、配線手順、ソースの対応、現物の確認を分けて読んだ。

| 部位 | 確認できた構成 | 現物で確認が残る点 |
|---|---|---|
| 演算・記録 | Raspberry Pi 4B、microSD、Raspberry Pi OS、Python 3。最新セットアップは aarch64 と Python 3.11 以上が前提。`adphone-bridge.service` で起動 | 各個体のメモリ容量、OS、ファーム、SD 型番と寿命。4GB は購入依頼上の容量 |
| スマホ側 | 通常系は React Native / Expo、BLE GATT v2。Web 地図版は対応ブラウザで Web Bluetooth と位置情報を使用。オンラインの Firebase 系は別経路 | スマホのビルド識別、OS・ブラウザ別の対応、権限、バックグラウンド移行、再接続、同時利用台数 |
| Pi とスマホ | Pi 内蔵 BLE、BlueZ、bless、[ブリッジ](../../ble_final_version/adphone_ble_lpwa_bridge.py)。通常の送信箱・受信箱は SQLite | アンテナ周りの減衰、受信・通知の取りこぼし、複数スマホが同一局を使う際の分離 |
| 局間 | LoRa、920 MHz 帯 E220-900T22S(JP) 系。標準側は `/dev/ttyS0`、9600 bps、GPIO14/15、M0/M1 は GPIO5/6 | 評価基板・HAT・配線・モジュール版、AUX 接続、アンテナとケーブル、実レジスタ、連続書込、受信モニターの動作 |
| 電源 | 市販バッテリーなどからの 5 V 運用を想定 | 電池・ケーブルの実際、瞬停、復帰、ピーク電流、温度、RTC や電力計の有無。設計値による稼働時間保証はできない |
| 局の測位 | 現行 [gnss.py](../../lpwa/mesh/gnss.py) が L76K の NMEA を任意で読む。UART5 の例は GPIO12/13、`/dev/ttyAMA5`。空ポートなら使わない | 設置向き、屋内測位、アンテナ、精度、初回測位時間、時刻同期。全局への搭載は未確認 |

### 位置の意味

1. **人が報告する災害地点** は地図版で本人が確認したスマホの測位結果。直近15秒・精度表示30 m以内を要求し、移動で確認をやり直す。Web 試験では架空の座標のみを使った。
2. **局が今測った位置** は通常版で L76K が出した30秒以内の値。**保存した設置位置** は別の種別で `gnss_install.json` から返し得る。移動局で保存値を現在位置として扱わない。
3. [通常版 BLE](../../lpwa/mesh/bleproto.py) に GNSS_REQ と15バイトの GNSS 応答がある。手元のスマホ版 `343205f` に未対応だったため、今回の開発版に局の測位状態と推定送信時間を確認する診断画面を追加した。スマホ測位が失敗したら局の測位で補う [GNSS 計画](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/hardware/productization/gnss_plan.md) は製品全体での実装を確認できていない。地図専用モードは通常版の GNSS 読み出しを開始しない。
4. **シミュレーターの仮想位置** は無線伝搬の計算と事後分析に限定した。実装したルーターは全局の座標、道路網、利用者の人数を参照しない。直近に電波を聞いた局数は人数にも安全判定にも使えない。

[GNSS 計画の11月19日追記](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/hardware/productization/gnss_plan.md#L188-L196)も確認した。初期案の gpsd 経由から、Pi で pyserial を使い GGA / RMC を直接読む形に変更している。スマホの位置を局で補う動作は別のアプリ作業ツリーでの記載。今回調べたアプリの対象版で自動切替まで実装済みとは判定しなかった。測位成功をもってシステムの時計も同期しているとは扱えない。GNSS による chrony 同期は別の課題で、地図の時刻検査には直接影響する。

## 通信経路と互換性

```text
スマホ A ─ BLE ─ Pi A と E220 ─ LoRa ─ 可動中継局 … ─ LoRa ─ Pi B と E220 ─ BLE ─ スマホ B
                         ↑                    ↑
                  局ごとの送信枠       近隣の受信記録から次の局を選ぶ
```

| 項目 | 神谷さんの通常版 | 会話中の地図専用版と今回の試作 |
|---|---|---|
| 局間アドレス | `routed` も `flood` も E220 宛先は原則 `0xFFFF`。v2 の論理宛先を解釈 | `routing=map`。送信ごとに1局を指定。モニター時の `0xFFFF` は受信用の設定。全局宛て送信に切り替える経路は設けていない |
| 経路 | 管理型フラッディング、RSSI による待ち時間・重複抑止。`routed` では未知経路を探索し、既知ならリンクコストから DIRECT、ACK 逆送・NACK・再試行。`flood` は ACK なし | 登録済み受付、近隣で聞いた署名付きの経路情報、単一宛先の要求と応答。未知経路では指定局を試し、再試行まで情報を待つ。局が直接歩いて運ぶこともある |
| 鍵 | 相手の公開鍵は初回固定。個別データは X25519 と AES-GCM。グループは共通鍵と署名 | 信頼できる経路で名簿のハッシュを固定。報告と受領証に署名、局間で区間ごとに暗号化。直接監視できる経路情報は署名付きで公開。登録局は取得した報告を読める |
| 送信者が知る結果 | 個別宛て ACK、全体宛ては中継確認。通常の再送は5分から倍増し上限1時間、保持24時間 | 地図へのコピーと指定受付の署名付き受領を区別。未確認のまま180秒が経過する場合もある。人が読んだことや救助の手配は保証しない |
| 保存 | 通常の `store.db`、鍵・NodeDB、オプションの実験ログ | 報告・経路・保留は RAM。地図投稿は最大15分。新しい永続台帳は送信枠の消費だけを残す。通常の履歴・実験ログ・距離テストと分離 |
| スマホ上の利用 | 通常チャットのバージョンと接続機能の一致が必要 | 局をペアリングし、GPS の使用と投稿をその都度選ぶ。事前保存した OSM XML などに受信した地点を重ねる。公開訓練版は記録済みの再生で独立 |

「個別宛て」と呼ぶ範囲が違う。[通常版の説明](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/README.md#L87-L102) と [地図専用プロトコル](../lpwa-map.md) を参照。BLE はスマホと手元の局を結ぶ。スマホだけで遠くの LoRa 局へ直接参加する機能はない。混在局の相互中継は前提にしない。混在時には同一チャネルの干渉だけが残るおそれがある。

## 専用基板と将来の構成

[リポジトリの部品表](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/hardware/productization/bom.csv)は基板外の既存機材2行と、候補・代替・任意実装を含む28項目。例として E220-900T22S(JP)R2、本体の代わりに評価ボードを使う予備案、L76K、電流・電力測定用 INA226 などがある。全品の同時採用や手配済みを示さない。計画から参照される別管理の原価表・端末 BOM v2 は直接確認できていない。

設計の比較軸は、GPIO を引き出す A、電源・保護・監視まで含める B、省電力マイコン中心の C。B の最小構成を先に評価し、Pi 上の既存ソフトを生かして電力と必要機能を測る方針である。

| 段階 | 計画と判断 | 実装状態 |
|---|---|---|
| IF-Rev.0 | Pi 4B を継続し、専用インターフェース基板を先行させる方針は D-01 で採用。最小限の B 案は入力保護、5 V 供給、電圧・電流計測、温度、RTC とバックアップ、停電検知、E220 接続・電源制御・AUX、LED・ボタン、GNSS 接続口 | 設計案。5 V 直通か DC/DC か、INA226 などの部品、モジュール固定方式、GNSS 実装は現物未確認。最初の基板に独自充電回路、RF 配線、HaLow、UPS は含めない計画 |
| IF-Rev.1 | 保持電源は停止できる時間と電源断試験を見て判断。環境対策を追加、自治体 PoC 10〜30台を想定 | 構想。8・24・72時間は選択肢。継続時間の実測値ではない |
| Pilot・量産候補 | CM4 / SoM キャリア Rev.A や小ロット30〜100台。低消費電力マイコン案は演算・電力の測定後に再検討。HaLow は別の評価系で GPIO5 と競合し得る | 将来案。今回検証した Python、SQLite、BlueZ の結果を MCU に移せるという根拠はない |

採用方針 D-01 に対し、D-02〜07 は検討中。USB-C の5 V系と12 V系の変換、無線モジュール直付けと評価ボード、GNSS 用の口、設計レビュー体制、保持電源、HaLow との同居に推奨案や条件がある。現状の入力方式や実装を推定で確定しない。筐体の防水・耐熱・塩害対策、訓練8時間・災害24時間・避難所72時間のどこを狙うかも未決定。局の位置固定、外部電源、全局の衛星受信を必須とする経路方式は今回の比較から外した。

根拠は [目標構成](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/hardware/productization/target_architecture.md)、[基板計画](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/hardware/productization/pcb_design_plan.md)、[未決事項](https://github.com/kmytomoki/adphone-pi/blob/a527044ea0926c7b8a658d490e6caab4d744b2fa/docs/hardware/productization/open_questions.md)。BOM 原本や実装基板を直接検査したわけではない。

## 無線の制約

[実証用一括設定](../../lpwa/config_code/fleet.ini) は SF9、BW 125 kHz、送信電力欄 13、ch 0、固定モード指定 2、200 B、RSSI 付き、フレーム有効、旧形式へのフォールバックなし。新規作成時のみ R1 有効、R2 無効。[設定例](../../lpwa/config_code/setting.ini.example) は SF7、R1・R2 とも無効。設定ファイルは実レジスタの測定結果ではない。

- [メーカーの固定送信とモニター受信の説明](https://support.dragon-torch.tech/docs/lora/E220_ver.2.0/E220_ver.2.0_4/) に従い、送信先と受信設定を別に確認する。モニター受信は他局宛てのバイト列も取り込む可能性がある。無線の干渉と UART の負荷は残る。
- [旧版データシート](https://dragon-torch.tech/wp-content/uploads/2024/11/DS241011JA_E220-900T22Sv1_Rev2.1.2.pdf#page=21) には固定送信の宛先・チャネル3 B を含む長さや周波数区分による制限がある。[パケット分割に関する説明](https://support.dragon-torch.tech/prducts/rf-modules/e220-900t22s-jp/836/) も参照。今回の地図試作は Python パケットに外枠7 B と固定送信3 B を加え、合計200 Bを超えたら送信しない。32 B 制約となる条件にはこの方式を適用できない。
- 4,096 B/60秒、180秒/時などは比較用のソフトウェア予算。アンテナの組合せ、認証、区分、占有時間、休止、キャリアセンス、EMC を個体・設定別に確認する。[ARIB STD-T108 概要](https://www.arib.or.jp/kikaku/kikaku_tushin/desc/std-t108.html)。この試験結果から法令適合や送信許可の可否は判断しない。
