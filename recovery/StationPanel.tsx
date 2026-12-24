import React, { useCallback, useEffect, useState } from "react";
import { Text, TextInput, View } from "react-native";
import { RadioTower, RefreshCw, Send } from "lucide-react-native";
import { ageLabel, ageMs, distance, type Point } from "./geo";
import type { Field } from "./field";
import { ReceiptStatus } from "./ConnectionPanel";
import { decodeStation, observationNote, sameObservation, stationEvidence, stationSource, STATION_TTL,
  type StationDraft, type StationRecord } from "./station";
import { Button, C, Notice, s } from "./ui";
import { StationQR } from "./StationQR";
import { StationScanner } from "./StationScanner";

type Props = {
  field: Field; now: number; origin: Point | null;
  onContact(): void; onGuide(): void;
};
type Consent = { draft: StationDraft; group: boolean };

function ObservationForm({ field, now, onContact, onGuide }: Props) {
  const [consent, ask] = useState<Consent | null>(null);
  const [outgoing, display] = useState("");
  const [open, toggle] = useState(false);
  const [entry, type] = useState("");
  const [reading, setReading] = useState(false);
  const [feedback, inform] = useState("");
  const { stationDraft: draft, stationWait: wait, radio } = field;
  const group = radio.gateway?.group === true;
  const hops = radio.gateway?.area_hops;
  const sharing = hops === 0 || hops === 1 || hops === 2
    ? "グループへ1回送ります。" + (hops ? "中継は最大" + hops + "回。" : "中継はしません。") +
      "局番号や局名を含む通常の局通知も近くに出します。対応局は区画を一時保管します。旧型局や受け取った人の履歴には残る場合があります。"
    : "この局の中継範囲と保存期間は不明です。グループの広い範囲へ届き、局の履歴にも残る場合があります。";
  const valid = consent && sameObservation(consent.draft, draft, now) && (!consent.group || group);
  useEffect(() => {
    if (consent && !valid) {
      ask(null);
      inform("確認した位置が変わったか期限が切れました。新しい記録を確認してください。");
    }
  }, [consent, valid]);
  const showCode = outgoing && decodeStation(outgoing, now, "code");
  const read = useCallback((data:string) => {
    setReading(false);
    if (decodeStation(data,Date.now(),"code")) {
      type(data);
      inform("QRを読み取りました。渡した人を確認し、内容が正しければ記録を読み込んでください。");
    } else {
      type("");
      inform("有効な局のQRではありません。期限と種類を確認してください。");
    }
  },[]);
  const cameraError = useCallback(() => {
    setReading(false);
    inform("カメラを使えません。局コードをコピーして入力することもできます。");
  },[]);
  useEffect(() => {
    if (!field.active || !open) { setReading(false); return; }
    if (!reading) return;
    const stop = setTimeout(()=>{ setReading(false); inform("30秒経過したので読み取りを止めました。"); },30_000);
    return ()=>clearTimeout(stop);
  },[open,reading,field.active]);
  useEffect(()=>{
    if (outgoing && (!showCode || !field.active)) display("");
    if (!field.active) { type(""); ask(null); }
  },[outgoing,showCode,field.active]);
  const input = entry && decodeStation(entry.trim(),now,"code");
  const request = (send: boolean) => {
    if (!draft) return;
    toggle(false); setReading(false); type("");
    display(""); inform(""); ask({ draft, group: send });
  };
  function confirm() {
    if (!consent || !valid) return;
    ask(null);
    if (consent.group) void field.send("station", undefined, undefined, consent.draft);
    else {
      const code = field.issueStation(consent.draft);
      if (code) display(code);
      else inform("位置の記録が変わりました。もう一度確認してください。");
    }
  }
  return <View style={s.group}>
    {draft ? <Text style={s.title}>接続中の局 #{draft.station}　{stationEvidence(draft)}</Text> :
      <Text style={s.caption}>{!field.peers.online ? "局の区画を記録するには、スマホを近くの局に接続します。" :
        "接続後のGPS（15秒以内・誤差30 m以内）と局の応答が必要です。"}</Text>}
    {!field.peers.online && <Button label="アドフォンに接続" onPress={onContact} small tone="outline" />}
    {field.peers.online && !draft && (field.locating ?
      <Button small tone="outline" label="位置を取り直す" icon={RefreshCw}
        onPress={() => { field.refreshGps(); void radio.requestNodes().catch(() => inform("局との接続を確認してください。")); }} /> :
      <Button small tone="outline" label="避難先でGPSを設定" onPress={onGuide} />)}
    <Text style={s.caption}>接続したスマホのGPSから局の周辺を推定します。局本体の位置とはずれます。自動送信はありません。</Text>
    {consent && valid ? <View style={s.border}>
      <Text style={s.title}>局 #{consent.draft.station} の観測区画を{consent.group ? "共有しますか？" : "コードにしますか？"}</Text>
      <Notice tone="warning">スマホの約100 m四方の区画・測位時刻（秒単位）・局番号・他局の応答の有無を含みます。
        {consent.group ? sharing :
          "この画面にコードを表示します。無線送信はしません。信頼できる人にだけ渡してください。"}
        受け取った人は位置を推測できます。共有後に相手の記録を消すことはできません。</Notice>
      <View style={s.wrap}>
        <Button label="共有をやめる" small tone="outline" onPress={() => ask(null)} />
        <Button label={consent.group ? "局の区画を1回送る" : "局コードを表示する"} small
          onPress={confirm} disabled={consent.group && (field.busy || wait > 0)} />
      </View>
    </View> : <>
      {field.peers.online && <>
        <Button icon={Send} label={wait ? "局の共有まであと" + wait + "秒" : "局の区画を共有"}
          disabled={!draft || field.busy || !group || wait>0} onPress={() => request(true)} />
        {!group && <Text style={s.caption}>この局ではグループ送信が無効です。手渡しの局コードを使えます。</Text>}
        <Button small tone="outline" label="手渡し用の局コードを作る" disabled={!draft} onPress={() => request(false)} />
      </>}
    </>}
    {showCode && field.active && <View style={s.border}>
      <StationQR text={outgoing} />
      <Text selectable style={[s.body,{fontSize:14,flexShrink:1}]}>{outgoing}</Text>
      <Text style={s.caption}>局 #{showCode.station} の記録です。残り約{Math.ceil((STATION_TTL - ageMs(showCode.at,now))/1000)}秒。長押ししてコピーできます。</Text>
      <Button small tone="outline" label="局コードを隠す" onPress={() => display("")} />
    </View>}
    {field.receipt?.action === "station" && <ReceiptStatus field={field} now={now} />}
    <Button small tone="soft" label={open ? "入力欄を閉じる" : "受け取った局コードを使う"}
      onPress={() => { toggle(!open); type(""); inform(""); display(""); ask(null); }} />
    {open && <View style={s.border}>
      <Text style={s.caption}>局が近くになくても読み込めます。送信者を確認できないため、信頼できる人から受け取ったものだけを使ってください。</Text>
      <Text style={s.caption}>カメラ映像は端末内で読み取ります。写真の保存や外部送信はしません。</Text>
      {reading && field.active && <StationScanner onRead={read} onError={cameraError} />}
      <Button small tone="outline" label={reading ? "読み取りを止める" : "カメラで局のQRを読む"}
        onPress={() => { type(""); inform(""); setReading(!reading); }} />
      {input && <Text style={s.title}>局 #{input.station}　{stationEvidence(input)}・{ageLabel(input.at,now)}</Text>}
      <TextInput accessibilityLabel="受け取った局コード" maxLength={56} autoCapitalize="none" autoCorrect={false}
        editable={!reading}
        placeholder="ADST で始まるコード" placeholderTextColor={C.muted} value={entry} onChangeText={type}
        style={{color:C.ink, fontSize:16, minHeight:46, borderWidth:1, borderColor:C.muted, borderRadius:10, padding:10}} />
      <Button label="局の記録を読み込む" small disabled={!entry.trim() || reading} onPress={() => {
        inform(field.acceptStation(entry) ? "局の記録を照合しました。無線で受けた記録や新しい情報を優先します。" :
          "自分の局、送信済み、期限切れ、形式や時刻が不正な記録は使えません。");
        type(""); toggle(false);
      }} />
    </View>}
    {!!feedback && <Notice>{feedback}</Notice>}
  </View>;
}

export function StationPanel(props: Props & { list: StationRecord[]; training: boolean }) {
  const { field, origin, list, now, training } = props;
  const nearby = list.filter(r => !origin || distance(origin, r) <= 2500);
  return <View style={s.border}>
    <View style={s.row}><RadioTower size={21} color={C.teal} />
      <Text style={[s.title,s.fill]}>アドフォンの観測区画</Text></View>
    {!training && <ObservationForm {...props} key={field.radio.session} />}
    <Text style={s.eyebrow}>{origin ? "周囲2.5 km" : "受け取った記録"}・4分未満　{nearby.length}局</Text>
    {nearby.slice(0, 5).map(r => <View key={r.station} style={s.group}>
      <Text style={s.body}>局 #{r.station}　{stationEvidence(r)}</Text>
      <Text style={s.caption}>{stationSource(r)}　{ageLabel(r.at,now)}。{observationNote(r)}</Text>
    </View>)}
    <Text style={s.caption}>{nearby.length ? "記録があっても今つながるとは限りません。避難の道沿いで有効なときだけ、青線の上に印を付けます。" :
      "近くに局があっても、観測の共有が届かなければ地図に表示できません。避難先を先に確認してください。"}</Text>
    <Button small tone="outline" label="避難経路で確認する" onPress={props.onGuide} />
  </View>;
}
