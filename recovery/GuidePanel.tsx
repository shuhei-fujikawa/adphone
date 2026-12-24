import React, { useState } from "react";
import { Pressable, Text, View } from "react-native";
import { Ban, Check, ChevronDown, Compass, Flag, LocateFixed, MapPin, Navigation, RadioTower, ShieldAlert, TriangleAlert } from "lucide-react-native";
import { EVIDENCE, type Zone } from "./contact";
import { ageLabel, distanceLabel, type Fix } from "./geo";
import { AS_OF, CATALOG, HAZARD, instructions, sections, signalOnRoute, type Plan, type Route, type Site } from "./route";
import { Button, C, Notice, s } from "./ui";
import type { StationScene } from "./drill";
import { observationNote, stationEvidence, stationSource } from "./station";
import type { StationHint } from "./stationRoute";

export function PositionPicker({ locating, gps, manual, problem, ready, fix }: {
  locating: boolean; gps(): void; manual(): void; problem: string; ready: boolean; fix: Fix | null;
}) {
  return <View style={s.group}>
    <Text style={s.title}>{fix?.source === "manual" ? "出発点を手動指定中" : locating && !fix ? "GPSを取得中…" :
      fix && ready ? "現在地を更新中・誤差 約" + Math.ceil(fix.accuracy) + " m" : "現在地を設定"}</Text>
    {!!problem && <Notice tone="warning">{problem}</Notice>}
    <View style={s.row}>
      <Button small grow tone={locating ? "outline" : "solid"} label={locating ? "GPS停止" : "GPSを使う"} icon={LocateFixed} onPress={gps} />
      <Button small grow tone="outline" label="地図で指定" icon={MapPin} onPress={manual} />
    </View>
    <Text style={s.caption}>{fix?.source === "manual" ? "移動に合わせて出発点を指定し直してください。" :
      "この画面のGPSは端末内で使います。自動で位置を送りません。"}</Text>
  </View>;
}

