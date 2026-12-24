import React, { useState } from "react";
import { Text, TextInput, View } from "react-native";
import { Bluetooth, CheckCircle2, CircleHelp, MessageCircle, RadioTower, RefreshCw, Send, Users, Wifi } from "lucide-react-native";
import { DETAILS, findTargets, probeTargets, recentStation, type Contact, type Internet } from "./contact";
import { MESSAGES, type Field, type Action, type PlatformFeed } from "./field";
import { ageLabel } from "./geo";
import { filterReports, INBOX_LIMIT, type StationReport } from "./report";
import { Button, C, Notice, s } from "./ui";

function Row({ title, value, icon: Icon }: {title: string; value: string; icon: typeof Wifi}) {
  return <View style={s.row}><Icon color={C.muted} size={18} />
    <Text style={[s.body,s.fill]}>{title}</Text>
    <Text style={[s.title, { fontSize: 14, flexShrink: 1 }]}>{value}</Text>
  </View>;
}

const STATE = {
  sending: "局に送信中", queued: "局が受付", sent: "局が送信・到達未確認",
  relayed: "中継あり・宛先の到達は未確認", delivered: "相手局が受領・既読は不明",
  waiting: "到達未確認・局で再送待ち", failed: "送れませんでした",
};
export function ReceiptStatus({ field, now }: { field: Field; now: number }) {
  const r = field.receipt;
  if (!r && !field.error) return null;
  const status = r && r.session === field.radio.session ? field.radio.deliveries[r.key]?.state : undefined;
  const action = r?.action === "station" ? "局の区画共有" :
    r?.action === "share" ? "エリア共有" : r?.action === "message" ? "全体連絡" :
    (r?.action === "report" ? "個別報告" : "個別確認") + (r?.to != null ? "　#" + r.to : "");
  const waiting = r && now-r.at > 60_000 && (!status || ["sending","queued","sent"].includes(status));
  return <Notice icon={status === "delivered" ? CheckCircle2 : CircleHelp}
    tone={field.error || status === "failed" ? "warning" : status === "delivered" ? "good" : "muted"}>
    {field.error || (action + "　" + (waiting ? "応答を確認できません" : status ? STATE[status] : "送信結果は未確認")
      + (r ? "（" + ageLabel(r.at,now) + "）" : ""))}
  </Notice>;
}

function StationInbox({ rows, now }: { rows: StationReport[]; now: number }) {
  const [count, setCount] = useState(5);
  const [editing, setEditing] = useState(false);
  const [source, setSource] = useState("");
  const [status, setStatus] = useState("");
  React.useEffect(() => {
    if (rows.length === 0) {
      setEditing(false); setSource(""); setStatus(""); setCount(5);
    }
  }, [rows.length]);
  if (!rows.length) return null;
  const visible = editing ? filterReports(rows, source, status) : rows;
  return <View style={s.border}>
    <Text style={s.title}>この局への個別報告　{rows.length}件</Text>
    <Text style={s.caption}>直近10分に送信　{new Set(rows.map(m => m.src)).size}局から受信。時刻は送信側の時計に基づきます。</Text>
    {rows.length === INBOX_LIMIT && <Text style={s.caption}>新しい順に最大{INBOX_LIMIT}件を表示しています。</Text>}
    <Button small tone="outline" label={editing ? "絞り込みを解除" : "報告を絞り込む"} onPress={() => {
      setSource(""); setStatus(""); setCount(5); setEditing(!editing);
    }} />
    {editing && <View style={s.group}>
      <TextInput style={[s.border,s.body]} accessibilityLabel="報告の送信元局番号"
        keyboardType="number-pad" autoCorrect={false} maxLength={8} value={source}
        placeholder="送信元の局番号（完全一致）"
        onChangeText={value=>{setCount(5); setSource(value);}} />
      <View style={{flexDirection:"row", flexWrap:"wrap", gap:6}}>
        {["", ...MESSAGES].map(name=><Button key={name || "all"} small grow selected={status === name}
          tone={status === name ? "solid" : "outline"}
          label={name ? "「" + name + "」" : "すべての報告"} onPress={()=>{setCount(5); setStatus(name);}} />)}
      </View>
      <Text accessibilityLiveRegion="polite" style={s.caption}>
        {visible.length ? "該当する報告　" + visible.length + "件" : "条件に合う報告はありません。"}
      </Text>
    </View>}
    {visible.slice(0,count).map(m => <View key={[m.src,m.nonce,m.at].join("-")} style={s.row}>
      <Text style={[s.body,s.fill]}>#{m.src}　{m.text}</Text><Text style={s.caption}>{ageLabel(m.at,now)}</Text>
    </View>)}
    {visible.length > count && <Button small tone="soft" label={"前の報告を表示（残り" + (visible.length-count) + "件）"}
      onPress={() => setCount(n => n + 10)} />}
    {count > 5 && <Button small tone="outline" label="報告を折りたたむ" onPress={() => setCount(5)} />}
  </View>;
}

