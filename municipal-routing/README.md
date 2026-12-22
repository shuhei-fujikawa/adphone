# アドフォン　移動する1,000局の通信試験

## スマホで試す

**[広域通信シミュレーションを開く](https://adphone-routing.fujikawashuhei.chatgpt.site/)**　・　[中継の様子を拡大して見る](https://adphone-routing.fujikawashuhei.chatgpt.site/#case=city_local&mode=municipal&post=1&t=8.4823&zoom=1)

チームで同じ場面を見ながら、どの局が報告を受け取ったか、受領通知が送信元まで届いたかを確認できます。URLを知る人は誰でも開けます。ログイン、アプリのインストール、GPS、Bluetoothの許可は不要です。

1. 「通信経路を再生」を押すと、投稿後の動きが始まります。「送信時」「受信時」「通知受信時」が出ている場合は、その時刻に移動できます。
2. 「条件に戻る」で「984局が報告」や「分断と復帰」を選びます。集計の方式を選ぶと、同じ試行での投稿を比べられます。
3. 「この経路のURLをコピー」を押してチームに共有すると、同じ条件・方式・投稿・時刻・拡大状態から開けます。コピーが使えないブラウザでは表示されたURLを長押しします。

最初に開くときと、まだ読み込んでいない条件を選ぶときはインターネット接続が必要です。40条件から選び、計算済みの記録を再生します。任意の局数や移動を指定した再計算にはPython版を使います。

<img src="AdPhone-Municipal-QR.png" alt="アドフォン広域通信シミュレーションを開くQRコード" width="164">

## 同じ場面で見比べる

| 直接開く例 | 見どころ |
| --- | --- |
| [16局で受付、1通目](https://adphone-routing.fujikawashuhei.chatgpt.site/#case=city_local&mode=municipal&post=1&t=8.4823&zoom=1) | #199 から #991 へ。受信は送信の約8.5秒後、通知が戻るのは約504秒後です。 |
| [別の受付を選んだ例](https://adphone-routing.fujikawashuhei.chatgpt.site/#case=city_choice&mode=district7&post=26&t=17.2275&zoom=1) | 26通目の宛先と中継を表示します。「担当局を維持した場合を見る」で宛先を比べられます。 |
| [混雑時に受付を選ぶ](https://adphone-routing.fujikawashuhei.chatgpt.site/#case=city_all_choice&mode=district7) | 984局がそれぞれ1通を送信。受付別の結果を開き、局番号を押して件数を確認できます。 |
| [広域の個別通信で通知が戻らない例](https://adphone-routing.fujikawashuhei.chatgpt.site/#case=area1000&mode=adaptive20&post=2&t=17.8512) | 2通目は本文が約17.9秒で届きますが、10分以内に受領通知が戻りません。 |
| [分断が解除された後に届く例](https://adphone-routing.fujikawashuhei.chatgpt.site/#case=rejoin100&mode=municipal&post=15&t=458.9085) | 15通目は分断中の投稿です。「分断解除時」「受信時」「通知受信時」を比べてください。 |

「到達」は宛先の局の受信箱への記録です。「通知」は送信元へ受領確認が戻ったことです。担当者の既読や安否は確認できません。表示される経路は本文を中継した局を受信後に結んだもので、常時つながる経路を示すものではありません。

## 試験で確認できたこと

40条件・16方式で2,204試行、延べ125,472通を集計しました。画面で再生できる1通ずつの記録は、条件と方式の組み合わせごとに先頭試行を選んだ151試行・延べ13,048通です。

| 1,000局が移動する仮想の市域 | 60秒以内に到達 | 60秒以内に通知 |
| --- | ---: | ---: |
| 100通ずつ8試行、1局で受付 | 99 / 800（12.4%） | 48 / 800（6.0%） |
| 同じ送信者・時刻、16局で分担 | 554 / 800（69.3%） | 370 / 800（46.3%） |
| 16局を登録し、局からの通知で別の受付も選べる | 609 / 800（76.1%） | 407 / 800（50.9%） |
| 984通ずつ4試行、同様に受付を選べる | 1,968 / 3,936（50.0%） | 1,016 / 3,936（25.8%） |

受付の分担や選び方で宛先が変わります。本部への一括転送は含みません。最後の条件で市域全体を移動する送信者に限ると、60秒以内の到達は124 / 784通（15.8%）です。実地の到達率や避難時の安全を保証できる段階にはありません。

[結果と限界](docs/research/municipal_results.md)　・　[集計CSV](docs/research/municipal/summary.csv)　・　[機器の設定と相互登録](docs/municipal_routing.md)　・　[現地試験票](docs/municipal_trial.csv)

## ダウンロードと再現

**[アプリ・Piの変更、試験記録、操作用HTMLの一式（ZIP・約27 MB）](https://github.com/shuhei-fujikawa/adphone/raw/refs/heads/main/downloads/AdPhone-Municipal-Replay.zip)**

ZIPのSHA-256は `63ecbb04e207126550f5b43fa466b9bf6d4a3fa3081f705a20d562687af5480b` です。展開した `municipal-routing` に移動してください。次のコマンドで同梱ファイルを照合できます。通信なしで全条件を操作するには `report/index.html`、訓練画面から試すには `web/index.html` を開きます。

```sh
python -B recheck.py --verify-only
```

再生用の送信記録は、開始・終了（1/100秒）、局番号、受領通知フラグの4つの整数です。[照合処理](site/public_report.py) は、全785,544件を元の試験記録と比べます。

個々の試験記録をもう一度集計するには、Python 3.12の仮想環境で次を実行します。出力先はまだ存在しないフォルダーを指定します。

```sh
python -m pip install -r requirements.txt
python -B recheck.py --out ../trial-recheck
```

## スマホ配信用のページを再生成する

展開した `municipal-routing` の中で、次を実行します。標準ライブラリだけで、公開版と同じ40条件の配信用ファイルを生成できます。

```sh
python -B site/build.py report/index.html ../adphone-site
python -m http.server 4191 --bind 127.0.0.1 --directory ../adphone-site
```

[同じPCのブラウザで確認する](http://127.0.0.1:4191/)。公開用のファイルは `index.html` と `cases/` の39ファイルです。先頭の条件はHTMLに含みます。圏外で全条件を試す場合は、展開済みの `report/index.html` を使います。

## 開発者向け

- [試験したアプリのブランチ](https://github.com/shuhei-fujikawa/adphone/tree/codex/municipal-routing)に、局一覧・個別報告・訓練画面からの再生を反映しました。[Web版の開発手順](../docs/recovery.md)を参照してください。
- このフォルダーの [lpwa](lpwa/) は再計算用のPythonコードです。[方式の設定](lpwa/sim/municipal.py)、[試行の構成](lpwa/sim/municipal_suite.py)、[Web表示用の生成処理](site/build.py) を確認できます。試験の入力記録と `recheck.py` はZIPに収録しています。
- 実機向けの変更とテストは [Pi用の累積パッチ](changes/adphone-pi-from-main.patch) に含みます。[Pi側の基準コミット](https://github.com/kmytomoki/adphone-pi/commit/a527044ea0926c7b8a658d490e6caab4d744b2fa) から作業用ブランチを作り、Pi側リポジトリで適用します。以前の変更を含むため、ZIP内の別のPi用パッチと重ねて適用しないでください。
- 実機の鍵や利用者の位置情報は配布物に含めていません。通信の試験設定は既定で無効です。合流や分断を含む実地での確認が必要です。
