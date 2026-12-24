# アドフォン（adphone）

## 移動する1万局のLPWA通信を検証しました

**[試験報告書を読む](adphone-pi/docs/field-study/README.md)**　[動作確認用の一式をダウンロード（ZIP、約7.5 MB）](https://raw.githubusercontent.com/shuhei-fujikawa/adphone/refs/heads/main/downloads/AdPhone-Field-Study-Local.zip)　[SHA-256](downloads/AdPhone-Field-Study-Local.zip.sha256)

ZIPはすべて展開し、**`START.html`** をブラウザで開いてください。「条件を変えて比較する」で局数や移動範囲を選び、到達・受領・通信量を比較できます。「地図と連絡を試す」では架空の訓練を操作できます。閲覧にはGitHubへのログインや無線機は不要です。GitHub上でHTMLを開くとソースが表示されます。

[製品構成と計画](adphone-pi/docs/field-study/system.md)　[中継方式と互換性](adphone-pi/docs/field-study/protocol.md)　[試験条件](adphone-pi/docs/field-study/methods.md)　[試験結果の集計表](adphone-pi/docs/field-study/results/summary.csv)　[次の実機評価](adphone-pi/docs/field-study/evaluation.md)　[コードと再実行手順](adphone-pi/README.md)

試験記録とZIPは2026年12月23日（UTC）のローカル検証時点のものです。その後、この個人フォークで共有しました。ZIPには比較用ソース、変更差分、試行記録と訓練画面を含みます。アプリ全体のソースはこのリポジトリにあります。既存の訓練サイトは以前の版です。

固定中継局がなく、受付も利用者も歩いているとき、災害報告はどこまで届くかを調べました。スマホと手元のアドフォンはBLE、アドフォン同士はLoRaのLPWAでつなぎます。中継局の位置を利用者が指定する必要はありません。事前登録した局の名簿と手元の機材が必要です。

**結果を左右したのは、利用者と受付の移動範囲です。** 地区内を中心に移動する条件では、受付優先の方式で送信回数が31.2%減り、指定した受付への到達率が68.6%から75.4%に上がりました。全員が全域を自由に歩く条件では、同じ方式で元の担当へ届いたのは3,000件中13件でした。

| 移動・方式 | 180秒以内に受付へ到達 | 送信者が受領を確認 |
|---|---:|---:|
| 地区内中心・従来の地図方式 | 2,057件 | 1,673件 |
| 地区内中心・受付優先 | 2,262件 | 2,062件 |
| 全域自由・受付優先 | 13件 | 9件 |
| 全域自由・代替受付を許可 | 2,012件 | 1,707件 |

仮想1万局、受付625局、SF9、帯域幅125 kHz、仮の基準距離200 m。各行は3試行計3,000件。代替を許可する試験では、元の経路が不明なときに別の受付の提案を全員が承認すると仮定しました。到達2,012件のうち2,003件は変更先です。人が読んだことや、元の受付への引き継ぎは確認できません。

- **今回の変更**　地図専用の単一宛先中継、経路変更時の一時保留、再送の分散、再起動後の送信枠復元、名簿検査、局の測位状態と送信停止の表示を追加しました。
- **試験範囲**　開発PC上でPi側703件、アプリ側162件が合格。実機での電波、連続運転、測位精度、複数スマホとの同時接続は未検証です。全員への即時配信や避難経路の安全は保証できません。
- **このリポジトリの使い方**　ルートにアプリ、[adphone-pi](adphone-pi/) に神谷さんの公開版からの変更を収録しています。1万局の比較はPC上で再現できます。既存の訓練サイト、チーム側のリポジトリ、実機の構成は更新していません。

## スマホで確認できること

災害時の連絡と避難を支援する試作アプリです。**通信・避難マップ**は、スマホやPCのブラウザで試せます。アドフォンの設置場所を知らなくても、災害の種類に合う避難先と、そこまでの徒歩道にある最近の通信記録を一緒に確認できます。

> **安全を最優先にしてください。** 訓練の通信状況と通行止めは仮のデータです。実利用画面でも、被害の全容、道路の安全、施設の開設、通信の復旧は確認できません。避難を遅らせず、自治体や現地の指示に従ってください。

通常の BLE v2 接続先が対応していれば、ADREN 連携画面で局の測位状態と推定送信時間を照会できます。保存した設置位置は移動中の現在地として表示しません。局間の通信経路、受領、通信復旧や避難路の安全を判定する機能はありません。スマホと実機の組み合わせは未検証です。

防災マップの開発版では、受信した投稿の宛先と、送信者に返信が届いたかどうかを区別します。手元の局から送信時間の記録障害が認証付きで通知されると、送信を止めた旨を表示して投稿操作を閉じます。手元の記録の読み直しや GPS の停止は引き続きできます。

以下の訓練画面では、架空の報告や移動を使います。今回の1万局の結果は、上の比較表とPi側の手順をご覧ください。

## LPWAで災害情報を受け取る防災マップ

**[スマホで送受信を試す](https://adphone-routing.fujikawashuhei.chatgpt.site/lpwa/)**　[使い方と試験手順](docs/lpwa.md)　[通信試験のCSV](assets/recovery/lpwa-results.csv)　[通信量のCSV](assets/recovery/lpwa-capacity.csv)

「訓練で送信」を押すと、中継局が移動した場合の送り直し、受付局の地図に地点が現れる時刻、送信者に受領証が戻る時刻を順に確認できます。「保存した地図で訓練する」から自分のOSMファイルを開き、仮の報告地点を選べます。登録や無線機は不要です。

[地図に表示・受領証なし](https://adphone-routing.fujikawashuhei.chatgpt.site/lpwa/#radio?scene=noack) は、分断のあとに受付局が差分を取得し、送信者は受領を確認できない場合です。「局3に表示」と「局1に返事」の違いを試せます。

[大規模試験](https://adphone-routing.fujikawashuhei.chatgpt.site/lpwa/#scale)では4,096局の自由移動、地区ごとに歩く担当局、同じ1件の共有を比較できます。送信量の上限は1局ごとに設定します。市域全体を移動する人の到達率、宛先変更数、最後まで受信できなかった局数も確認できます。

スマホから [同じ1件が届くまでの時間](https://adphone-routing.fujikawashuhei.chatgpt.site/lpwa/#scale?case=notice4096&total=1)、[宛先を変えない1,000局の試験](https://adphone-routing.fujikawashuhei.chatgpt.site/lpwa/#scale?case=free1000&radio=7-500&compare=fixed&total=1)、[地区ごとの移動受付](https://adphone-routing.fujikawashuhei.chatgpt.site/lpwa/#scale?case=wards4096&total=1) を直接開けます。「この条件のURLをコピー」で同じ条件をチームと共有できます。

実機試験のWeb版は「防災」タブで使います。スマホと手元のアドフォンをBLEで接続し、アドフォン間はLoRa LPWAで次の1局を指定して中継します。送る前に災害の種類、時刻、現在地、受付局を確認します。受信した地点は同梱地図か、端末に保存したOpenStreetMapの道路に重なります。新しい通信には専用のPi設定 `routing=map`、事前配布の名簿、専用カードが必要です。実電波での検証は未完了です。

## GPSで共有した局を、避難経路の上で見つける

**[スマホで訓練を開く](https://adphone-routing.fujikawashuhei.chatgpt.site/gps/)**　登録不要の仮想実験です。「共有あり」で50 mずつ3回進み「通信を試す」を押します。「局が移動」「中継が途絶」でも同じ場所で試し、「局の位置を表示」で答え合わせできます。実際のGPS、カメラ、無線は使用しません。

実機用のWeb版とExpo版は、Bluetoothで接続したときの**スマホの位置**を使います。局本体の正確な座標は分かりません。共有する人が確認した場合に、約100 m四方の観測区画を1回だけ送ります。

1. 受け取る側は「実際に使う」でGPSを許可するか、地図で出発点を選び、災害の種類を指定します。
2. 局の記録は接続中の機器を通じて受け取れます。局と接続できないときは「周囲」で、信頼できる人から局のQRを読み取るか、コードを入力できます。
3. 避難経路と重なる新しい区画だけを紫で縁取ります。古い記録、通行止めと重なる区画、到着までに古くなる見込みの記録は案内しません。記録の有無で避難先や道は変えません。
4. 共有する側は「通信」で近くの機器と接続し、GPSを有効にして「周囲」の「局の区画を共有」または「手渡し用の局コードを作る」を使います。

**初めて訪れた場所で、無線の記録も手渡しの情報もなければ、遠くの局の位置を特定できません。** 接続記録から現在の到達を断定することもできません。[GPS共有の操作方法と試験結果](docs/station-guidance.md)・[従来の通信マップの使い方](docs/recovery.md)

## 本部や担当局に個別で報告する

「実際に使う」→「通信」から対応するアドフォンにBluetoothで接続します。「個別通信」で局名か局番号を選びます。局や中継機の位置を入力する必要はありません。Pi側で通信相手をあらかじめ相互登録しておくと、最近の受信がない局も選べます。

- **応答を確認**で短い確認を送ります。電波を受信しただけの局や、登録しただけの局は「応答あり」になりません。
- **局へ報告**では宛先を選び、「無事です」「避難中です」「到着しました」のいずれかを選んで送信を確認します。報告にはGPS座標と氏名を含めません。宛先の局に接続した複数のスマホで見える場合があります。
- 相手局から受領通知が戻っても、担当者が読んだかは分かりません。通知がなくても届いている場合があります。報告は全体連絡へ自動で切り替わりません。

試験用の市街地ルーティングと大規模な局一覧は、対応するPi側の実装と組み合わせます。訓練画面で無線送信は行いません。[操作手順と互換性](docs/recovery.md#個別報告と局一覧)を確認してください。

## 前回の1,000局版をスマホで試す

**[通信シミュレーションを開く](https://adphone-routing.fujikawashuhei.chatgpt.site/)**　・　[1通が届くまでの経路を見る](https://adphone-routing.fujikawashuhei.chatgpt.site/#case=city_local&mode=municipal&post=1&t=8.4823&zoom=1)

ログインやインストールは不要です。URLを知る人は誰でも開けます。スマホで「通信経路を再生」を押すと、仮想の市域で1,000局が移動する様子と、送信元から宛先までの中継を確認できます。位置情報やBluetoothは使いません。

- **比べる**　「1局で受付」「16局で受付」「984局が報告」を切り替えると、宛先に届いた通数と、受領通知が戻った通数を比べられます。
- **共有する**　「この経路のURLをコピー」で、選んだ方式・投稿・再生時刻・拡大状態をチームに共有できます。

<a href="https://adphone-routing.fujikawashuhei.chatgpt.site/"><img src="municipal-routing/AdPhone-Municipal-QR.png" alt="スマホで通信シミュレーションを開くQRコード" width="152"></a>

[40条件の操作ガイド・再現手順](municipal-routing/)　・　[試験結果と課題](municipal-routing/docs/research/municipal_results.md)　・　[実験一式をダウンロード（ZIP・約27 MB）](https://github.com/shuhei-fujikawa/adphone/raw/refs/heads/main/downloads/AdPhone-Municipal-Replay.zip)

公開画面では事前に計算した試行を再生します。実際の電波状況や避難経路は表示しません。圏外で使う場合は、事前にZIPを展開して `municipal-routing/report/index.html` を開いてください。

## 以前の通信・避難マップをダウンロード

こちらは通信シミュレーションを追加する前の地図版です。

**[アドフォン Web版一式をダウンロード（ZIP・約1.5 MB）](https://github.com/shuhei-fujikawa/adphone/raw/refs/heads/main/downloads/AdPhone-Web.zip)**

PCではZIPを展開し、`web/index.html` をブラウザで開きます。初回は訓練モードです。「100 m 進む」を3回押し、「通信」から応答を試せます。スマホ向けに配信する場合は、展開した `web/` 内の5ファイルを同じHTTPSディレクトリに置いてください。

以前の配布用ZIPには地図、操作ガイド、ファイル照合用のハッシュを含めています。[地図版の開発ブランチ](https://github.com/shuhei-fujikawa/adphone/tree/codex/recovery-map) と [試験方法・収録範囲](https://github.com/shuhei-fujikawa/adphone/blob/codex/recovery-map/docs/recovery.md) も確認できます。

## Web版を動かす

Node.js 22.12以降とnpmを用意し、このリポジトリのルートで実行します。Web版の起動にAndroid SDK、Firebaseの設定、アドフォンの実機は不要です。

```sh
npm ci
npm run web
```

同じPCで [通信・避難マップを開く](http://127.0.0.1:4188/) と、名護市の訓練コースが始まります。`npm run web` は起動時にビルドします。コードを変えたら再起動してください。

| 試す操作 | 確認できること |
|---|---|
| 「通行止め」→「規制解除」 | 収録道の候補が約370 mから約590 mに変わり、解除で戻る |
| 「100 m 進む」を3回 →「通信」→「相手局の応答を試す」 | 途絶から受信、個別の応答までの違いを体験できる |
| 「道順の目安を見る」または「周囲」 | 道の方角、通信記録のある区間、共有された区画と時間を確認できる |
| 「実際に使う」→「GPSを使う」または「地図で指定」→ 災害の種類 | 訓練データが消え、位置と災害の種類に合う指定緊急避難場所を検索する |

<img src="docs/recovery-phone.png" alt="訓練画面。斜線の途絶区画から青い徒歩道が延び、避難先の旗と経路上の通信記録が見える" width="340">

### 大規模通信の試験を再生する

[訓練版の作り方](docs/recovery.md#訓練で中継の記録を再生する)に沿って、Pi側のシミュレーション結果を組み込めます。訓練の「通信」→「通信経路を再生する」から、移動中の中継や分断後の再送、受領通知が途絶える様子を確認できます。通常版には試験記録を含めません。

### スマホで開く・圏外に備える

```sh
npm run recovery:build
```

- スマホには `dist/recovery/` の5ファイルを同じ階層に置いたHTTPSサイトのURLを渡します。`/#live` で実利用画面から始められます。サブディレクトリ配信にも対応しています。ローカル開発用の `127.0.0.1` はそのPC専用です。
- 通信できるうちに実利用画面の「通信」で地図の保存状態を確認し、機内モードでも再表示できるか試します。単体の `dist/recovery/index.html` をPCに保存して直接開くこともできます。
- Web Bluetoothの利用には対応ブラウザ、権限、対応するPiが必要です。使えない環境でも、手動の出発点指定、地図、訓練、受け取ったエリアコードの読み込みができます。
- **名護市の津波向け一覧と照合した99地点**を収録しました。5種類の災害ごとの指定は[国土地理院の登録情報](https://www.gsi.go.jp/bousaichiri/hinanbasho.html)に基づきます。渋谷周辺にも道路の一部を収録していますが、避難経路の案内対象外です。最新の指定は[名護市の案内](https://www.city.nago.okinawa.jp/kurashi/2018071900677/)で確認してください。

詳しい使い方、通信表示の意味、プライバシー、制約、地図データの出典、試験手順は [通信・避難マップのガイド](docs/recovery.md) にまとめています。

## スマホアプリと中継局

Expo版ではホームまたは地図から「通信・避難マップ」を開けます。スマホはBluetooth Low Energy（BLE）で手元のRaspberry Piに接続し、拠点間をLPWA（LoRa）で中継します。単独のWeb版はこのマップに機能を絞っています。以下のFirebase、SQLite、投稿、管理画面などはExpo版の構成です。

- [プロジェクトの公式サイト](https://adphone-lp.vercel.app)
- [Raspberry Pi側のBLE・LPWAブリッジとシミュレーター](https://github.com/kmytomoki/adphone-pi)

---

## 解決したい課題

災害時、まさに情報が必要な瞬間に基地局は落ちる。だが代替となる無線（LPWA / LoRa）は
**帯域が極端に細く、電波法で送信時間も制限される。** 通常のアプリのように JSON を投げる設計は成立しない。

この制約が、このアプリの設計判断のほぼすべてを決めている。

---

## 設計上の中心的な判断

### 1. 災害報告を 19 バイト固定長バイナリに圧縮する

同じ内容を JSON で送れば数百バイトになる。`trustmap-scoring/src/utils/codec.ts` では
1 件の災害報告を次のレイアウトに詰めている。

```
┌──────┬─────┬──────────┬─────┬─────────┬──────────┬──────────┬──────────┐
│  id  │ cat │ severity │ iss │   lat   │   lng    │   time   │  note    │
│  4B  │ 1B  │   1B     │ 1B  │   4B    │   4B     │   4B     │ 0〜32B   │
└──────┴─────┴──────────┴─────┴─────────┴──────────┴──────────┴──────────┘
                                                       固定部 = 19 バイト
```

- 緯度経度は `float32`（約 1m 精度）に落として 4 バイトずつに収める
- 災害カテゴリ（浸水 / 火災 / 道路封鎖 / 建物倒壊 / 津波 / 土砂崩れ / ガス漏れ / 危険 / 負傷者）は 1 バイトの列挙値
- 自由記述は 32 バイトで打ち切る。帯域制約を型と定数で明示している

### 2. 決定論的パケット ID で、メッシュのエコーバックを弾く

メッシュ網では自分の送った報告が他ノード経由で返ってくる。`lib/postToPacket.ts` は
`timestamp` + 災害種別 + 小数第 4 位に丸めた座標から ID を生成するため、
**ローカル投稿と、BLE 経由で受信した同一報告が必ず同じ ID になる。**
これにより重複排除が経路によらず機能する。

### 3. 信頼度スコアリングをアプリから独立させる

誰でも投稿できる以上、誤報・悪意ある投稿をどう扱うかが地図の価値を決める。
`trustmap-scoring/` を UI に依存しない独立パッケージとして切り出し、単体でテストしている。

| モジュール | 責務 |
|---|---|
| `clusterEngine.ts` | 近接した同カテゴリの報告を 1 つの事象にまとめる |
| `outlier.ts` | クラスタから外れた報告を除外する |
| `decay.ts` | 時間経過でスコアを減衰させる（古い情報を自動的に薄くする） |
| `scoreEngine.ts` | 発信者重み × 時間減衰 の総和でクラスタを採点し、3 段階の星に変換 |
| `codec.ts` | 19 バイトのエンコード / デコード |
| `receiveHandler.ts` | 署名検証 → 重複排除 → 保存 |

発信者重みは、自治体などの公式発信を 5.0 固定、一般ユーザーは信頼度スコア（0〜100）に応じて
0.5〜2.0 でスケールする。**1 人の投稿では星は上がらず、複数人の観測が重なって初めて信頼される**設計。

### 4. オンライン / オフラインの二層構成

| 状態 | チャット・投稿 | 認証 | 地図・防災データ |
|---|---|---|---|
| オンライン | Firebase Firestore（リアルタイム同期） | Firebase Auth | GeoJSON + オンライン地図 |
| オフライン | Expo SQLite、手元の局とのBLE接続、局間のLPWA通信 | `lib/offlineAuth.ts` | 同梱 SQLite (`bousai.db`) と GeoJSON |

信頼度スコアも同様に二層で、オフライン時は SQLite のキャッシュ、復帰時に Firestore へ同期する（`lib/userTrust.ts`）。

---

## 主な機能

| 画面 | 内容 |
|---|---|
| 通信・避難マップ (`app/recovery.tsx` と `recovery/`) | 通信の確認、近くのエリア共有、災害別の指定緊急避難場所、徒歩道、訓練 |
| ホーム (`app/index.tsx`) | 現在の接続状態、緊急情報 |
| 地図 (`app/map/`) | 避難所・道路の表示、Turf.js + geojson-path-finder による経路探索、オフライン対応 |
| チャット (`app/chat/`) | Firestore リアルタイム / BLE 経由の地域チャット |
| 災害報告 | カメラ撮影 + 位置情報から報告を作成し、パケット化して送信 |
| 防災 (`app/disaster/`) | チェックリスト、緊急連絡先、防災マニュアル |
| AI (`app/ai/`) | 災害アシスタント |
| 管理画面 (`app/admin/`) | 報告一覧、ユーザー管理、全体マップ |
| 設定 (`app/settings/`) | プロフィール、アドフォン端末の接続設定 |

---

## アーキテクチャ

```
   スマートフォン                Raspberry Pi              遠隔拠点
  ┌──────────────┐            ┌──────────────┐          ┌──────────┐
  │  Expo App    │◀── BLE ───▶│ BLE GATT     │◀ LoRa ──▶│  Pi      │
  │  (Central)   │   GATT     │ (Peripheral) │  LPWA    │ (Relay)  │
  └──────┬───────┘            └──────────────┘          └──────────┘
         │
         ├── オンライン時 ──▶ Firebase (Auth / Firestore)
         └── オフライン時 ──▶ Expo SQLite (bousai.db)
```

### BLE GATT の定義

Web版とExpo版は `lib/bleProtocol.ts` のUUIDとBLE v2のフレーム処理を共用する。Pi側の定義と一致させる。

| Characteristic | UUID | 方向 |
|---|---|---|
| Service | `ad000001-ad00-ad00-ad00-ad0000000001` | — |
| TX (Write) | `ad000001-ad00-ad00-ad00-ad0000000002` | App → Pi |
| RX (Notify) | `ad000001-ad00-ad00-ad00-ad0000000003` | Pi → App |
| META (Notify) | `ad000001-ad00-ad00-ad00-ad0000000004` | Pi → 全クライアント（接続数の通知） |

---

## 技術スタック

| 領域 | 採用 | 選定理由 |
|---|---|---|
| フレームワーク | Expo SDK 53 / React Native 0.79 / React 19 | iOS・Android 両対応。ネイティブ BLE モジュールを使うため dev client（bare 寄り）構成 |
| 言語 | TypeScript 5.8 | パケット仕様を型で表現し、エンコード時のミスをコンパイル時に落とす |
| ルーティング | Expo Router v5 | ファイルベース |
| BLE | react-native-ble-plx / Web Bluetooth | Android 12+ の権限モデルに対応が必要 |
| 地図 | react-native-maps / Turf.js / geojson-path-finder | 経路探索をクライアント側で完結させ、オフラインでも動かすため |
| オンライン | Firebase 12（Auth / Firestore） | リアルタイム同期を自前で作らない |
| オフライン | Expo SQLite | 防災データを同梱し、通信ゼロで引けるようにする |
| 状態管理 | React Context のみ | 画面間で共有する状態が限定的なため、Redux 等は採用していない |

---

## Expo版のセットアップ

Android Studio または Xcode を用意する。Expo Go では BLE が動かないため dev client が必要。

```bash
npm ci

npm start          # 開発サーバー（dev client）
npm run android    # Android 実機・エミュレータ
npm run ios        # iOS
npm run lint       # ESLint
```

### Firebase

`.firebaserc` / `firebase.json` / `firestore.rules` / `firestore.indexes.json` はこのディレクトリ直下。
セキュリティルールを変更したら反映が必要。

```bash
firebase deploy --only firestore:rules
```

### WSL + Docker で開発する場合

`.env` に Expo dev server の IP を設定する。

```
HOST_IP_ADDRESS=xxx.xxx.x.x
```

`/mnt/c` 配下では inotify のファイル監視が取りこぼすため、fast refresh が効かないことがある。

### ビルド（EAS）

```bash
eas build --platform android
eas build --platform ios
```

---

## ディレクトリ構成

```
recovery/               # 通信・避難マップ、徒歩道の探索、Web Bluetooth、訓練
scripts/                # Web版のビルド、データ整形、ブラウザ・Pi連携テスト
docs/recovery.md        # マップの使い方、制約、出典
app/                    # 画面（Expo Router のファイルベースルーティング）
components/             # 共通 UI コンポーネント
contexts/               # BLE / 通知 / 災害報告 / UI のグローバル状態
hooks/                  # useBleConnected など
lib/
  ble2.ts               # ネイティブ BLE 操作
  bleProtocol.ts        # Web版と共通の UUID・フレーム定義
  postToPacket.ts       # 投稿 → RawPacket 変換・決定論的 ID 生成
  userTrust.ts          # 信頼度スコア（SQLite / Firestore 二層）
  trustFeedSync.ts      # オフライン→オンライン復帰時の同期
  db.ts / firebase.ts / auth.ts / offlineAuth.ts
trustmap-scoring/       # 信頼度スコアリング（独立パッケージ・テストあり）
  src/services/         # クラスタリング / 外れ値除去 / 採点 / 受信処理
  src/utils/codec.ts    # 19 バイトパケットのエンコード・デコード
  tests/                # vitest（8 ファイル）
constants/              # Colors.ts / Design.ts（デザイントークン）
assets/
  database/bousai.db    # 防災データ（SQLite）
  roads_all.json        # 既存の道路データ
  recovery/             # 災害別の指定緊急避難場所、簡略背景地図
```

---

## テスト

リポジトリのルートで実行する。ブラウザ試験にはインストール済みのChromeかEdgeを使用する。

```sh
npm run typecheck
npm test
npm run recovery:check
```

Pi側のシミュレーターを用意すると、別々のブラウザ画面から2ホップでの応答、エリア共有、中継局の停止と復旧も試せる。[試験の準備と再現方法](docs/recovery.md#試験と再現方法)を参照。

---

## 設計方針：アクセシビリティ

災害時に高齢者から子どもまでが使うことを前提に、`constants/Design.ts` にトークンを定義している。

- 本文フォント 16px 以上、タイトル 20px 以上
- 落ち着いたブルー基調に、安全（緑）・危険（赤）を明確に分離
- スペーシングは 8px ベース、ボーダー半径 12〜24px

---

## 実機試験に向けて

BLE v2の送受信と配送状態の表示を実装している。シミュレーター上での確認と現地での到達確認は分けて扱う。電波の届き方、実機の互換性、経路の通行可否については、[実地試験のチェック項目](docs/recovery.md#現地で確認すること)を参照。