type Props = {
  field: Field; now: number; internet: Internet; condition: Contact; training: boolean;
  onTest(): void; onChat?: () => void; onStudy?: () => void; showGuide(): void; showMap(): void;
  checkWeb?: PlatformFeed["checkWeb"]; cache?: PlatformFeed["cache"];
};
export function ConnectionPanel({ field, now, internet, condition, training, onTest, onChat, onStudy, showGuide, showMap, checkWeb, cache }: Props) {
  const { radio: r, peers } = field;
  const { gateway: pi, connection } = r;
  const [confirm, ask] = useState<{ action: Action; value: number | string; session: number; to?: number } | null>(null);
  const [report, setReport] = useState(false);
  const [notice, tell] = useState("");
  const [checking, checkingNow] = useState(false);
  const [failed, unknown] = useState(false);
  const online = training ? condition === "heard" || condition === "ack" : peers.online;
  const busy = field.busy || field.sendWait > 0;
  const [query, setQuery] = useState("");
  const [show, setShow] = useState(4);
  const targets = training ? [] : probeTargets(r, now);
  const announcement = training ? null : recentStation(r, now);
  const matches = findTargets(targets, query);
  const missing = (pi?.contact_stations || []).filter(a => !targets.some(p => p.addr === a));
  React.useEffect(() => { setQuery(""); setShow(4); setReport(false); ask(null); }, [r.session, pi?.addr]);
  const ok = (fn: () => Promise<void>) => {
    tell("");
    fn().catch(() => tell("Bluetoothの設定を確認してください。"));
  };
  const yes = () => {
    if (confirm && confirm.session === r.session) void field.send(confirm.action, confirm.value, confirm.to);
    ask(null);
  };
  const names = { connected: online ? "局と接続中" : "局の情報を待機", connecting: "接続中", scanning: "検索中", disconnected: "未接続" };
  const meta = training ? (online ? 2 : null) : peers.otherPhones;
  return <View style={s.stack}>
    <Text style={s.body}>{DETAILS[condition]}</Text>
    <View style={[s.border, {gap:12}]}>
      <Row icon={Wifi} title="インターネット" value={internet === "up" ? "接続あり" : internet === "down" ? "圏外" : "未確認"} />
      <Row icon={Bluetooth} title="アドフォン" value={training ? online ? "局と接続中" : "未接続" : names[connection]} />
      <Row icon={Users} title="同じ局のほかのスマホ" value={meta == null ? "不明" : meta+" 台"} />
      <Row icon={RadioTower} title="直接受信した他局" value={training ? online ? "1 局" : "未確認" :
        !online || !r.sampledAt || now - r.sampledAt > 45_000 ? "未確認" : peers.direct + " 局"} />
      {online && <Text style={s.caption}>電波の受信は直近2分が対象です。スマホの台数は人の数や安全を示しません。</Text>}
    </View>
    {training ? <>
      {online ? <Button label="相手局の応答を試す" icon={RadioTower} onPress={onTest} /> :
        <Button label="避難経路を確認" onPress={showGuide} />}
      <Notice>訓練中のため、接続・送信はすべて仮の動作です。</Notice>
      {onStudy && <View style={s.border}>
        <Text style={s.title}>広域通信のシミュレーション</Text>
        <Text style={s.caption}>仮想の局が移動する中で、本文と受領通知がどう届くかを再生します。</Text>
        <Button tone="outline" icon={RadioTower} label="通信経路を再生する" onPress={onStudy} />
      </View>}
    </> : <>
      {!!(r.fault || notice) && <Notice tone="warning">{r.fault || notice}</Notice>}
      {checkWeb && <View style={s.group}>
        <Button tone="outline" label={checking ? "確認中…" : "ネット接続を確かめる"} icon={Wifi}
          disabled={checking} onPress={async () => {
            checkingNow(true);
            try { unknown(!await checkWeb()); } finally { checkingNow(false); }
          }} />
        <Text style={s.caption}>{failed ? "配布サイトからの応答を確認できません。ほかの通信が可能な場合もあります。" :
          "この配布サイトとの通信を試します。位置情報は送りません。結果は20秒間表示します。"}</Text>
      </View>}
      {connection === "disconnected" && <Button label="近くのアドフォンを探す" icon={Bluetooth} onPress={() => ok(r.scan)} />}
      {connection === "scanning" && <Notice icon={Bluetooth}>近くの局を検索中です。表示された接続先を確認してください。</Notice>}
      {connection === "connecting" && <Notice>アドフォンに接続しています。</Notice>}
      {(connection === "scanning" || connection === "disconnected") && r.devices.map(d =>
        <Button key={d.id} tone="outline" label={(d.name || "アドフォン") + " に接続"} onPress={() => ok(() => r.connect(d.id))} />)}
      {connection === "connected" && <>
        {!pi && <Notice tone="warning">局の情報を待っています。受信できない場合は切断して、対応する局に接続し直してください。</Notice>}
        {pi && <View style={s.group}>
          <Text style={s.title}>接続局　{typeof pi.name === "string" ? pi.name : ""} #{pi.addr}</Text>
          {pi.mobile_routing === "municipal" && Number.isInteger(pi.hop_limit) &&
            <Text style={s.caption}>市街地試験　個別中継の設定上限 {pi.hop_limit} 回</Text>}
          {pi.return_receipts === true && <Notice tone="warning">
            復路の再探索を試験中です。未対応の局があると、報告が届いても受領を確認できない場合があります。
          </Notice>}
          {pi.extended_unicast === true && <Notice tone="warning">
            広域試験が有効です。11回以上の中継を指定した通信には、経路上の全局で対応が必要です。
          </Notice>}
          <Text style={s.caption}>{!r.sampledAt || now - r.sampledAt > 45_000 ? "最新の局一覧を待っています。" :
            "他局の受信　" + peers.active.length + " 局　／　一覧更新 " + ageLabel(r.sampledAt, now)}</Text>
          {(r.nodeTotal ?? 0) > r.nodes.length && <Text style={s.caption}>
            全{r.nodeTotal}局のうち、指定した連絡先と近くの局を優先して{r.nodes.length}局を取得しました。
          </Text>}
        </View>}
        <View style={s.row}>
          <Button label="再確認" icon={RefreshCw} tone="soft" small grow onPress={() => ok(r.requestNodes)} />
          <Button label="切断" tone="outline" small grow onPress={() => ok(r.disconnect)} />
        </View>
        {pi?.routing==="map"?<View style={s.group}>
          <Text style={s.title}>LPWA 防災マップ専用局</Text>
          <Text style={s.caption}>送信ごとに次の1局を指定して中継します。専用カードでこの局を確認すると、投稿を確認・送信できます。</Text>
          <Button label="防災マップを開く" onPress={showMap}/>
        </View>:<>
        <ReceiptStatus field={field} now={now} />
        {!confirm && <StationInbox key={r.session} rows={field.inbox} now={now} />}
        {field.sendWait > 0 && <Text style={s.caption}>混雑を抑えるため、あと{field.sendWait}秒で次の送信ができます。</Text>}
        {confirm?.action === "report" && confirm.session === r.session && !confirm.value ? <View style={s.border}>
          <Text style={s.title}>局 #{confirm.to} に送る報告を選択</Text>
          {MESSAGES.map(text => <Button key={text} tone="outline" label={text} disabled={busy}
            onPress={() => ask({ ...confirm, value:text })} />)}
          <Button small tone="soft" label="やめる" onPress={() => ask(null)} />
        </View> : confirm && confirm.session === r.session ? <View style={s.border}>
          <Text style={s.title}>{confirm.action === "probe" ? "局 #" + confirm.value + " に確認を送りますか？" :
            confirm.action === "report" ? "「" + confirm.value + "」を局 #" + confirm.to + " に送りますか？" :
            "「" + confirm.value + "」を全体に送りますか？"}</Text>
          <Text style={s.caption}>{confirm.action === "probe" ?
            "位置や文章を含まない短い確認です。通信できるかは応答があるまで未確認です。後から再送されることがあります。" :
            confirm.action === "report" ?
            "指定した局に送ります。接続中のほかのスマホでも読める場合があります。位置や氏名は含みません。遅れて届くことがあります。" :
            "このグループの全員が読めます。位置は含みません。遅れて届いたり、局に保存されたりすることがあります。"}</Text>
          <View style={s.row}><Button tone="outline" grow small label="やめる" onPress={() => ask(null)} />
            <Button grow small label="送信する" icon={Send} disabled={busy} onPress={yes} /></View>
        </View> : <>
          {pi?.routing === "routed" && targets.length > 0 ? <View style={s.group}>
            <Text style={s.eyebrow}>個別通信</Text>
            <View style={s.row}>
              <Button small grow selected={!report} tone={!report ? "solid" : "outline"} label="応答を確認" onPress={() => setReport(false)} />
              <Button small grow selected={report} tone={report ? "solid" : "outline"} label="局へ報告" onPress={() => setReport(true)} />
            </View>
            <Text style={s.caption}>指定の連絡先と直近の受信局を表示します。登録済みの局は名前や番号でも探せます。</Text>
            {announcement && <View style={s.border}>
              <Text style={s.title}>指定局 #{announcement.addr} の通知を受信</Text>
              <Text style={s.caption}>{announcement.seconds}秒前　{announcement.hops
                ? "中継" + announcement.hops + "回" : "直接受信"}。受付中か、今も届くかは未確認です。連絡先を確認して選んでください。</Text>
              <Button small tone="soft" label={"指定局 #" + announcement.addr + " を探す"}
                onPress={()=>{setQuery("#" + announcement.addr);setShow(4);}} />
            </View>}
            <TextInput style={[s.border,s.body]} value={query} accessibilityLabel="局名または局番号で検索"
              placeholder="局名または局番号で検索" placeholderTextColor={C.muted} maxLength={32} autoCorrect={false}
              onChangeText={t => { setQuery(t); setShow(4); }} />
            {matches.length === 0 && <Text style={s.caption}>{query.trim()
              ? "取得した登録局に一致する候補がありません。" : "指定の連絡先と直近の受信局はありません。"}</Text>}
            {matches.slice(0, show).map(p => <View key={p.addr} style={s.group}>
              {(p.designated || !p.active) && <Text style={s.caption}>
                {p.designated ? "指定の連絡先" : "登録済み"}　{p.active ? "最近受信" : "最近の受信は未確認"}
              </Text>}
              <Button tone="outline" label={"#" + p.addr + (p.name ? " " + p.name : "") +
                  (report ? " に報告" : " に確認") + (p.direct ? "（直接）" : "")}
                disabled={busy} onPress={() => ask(report ? { action:"report", to:p.addr, value:"", session:r.session }
                  : { action:"probe", value:p.addr, session:r.session })} />
            </View>)}
            {matches.length > show && <Button tone="soft" label={"さらに表示（残り" + (matches.length-show) + "局）"}
              onPress={() => setShow(n => n + 8)} />}
          </View> : <Text style={s.caption}>個別通信には、経路制御に対応した局と、通信相手を登録した新しい一覧が必要です。</Text>}
          {missing.length > 0 && <Text style={s.caption}>指定局 {missing.map(a => "#" + a).join("、")} は未確認です。登録状態と局一覧を確認してください。</Text>}
          {pi?.group === true && <View style={s.group}>
            <Text style={s.eyebrow}>全体に短く連絡</Text>
            <View style={s.wrap}>{MESSAGES.map(text => <Button key={text} label={text} small tone="outline"
              disabled={busy} onPress={() => ask({ action:"message", value:text, session:r.session })} />)}</View>
          </View>}
        </>}
        </>}
      </>}
      {pi?.routing!=="map" && field.chats.length > 0 && <View style={s.group}>
        <Text style={s.eyebrow}>全体連絡の受信・直近10分</Text>
        {field.chats.map((m, i) => <Text key={i} style={s.body}>{ageLabel(m.at, now)}　{m.text}</Text>)}
      </View>}
      {pi?.routing!=="map" && onChat && <Button label={online ? "アドフォンでチャット" : "地域チャットを開く"} icon={MessageCircle}
        tone="outline" onPress={onChat} />}
      {cache && <Notice tone={cache === "unavailable" ? "warning" : "muted"}>
        {{file:"ファイル版です。道路と避難先のデータはこのファイルに入っています。",
          ready:"このブラウザに地図を保存しました。閲覧データの削除で消えることがあります。",
          saving:"圏外での再表示に備えて地図を保存中です。",
          unavailable:"圏外で再表示できるか未確認です。ページを開いたままにするかファイル版を使ってください。"}[cache]}
      </Notice>}
    </>}
  </View>;
}
