import React, { useState } from "react";
import { Text, TextInput, View } from "react-native";
import { MapPin, Send, Trash2, Users } from "lucide-react-native";
import { around, decodeZone, EVIDENCE, latestByCell, type Zone } from "./contact";
import { ageLabel, cellDistanceLabel, type Point } from "./geo";
import type { Field } from "./field";
import { ZONE_STYLES } from "./MapDrawing";
import { ReceiptStatus } from "./ConnectionPanel";
import { StationPanel } from "./StationPanel";
import type { StationRecord } from "./station";
import { Button, C, Notice, s } from "./ui";

type Props = {
  field: Field; training: boolean; now: number; origin: Point | null; zones: Zone[];
  highlighted: string; onSee(zone: Zone): void; onContact(): void; onClear(): void;
  stations: StationRecord[]; onGuide(): void;
};
export function NearbyPanel({ field, training, now, origin, zones, highlighted, onSee, onContact, onClear, stations, onGuide }: Props) {
  const [consent, setConsent] = useState<number | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [exchange, open] = useState(false);
  const [entry, type] = useState("");
  const [outgoing, display] = useState("");
  const [response, result] = useState("");
  const code = decodeZone(outgoing, now) ? outgoing : null;
  const area = around(zones, origin, now);
  const records = latestByCell(zones, now).sort((a,b) =>
    Number(b.cell === highlighted) - Number(a.cell === highlighted) || b.at - a.at);
  const selected = records.find(z => z.cell === highlighted);
  const source = (z: Zone) => training ? "訓練" : z.source === "manual" ? "自分の入力" :
    z.source === "mine" ? "自分の記録" : "ほかの端末の共有";
  const canShare = field.shareable && field.peers.online && field.radio.gateway?.group === true;
  const wait = Math.max(field.sendWait, field.shareWait);
  return <View style={s.stack}>
    {highlighted && (selected ? <View style={s.border}>
      <Text style={s.eyebrow}>選んだ区画の通信記録</Text>
      <Text style={s.heading}>{EVIDENCE[selected.kind]}　{ageLabel(selected.at,now)}</Text>
      <Text style={s.body}>{source(selected)}{origin ? "・" + cellDistanceLabel(origin,selected) : ""}</Text>
      <Text style={s.caption}>約200 m四方のどこかでの記録です。現在の通信や安全は未確認です。電波を探して迂回しないでください。</Text>
      <Button small tone="outline" label="この区画を地図で見る" icon={MapPin} onPress={() => onSee(selected)} />
    </View> : <Notice>選んだ区画の有効な記録はなくなりました。</Notice>)}
    <View style={s.group}>
      <View style={s.row}><Users color={C.teal} size={20} />
        <Text style={s.heading}>{!origin ? "周辺は未確認" : area.length ? "近くで" + area.length + "区画の共有" : "近くの共有は未確認"}</Text></View>
      <Text style={s.body}>約800 m以内・過去10分の共有です。周囲にいる人数や今の正確な場所は分かりません。共有がなくても人がいる場合があります。</Text>
    </View>
    <StationPanel field={field} list={stations} now={now} origin={origin} training={training}
      onContact={onContact} onGuide={onGuide} />
    {!training && <View style={s.group}>
      <Text style={s.title}>この場所での連絡を記録</Text>
      <View style={s.row}>
        <Button label="連絡できた" small grow tone="soft" disabled={!field.shareable}
          onPress={() => { field.note(true); result("連絡できた場所を、この画面だけに記録しました。"); }} />
        <Button label="連絡できず" small grow tone="outline" disabled={!field.shareable}
          onPress={() => { field.note(false); result("連絡できなかった場所を、この画面だけに記録しました。"); }} />
      </View>
      <Text style={s.caption}>{field.shareable ? "結果は自分用です。ほかの端末に送りません。" : "新しいGPSの測位結果が必要です。避難先タブから有効にできます。"}</Text>
      {!!response && <Notice>{response}</Notice>}
      <View style={s.rule} />
      <Text style={s.title}>近くにいることを伝える</Text>
      {consent === field.radio.session && canShare ? <View style={s.border}>
        <Text style={s.title}>この周辺にいることを共有しますか？</Text>
        <Notice tone="warning">今の約200 m四方の区画と時刻（分単位）、通信成功の有無を全体に1回送ります。受信者が位置を推測できます。局の履歴や中継先に残り、送信後は取り消せません。</Notice>
        <View style={s.row}><Button tone="outline" small grow label="やめる" onPress={() => setConsent(null)} />
          <Button label="1回送る" small grow icon={Send} disabled={field.busy || wait>0}
            onPress={() => { setConsent(null); void field.send("share"); }} /></View>
      </View> : <>
        <Button icon={MapPin} label={wait ? "あと" + wait + "秒で共有可" : "いるエリアを共有"} disabled={!canShare || field.busy || wait>0}
          onPress={() => setConsent(field.radio.session)} />
        <Text style={s.caption}>自動共有なし。新しいGPSとグループ通信に対応した局への接続が必要です。手動の出発点は共有できません。</Text>
        {!field.peers.online && <Button label="接続先を探す" tone="outline" onPress={onContact} />}
      </>}
      {field.receipt?.action === "share" && <ReceiptStatus field={field} now={now} />}
      <Button label={exchange ? "コード欄を閉じる" : "機器がないときはコードで共有"} tone="outline"
        onPress={() => { open(!exchange); type(""); result(""); display(""); }} />
      {exchange && <View style={[s.border,{gap:10}]}>
        <Text style={s.caption}>信頼できる人との間だけで渡してください。コードには約200 m四方の区画、時刻、通信成功の情報が入ります。送信操作は行いません。</Text>
        <Button tone="soft" small label="自分のエリアコードを表示" disabled={!field.shareable}
          onPress={() => display(field.issue() ?? "")} />
        {code && <View style={s.group}>
          <Text selectable style={[s.body,{backgroundColor:C.canvas,padding:8,fontWeight:"700"}]}>{code}</Text>
          <Text style={s.caption}>長押し・選択でコピーできます。記録は時刻から10分未満有効です。</Text>
        </View>}
        <TextInput value={entry} maxLength={60} onChangeText={type} autoCapitalize="none" autoCorrect={false}
          accessibilityLabel="受け取ったエリアコード" placeholder="受け取ったコードを貼り付け" placeholderTextColor={C.muted}
          style={{borderRadius:10,padding:10,borderWidth:1,borderColor:C.muted,minHeight:46,fontSize:16,color:C.ink}} />
        <Button label="共有を地図に追加" small disabled={!entry.trim()} onPress={() => {
          result(field.accept(entry) ? "共有を読み込みました。同じ区画では新しい記録を優先します。" :
            "自分のコード、期限切れ、形式または時刻が不正なコードは使用できません。");
          type(""); open(false); display("");
        }} />
      </View>}
    </View>}
    <View style={s.rule} />
    <Text style={s.title}>通信の記録</Text>
    <Text style={s.caption}>色は区画内の観測例です。区画全体の通信や現在の復旧は保証できません。無色は記録なし。ほかの端末からの情報は未検証です。</Text>
    {!records.length && <Notice>記録はまだありません。GPSで観測した通信状況や、接続先からの新しい共有を表示します。</Notice>}
    {records.slice(0,16).map(z => <View key={z.cell} style={[s.row, {borderRadius:12,paddingVertical:8,paddingHorizontal:8,
      backgroundColor:highlighted===z.cell?C.sky:C.canvas}]}>
      <View style={{width:12,height:12,borderRadius:4,backgroundColor:ZONE_STYLES[z.kind].edge}} />
      <View style={s.fill}><Text style={[s.title,{fontSize:15}]}>{EVIDENCE[z.kind]}　{ageLabel(z.at,now)}</Text>
        <Text style={s.caption}>{source(z)}
          {origin ? "・" + cellDistanceLabel(origin,z) : ""}</Text></View>
      <Button small tone="outline" label="地図" onPress={() => onSee(z)} />
    </View>)}
    {!training && (deleting ? <View style={s.group}>
      <Text style={s.caption}>この画面の位置と通信記録を消し、GPSを停止します。送信済みの情報は消えません。</Text>
      <View style={s.row}><Button small grow tone="outline" label="やめる" onPress={() => setDeleting(false)} />
        <Button small grow tone="warning" label="消去する" onPress={() => { setDeleting(false); onClear(); }} /></View>
    </View> : <Button tone="outline" label="この画面の記録を消す" icon={Trash2} onPress={() => setDeleting(true)} />)}
  </View>;
}