type Props = {
  plan: Plan; route: Route | null; now: number; zones: Zone[]; explain(zone: Zone): void; training: boolean; fix: Fix | null;
  selected: Site | null; choose(site: Site | null): void; hazard: number; setHazard(h: number): void;
  noSteps: boolean; toggleSteps(): void; addBlock(): void; localBlocks: number; undo(): void;
  showConnection(): void; editLocation?: React.ReactNode; changed: boolean; arrival: boolean;
  hint: StationHint | null; hasStations: boolean; scene: StationScene;
  slow: boolean; togglePace(): void;
  onStations(): void; setScene(scene: StationScene): void;
};
export function GuidePanel({ plan, route, now, zones, explain, training, fix, selected, choose, hazard, setHazard,
  hint, hasStations, scene, setScene, onStations, slow, togglePace,
  noSteps, toggleSteps, addBlock, localBlocks, undo, showConnection, editLocation, changed, arrival }: Props) {
  const [edit, open] = useState(!hazard);
  const [all, list] = useState(false);
  const [details, showSteps] = useState(false);
  const match = signalOnRoute(route, zones, now);
  const missing = selected && !route;
  const nearby = route && (arrival || route.length < 20);
  const destinations = all ? plan.routes : plan.routes.slice(0, 3);
  return <View style={s.stack}>
    {!fix && editLocation}
    <Pressable accessibilityRole="button" accessibilityLabel="災害の種類を選ぶ"
      accessibilityState={{ expanded: edit }} aria-expanded={edit} onPress={() => open(!edit)}
      style={[s.row,{minHeight:44,justifyContent:"space-between"}]}>
      <View style={s.row}><ShieldAlert size={20} color={C.teal} />
        <Text style={s.title}>災害の種類</Text></View>
      <View style={[s.row,{gap:4}]}>
        <Text style={[s.title,{color:C.teal}]}>{HAZARD[hazard]}</Text>
        <ChevronDown size={18} color={C.teal} />
      </View>
    </Pressable>
    {edit && <View style={s.group}>
      <Text style={s.caption}>指定緊急避難場所は災害ごとに異なります。複数の危険がある場合は自治体・現場の指示を優先してください。</Text>
      <View style={s.wrap}>{HAZARD.slice(1).map((name,i) => <Button key={name} label={name} small
        tone={hazard === i+1 ? "solid" : "outline"} selected={hazard === i+1}
        onPress={() => { setHazard(i+1); open(false); list(false); }} />)}</View>
    </View>}
    {!training && <Notice icon={TriangleAlert} tone="warning">現地の指示を優先してください。経路の安全・開設・通行可否は未確認です。
      {hazard > 0 && hazard < 5 && plan.candidates.length > 0 ?
        "市の一覧は津波向けです。" + HAZARD[hazard] + "の指定は国土地理院の登録情報です。" : ""}</Notice>}
    {changed && route && <Notice tone="warning">選んだ条件に合わせて、経路を計算し直しました。目的地と道を確認してください。</Notice>}
    {route ? <View style={s.stack}>
      <View style={s.group}>
        <View style={s.row}>
          <Text style={[s.eyebrow,s.fill]}>{selected ? "選択中の指定緊急避難場所" : "指定緊急避難場所の候補"}</Text>
          <Text style={[s.label,{color:C.blue}]}>{nearby ? "終点付近" : "徒歩道 約" + distanceLabel(route.length)}</Text>
        </View>
        <Text style={[s.heading,{fontSize:21,lineHeight:29}]}>{route.site.name}</Text>
        <Text style={s.caption}>{route.site.address}{route.site.note ? "　" + route.site.note : ""}</Text>
        <View style={s.row}><Navigation size={17} color={C.blue}/>
          <Text style={[s.title,s.fill,{fontSize:15,color:C.blue}]}>{instructions(route)}</Text></View>
        <Text style={s.caption}>青線は収録した道の区間です。{route.startGap >= 10 ? "始点まで約" + distanceLabel(route.startGap) + "、" : ""}
          終点から施設の登録地点まで{route.endGap < 10 ? "10 m未満" : "約" + distanceLabel(route.endGap)}。入口は現地で確認してください。
          {route.steps ? "階段を含みます。" : ""}</Text>
      </View>
      {hint ? <View style={[s.border,{borderColor:"#AE8BBB",backgroundColor:"#FBF7FE"}]} testID="station-hint">
        <View style={s.row}><RadioTower color="#70377E" size={20} />
          <Text style={[s.title,s.fill,{color:"#70377E"}]}>{hint.distance<15 ? (fix?.source === "manual" ? "出発点付近" : "この付近") : "道沿い約" + distanceLabel(hint.distance) + "先"}に局の観測区画</Text></View>
        <Text style={s.body}>局 #{hint.station.station}　{stationEvidence(hint.station)}</Text>
        <Text style={s.caption}>{stationSource(hint.station)}・{ageLabel(hint.station.at,now)}。青線の紫の縁は約100 m四方の区画を通る部分です。{observationNote(hint.station)}</Text>
        <Text style={s.caption}>今いる場所でつながることもあります。接続は安全を確保してから。電波を探して立ち止まったり迂回したりしないでください。</Text>
        {!training && <Button label={hint.distance < 35 ? "付近の通信状況を確認" : "今いる場所の通信状況を確認"} tone="outline"
          onPress={showConnection} small />}
      </View> : (hasStations || training) && <Notice icon={RadioTower}>
        {scene === "stale" && training ? "局の観測から4分が過ぎました。" : ""}今の道沿いに案内できる局の記録はありません。避難を続けてください。
      </Notice>}
      {(training || hasStations) && <View style={s.group}>
        <Text style={s.caption}>到着前に古くなりそうな記録は案内から外します。歩く速さは案内の絞り込みにだけ使います。</Text>
        <View style={s.wrap}>
          <Button label="通常の歩行" small selected={!slow} tone={!slow?"navy":"outline"} onPress={() => { if(slow) togglePace(); }} />
          <Button label="ゆっくり歩く" small selected={slow} tone={slow?"navy":"outline"} onPress={() => { if(!slow) togglePace(); }} />
        </View>
      </View>}
      {training && <View style={s.group}>
        <Text style={s.eyebrow}>訓練　局の位置共有を試す</Text>
        <View style={s.wrap}>
          {(["normal","moved","stale"] as const).map((item,i) =>
            <Button key={item} small selected={item===scene} tone={scene===item?"navy":"outline"}
              label={["共有あり","局が移動","4分経過"][i]} onPress={() => setScene(item)} />)}
        </View>
      </View>}
      {match ? <Notice icon={RadioTower} tone="good">
        {match.distance < 15 ? "この付近" : "道沿い約" + distanceLabel(match.distance) + "先"}で{EVIDENCE[match.zone.kind]}の記録（{ageLabel(match.zone.at,now)}）。
        避難中に立ち止まったり、電波を探して迂回したりしないでください。
      </Notice> : !hint && <Notice icon={RadioTower}>経路上に新しい通信成功の記録はありません。通信を待たず、避難を優先してください。</Notice>}
      {training && <Text style={s.caption}>訓練用の通信・危険情報です。実際の安全や通行可否は確認できません。</Text>}
      {!nearby && <View style={s.group}>
        <Button label={details ? "道順を閉じる" : "道順の目安を見る"} icon={Compass} small tone="outline"
          onPress={() => showSteps(!details)} />
        {details && <View style={s.border}>
          <Text style={s.caption}>青線の始点から順に、道の方角が変わる区間を表示します。地図の上が北です。距離は概算です。</Text>
          {sections(route.path).map((leg,i) => {
            const signal = match && match.distance >= leg.offset && match.distance < leg.offset + leg.length;
            const station = hint && hint.offset >= leg.offset && hint.offset < leg.offset + leg.length;
            return <View key={i} style={s.row}>
              <Text style={[s.label,{color:C.muted,width:23}]}>{i+1}</Text>
              <Text style={[s.body,{fontWeight:"700",width:44}]}>{leg.heading}</Text>
              <Text style={[s.body,s.fill]}>{leg.length < 10 ? "10 m未満" : "約" + distanceLabel(leg.length)}</Text>
              {station ? <Text style={[s.label,{color:"#70377E"}]}>局の区画</Text> :
                signal && <Button small tone="soft" label="通信記録" onPress={() => explain(match.zone)} />}
            </View>;
          })}
          <Text style={s.caption}>終点から先の道と入口は未確認です。</Text>
        </View>}
      </View>}
      <Button label="通信状況を見る" icon={RadioTower} tone="soft" onPress={showConnection} />
    </View> : <>
      {!!plan.why && <Notice tone={hazard && fix ? "warning" : "muted"} icon={Compass}>{plan.why}</Notice>}
      {missing && <Notice tone="danger" icon={TriangleAlert}>選択した避難先への経路が確認できなくなりました。別の候補や現地の指示を確認してください。</Notice>}
      {!plan.routes.length && plan.candidates.length > 0 && <View style={s.group}>
        <Text style={s.title}>付近の指定情報（経路未確認）</Text>
        {plan.candidates.slice(0,4).map(site => <Text key={site.name+site.lat} style={s.caption}>{site.name}　{site.address}</Text>)}
      </View>}
    </>}
    {!training && <Button small tone="outline" label="局の区画を共有・受け取る" onPress={onStations} />}
    <View style={s.rule} />
    <View style={s.group}>
      <Text style={s.title}>経路の条件</Text>
      <Pressable accessibilityRole="checkbox" accessibilityLabel="階段を除く" accessibilityState={{checked:noSteps}} aria-checked={noSteps}
        style={[s.row,{minHeight:44}]} onPress={toggleSteps}>
        <View style={{width:23,height:23,alignItems:"center",justifyContent:"center",borderRadius:6,
          borderWidth:1.5,borderColor:noSteps?C.teal:C.muted,backgroundColor:noSteps?C.teal:"white"}}>
          {noSteps && <Check size={16} color="white" strokeWidth={3}/>}
        </View>
        <Text style={s.body}>階段と記録された道を除く</Text>
      </Pressable>
      <Button label="通れない場所を指定" icon={Ban} tone="outline" onPress={addBlock} />
      {localBlocks > 0 && <Button small label={"直前の指定を戻す（" + localBlocks + "件）"} tone="bare" onPress={undo} />}
      <Text style={s.caption}>指定した点の周囲40 mをこの画面で避けます。共有はしません。危険の範囲やバリアフリー対応は判断できません。</Text>
    </View>
    {plan.routes.length > 0 && <View style={s.group}>
      <Text style={s.title}>徒歩道の候補　{plan.routes.length}件</Text>
      <Text style={s.caption}>周囲2.5 kmの収録道で比較。電波の強さで順番は変わりません。</Text>
      {destinations.map(item => {
        const record = item === route ? match : signalOnRoute(item, zones, now);
        return <Pressable key={item.site.name+item.site.lat} accessibilityRole="button"
        accessibilityState={{selected:item.site===route?.site}} aria-selected={item.site===route?.site} onPress={() => choose(item.site)}
        style={[s.row,{ minHeight:54,padding:10,borderRadius:12,backgroundColor:item.site===route?.site?C.sky:C.canvas}]}>
        <Flag color={item.site===route?.site?C.blue:C.muted} size={18}/>
        <View style={s.fill}><Text style={[s.title,{fontSize:15}]}>{item.site.name}</Text>
          <Text style={s.caption}>{item.site.address}</Text>
          {record && <Text style={[s.label,{color:C.teal}]}>
            {record.distance < 15 ? "出発点付近" : "道沿い約" + distanceLabel(record.distance) + "先"}
            {"・" + EVIDENCE[record.zone.kind] + "の記録"}
          </Text>}
        </View>
        <Text style={s.label}>{distanceLabel(item.length)}</Text>
      </Pressable>;})}
      {plan.routes.length > 3 && <Button tone="bare" label={all ? "候補を折りたたむ" : "ほかの候補も表示"} onPress={() => list(!all)} />}
      {selected && <Button tone="outline" label="先頭の候補に戻す" onPress={() => choose(null)} />}
    </View>}
    {fix && editLocation}
    <Text style={s.caption}>名護市の津波向け一覧と照合した{CATALOG.length}地点を収録。災害ごとの指定は国土地理院のデータを加工（{AS_OF}取得）。未収録・変更の可能性があります。「使い方と出典」から市の案内を確認できます。</Text>
  </View>;
}
