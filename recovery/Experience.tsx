import React, { useEffect, useMemo, useState } from "react";
import { BackHandler, Linking, Platform, Pressable, ScrollView, StyleSheet, Text, View, useWindowDimensions } from "react-native";
import {
  Ban, CheckCircle2, CircleHelp, Flag, Footprints, Info, MapPinned,
  Radio, RadioTower, RotateCcw, WifiOff, Users, Wifi, X,
} from "lucide-react-native";
import { around, LABEL, latestByCell, type Contact, type Zone } from "./contact";
import { drill, drillStations, START, type StationScene } from "./drill";
import { stationOnRoute } from "./stationRoute";
import { useField, type PlatformFeed } from "./field";
import { accuracyOk, onPath, type Fix, type Point } from "./geo";
import { OfflineMap, type Picking } from "./OfflineMap";
import { plan, type Block, type Site } from "./route";
import { GuidePanel, PositionPicker } from "./GuidePanel";
import { ConnectionPanel } from "./ConnectionPanel";
import { NearbyPanel } from "./NearbyPanel";
import { IncidentPanel } from "./IncidentPanel";
import { useIncidentMap } from "./useIncidentMap";
import { ISSUES, mapKey, type Incident, STATUS } from "./incident";
import { AtlasPicker } from "./AtlasPicker";
import type {Atlas} from "./localAtlas";
import { Button, CircleButton, C, Notice, s } from "./ui";

const TABS = [
  { id: "guide", label: "避難先", icon: Flag },
  { id: "contact", label: "通信", icon: RadioTower },
  { id: "map", label: "防災", icon: MapPinned },
  { id: "near", label: "周囲", icon: Users },
] as const;
type Tab = typeof TABS[number]["id"] | "info" | "switch";

function Status({ condition, nearby, phones, known, compact, onPress, lpwa }: {
  condition: Contact; nearby: number; phones: number | null; known: boolean; compact: boolean; onPress(): void;
  lpwa?:{title:string;detail:string;received:boolean};
}) {
  const reached = lpwa?lpwa.received:condition === "ack" || condition === "internet";
  const lost = !lpwa && (condition === "gap" || condition === "netDown");
  const Icon = lost ? WifiOff : !lpwa&&condition === "internet" ? Wifi : reached ? CheckCircle2 : RadioTower;
  const color = lost ? C.red : reached ? C.teal : C.ink;
  return <Pressable style={[s.row, { paddingVertical: compact ? 9 : 18, paddingHorizontal: compact ? 14 : 18, gap:12 }]}
    accessibilityRole="button" accessibilityLabel={"通信の詳細　"+(lpwa?.title??LABEL[condition])} onPress={onPress}>
    <View style={[styles.statusIcon, {backgroundColor:lost ? C.peach : reached ? C.mint : C.canvas}]}>
      <Icon color={color} size={24} strokeWidth={2.3} />
    </View>
    <View style={[s.fill, { gap: 1 }]} accessibilityLiveRegion="polite" aria-live="polite">
      <Text style={[s.heading, { color, fontSize:compact?17:20, lineHeight:compact?24:28 }]}>{lpwa?.title??LABEL[condition]}</Text>
      <Text style={s.caption}>{lpwa?.detail??(phones && phones > 0 ? "同じ局にほかのスマホ " + phones + "台" :
        !known ? "現在地は未確認" : nearby ? "近くの共有 " + nearby + "区画・直近10分" : "近くの共有は未確認")}</Text>
    </View>
    <View style={[s.chip,{paddingHorizontal:7}]}><Text style={[s.label,{color:C.teal}]}>詳細</Text></View>
  </Pressable>;
}
function Header({ compact, training, change, help, back }: {
  compact: boolean; training: boolean; change(): void; help(): void; back?: () => void;
}) {
  return <View style={[styles.header, { paddingHorizontal:compact?10:28, minHeight:compact?58:76 }]}>
    {back && <CircleButton icon={X} label="戻る" onPress={back} />}
    <View style={[s.row, s.fill, {gap:compact?6:11}]}>
      {(!compact || !back) && <View style={styles.logo}><Radio color="white" size={23} strokeWidth={2.4} /></View>}
      <Text style={[s.heading,{fontSize:compact?16:21}]}>アドフォン</Text>
      {!compact && <Text style={[s.body,{color:C.muted, marginLeft:6}]}>通信・避難マップ</Text>}
      {training && <View style={[s.chip,{backgroundColor:C.sand, paddingHorizontal:7}]}>
        <Text style={[s.label,{color:C.amber}]}>{compact ? "訓練" : "訓練モード"}</Text>
      </View>}
    </View>
    <Button small label={training ? "実際に使う" : "訓練する"} tone="outline" onPress={change}/>
    <CircleButton icon={CircleHelp} label="使い方と出典" onPress={help} />
  </View>;
}

function Help() {
  const [failed, setFailed] = useState(false);
  const official = "https://www.city.nago.okinawa.jp/kurashi/2018071900677/";
  return <View style={s.stack}>
    <Text style={s.heading}>通信・避難マップの見方</Text>
    <Button label="名護市の避難先一覧を開く（要ネット）" tone="outline" onPress={() => {
      Linking.openURL(official).catch(() => setFailed(true));
    }} />
    {failed && <Text selectable style={s.caption}>市の案内を開けません。{official}</Text>}
    {[
      ["まず身の安全を確保", "危険な場所を離れる判断は自治体や現場の案内に従ってください。歩きながら操作せず、通信のために避難を遅らせないでください。"],
      ["青い線と旗", "災害の種類を選ぶと、名護市の指定緊急避難場所と徒歩道の候補を表示します。青線は収録された道路の区間です。安全、入口、開設、通行、標高や浸水の広がりは判断できません。"],
      ["色のついた区画", "約200 m四方・過去10分の観測例です。緑はネットか相手局の応答、青は手元の局との接続か他局の受信、紫はエリア共有です。斜線はネット圏外、うち「途絶」は検索でも局を発見できなかった記録です。無色は未観測です。"],
      ["アドフォンの観測区画", "スマホと局がBluetoothでつながった約100 m四方の区画です。局本体のGPSや今の通信範囲を示すものではありません。避難経路と重なる区間だけを縁取り、観測から4分で表示を終了します。"],
      ["局が見つからないとき", "周囲で受け取った記録があれば、局から離れても期限内は確認できます。「周囲」で信頼できる人の局QRを受け取ることもできます。記録がなければ遠くの局の位置は分かりません。通信を探して移動せず避難を続けてください。"],
      ["記録の新しさ", "通常は毎秒1 m、ゆっくりは毎秒0.6 mと仮定します。到着前に古くなる情報や、通行止めと重なる区画は案内しません。局の受信記録で避難先や道を変更することはありません。"],
      ["位置とプライバシー", "GPSは任意です。共有を確認した場合だけ、区画・時刻・通信状況を送ります。局の区画には局番号も含みます。端末上の記録を消しても、局や相手の履歴は消えません。"],
      ["防災マップの投稿", "対応局で専用カードを確認すると、LPWAで受け取った直近15分の投稿を表示します。水は冠水、止は通行不能、火は火災、土は土砂、給は給水です。送信確認時のみ、種別と局番号、時刻、小数4桁に丸めたスマホの位置を共有します。登録局が読み取れます。緊急通報はできません。"],
      ["危険報告と通行止め", "赤い丸は報告地点や手動指定の周辺です。危険範囲の推定ではありません。報告は不正確な場合もあり、未報告の危険もあります。階段の情報も完全ではありません。"],
      ["収録範囲と出典", "道路は名護・渋谷周辺の一部です。地図は © OpenStreetMap contributors（ODbL、openstreetmap.org/copyright）および国土地理院最適化ベクトルタイルを加工して作成。"],
      ["避難場所のデータ", "国土地理院ウェブサイト（gsi.go.jp/bousaichiri/hinanbasho.html）の指定緊急避難場所データを加工。市町村が災害対策基本法に基づいて登録した、災害ごとの緊急避難先です。一定期間滞在する指定避難所とは目的が異なります。随時更新され、未掲載や変更もあります。最新情報は市町村に確認してください。"],
      ["名護市の一覧との照合", "市の津波向け一覧と名称・住所または座標を照合できた地点だけを掲載しています。津波以外の災害種別は国土地理院への登録情報に基づきます。施設の位置や指定の照合だけでは、現在の安全や開設は確認できません。"],
    ].map(([title,body]) => <View key={title} style={s.group}>
      <Text style={s.title}>{title}</Text><Text style={s.body}>{body}</Text>
    </View>)}
  </View>;
}

export function Experience({ feed, startInTraining = false, onModeChange }: {
  feed: PlatformFeed; startInTraining?: boolean; onModeChange?(training: boolean): void;
}) {
  const [training, change] = useState(startInTraining);
  const [restart, reset] = useState(0);
  return <Session key={String(training)+restart} feed={feed} training={training}
    change={() => { onModeChange?.(!training); change(!training); }} restart={() => reset(s => s+1)} />;
}
function Session({ feed, training, restart, change }: {
  feed: PlatformFeed; training: boolean; restart(): void; change(): void;
}) {
  const { width,height } = useWindowDimensions();
  const sideways = width >= 620 && height < 580;
  const compact = !sideways && width < 900;
  // Sample the time on every event too. A fresh GPS fix or an incoming frame
  // usually lands between clock ticks and must not be treated as future data.
  const [, tick] = useState(Date.now);
  const now = Date.now();
  const [tab, setTab] = useState<Tab>("guide");
  const [expanded, expand] = useState(false);
  const [picking, startPick] = useState<Picking>(null);
  const [zone, highlight] = useState<Zone | null>(null);
  const [jump, show] = useState<Point | null>(null);
  const [focused, focus] = useState("");
  const [atlas, setAtlas] = useState<Atlas|null>(null);
  const shownAtlas=tab==="map"?atlas:null;
  const [destination, choose] = useState<Site | null>(null);
  const [hazard, changeHazard] = useState(training ? 4 : 0);
  const [avoid, exclude] = useState(false);
  const [slow, setSlow] = useState(false);
  const [local, changeLocal] = useState<Block[]>([]);
  const [walk, go] = useState<Point>(START);
  const [tested, test] = useState(false);
  const [scene, setScene] = useState<StationScene>("normal");
  const [blocked, closeRoad] = useState<Block | null>(null);

  useEffect(() => {
    if (!feed.foreground) return;
    tick(Date.now());
    const t = setInterval(() => tick(Date.now()), 1000);
    return () => clearInterval(t);
  }, [feed.foreground]);
  const field = useField(feed, !training, now);
  const practice = drill(walk, now, tested);
  const fix: Fix | null = training ? { ...walk, at: now, source:"drill", accuracy:7 } : field.fix;
  const incidents = useIncidentMap(field,fix,training,now);
  const ready = accuracyOk(fix, now);
  const condition = training ? practice.condition : field.condition;
  const internet = training ? (condition === "internet" ? "up" : "down") : feed.internet;
  const zones = training ? practice.zones : field.zones;
  const here = ready ? fix : null;
  const nearby = around(zones, here, now);
  const cells = latestByCell(zones,now);
  const blockKey = JSON.stringify([...local, ...(training ? (blocked ? [blocked] : []) : [...feed.blocks, ...field.reports])]);
  const blocks = useMemo<Block[]>(() => JSON.parse(blockKey), [blockKey]);
  // Only re-run Dijkstra for changes to location, validity or road constraints, never for radio updates.
  const result = useMemo(() => blocks.length > 128
    ? {routes:[],candidates:[],why:"危険報告が多いため経路表示を停止しました。自治体の案内を確認してください。"}
    : plan(fix, hazard, blocks, now, avoid),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [fix?.lat, fix?.lng, fix?.accuracy, fix?.source, ready, hazard, blocks, avoid]);
  const route = destination ? result.routes.find(r => r.site === destination) ?? null : result.routes[0] ?? null;
  const stations = training ? drillStations(scene, now) : field.stations;
  const hint = stationOnRoute(route, stations, zones, blocks, now, training ? undefined : field.radio.gateway?.addr, slow);
  const mapped = result.routes.map(r => r.site);
  const finished = !!route && route.length < 20;
  const open = (id: Tab) => {
    if (id!=="map") { incidents.cancel();focus("");if(tab==="map")show(null); }
    if (id==="map" && tab!=="map" && atlas)show(atlas.center);
    setTab(id); expand(false); startPick(null);
  };
  const switchMode = () => {
    if (!training && (fix || field.locating || zones.length || stations.length || local.length || incidents.rows.length || field.reports.length ||
        field.chats.length || field.receipt || feed.radio.connection !== "disconnected")) open("switch");
    else change();
  };
  const select = (site: Site | null) => { choose(site); show(null); open("guide"); };
  const seeIncident = (p:Incident)=>{
    if(tab!=="map")open("map");
    focus(mapKey(p));show({lat:p.lat,lng:p.lng});
    if(compact) expand(true);
  };
  const explain = (z: Zone) => { highlight(z); open("near"); };
  const changePoint = (p: Point) => {
    if (picking === "start") {
      field.manual({ ...p, source:"manual", at:Date.now(), accuracy:0 });
      choose(null);
    } else if (picking === "block") {
      changeLocal(b => [...b, { ...p, radius:40, label:"手動の通行止め" }]);
    }
    show(null);
    open("guide");
  };
  const begin = (mode: Picking) => { show(null); startPick(mode); expand(true); };
  function move() {
    if (!route || finished) return;
    const next = onPath(route.path, Math.min(100, route.length));
    go(next);
    choose(route.site);
    test(false);
    show(null);
  }
  function toggleBlock() {
    if (blocked) closeRoad(null);
    else if (route) closeRoad({ ...onPath(route.path, Math.min(135, route.length*0.6)), label:"訓練・通行止め", radius:35 });
    choose(null); show(null); open("guide");
  }
  useEffect(() => {
    if (Platform.OS === "web") return;
    const back = BackHandler.addEventListener("hardwareBackPress", () => {
      if (picking || expanded || tab !== "guide") { open("guide"); return true; }
      if (training && feed.back) { change(); return true; }
      return false;
    });
    return () => back.remove();
  }, [picking, expanded, tab, training, change, feed.back]);

  const proof=incidents.result?.point.src===incidents.link?.addr &&
    incidents.result?.boot===incidents.link?.boot?incidents.result?.checked:null;
  const currentProof=proof && now-proof.at<60_000?proof:null;
  const lpwa=training || !incidents.link?undefined:{
    title:incidents.stopped?"手元の局は送信停止中":!incidents.ready?"手元の局の確認が必要":currentProof?.state==="received"?"受付局が報告を受領":
      currentProof?.state==="local"?"自局の地図に記録":"LPWAの到達は未確認",
    detail:incidents.stopped?"LPWAの送信量を記録できません":!incidents.ready?"防災マップの専用カードを使用":
      currentProof?STATUS[currentProof.state]+"・1分以内":"局 #"+incidents.link.addr+" に接続・投稿 "+incidents.rows.length+" 件",
    received:incidents.ready && !incidents.stopped && currentProof?.state==="received",
  };
  const top = <Status compact={compact || sideways} condition={condition} known={!!here} nearby={nearby.length}
    lpwa={lpwa} phones={training ? practice.heard ? 2 : null : field.peers.otherPhones} onPress={() => open(lpwa?"map":"contact")} />;
  const full = !!picking || compact && expanded;
  const slim = height < 710;
  const drillTools = <View style={[s.row,styles.tools, { padding:compact||sideways?8:14, gap:compact||sideways?6:10 }]}>
    {!compact && !sideways && width>=1090 && <View style={s.fill}><Text style={s.title}>訓練の操作</Text>
      <Text style={s.caption}>移動・電波・通行止めは仮の情報</Text></View>}
    <Button label={finished?"終点付近":"100 m 進む"} icon={width>340&&!sideways?Footprints:undefined}
      onPress={move} disabled={!route || finished} grow={compact||sideways||width<1090} small={compact||sideways} tone="navy" />
    <Button label={blocked?"規制解除":"通行止め"} icon={width>345&&!sideways?Ban:undefined} small={compact||sideways}
      tone={blocked?"warning":"outline"} disabled={!blocked && (!route || route.length < 90)} onPress={toggleBlock} />
    <CircleButton icon={RotateCcw} label="訓練を最初から" onPress={restart} />
  </View>;
  const map = <View style={[styles.mapCard, !compact && styles.card, (!compact || full) && s.fill, compact && !full && {
    height: Math.max(228, Math.min(training?340:385, height * (training?0.35:0.38))),
  }]}>
    <OfflineMap compact={compact} expanded={expanded} onExpand={() => expand(!expanded)}
      fix={fix} ready={ready} route={shownAtlas?null:route} sites={shownAtlas?[]:mapped} zones={cells} blocks={blocks}
      hint={shownAtlas?null:hint} atlas={shownAtlas}
      pick={changePoint} picking={picking} cancel={() => open("guide")} onSelect={select} jump={jump}
      incidents={incidents.rows} onIncident={seeIncident} focused={focused} onSource={() => open("info")} onZone={explain} />
    {picking ? <View style={[s.row,styles.legend]}>
      <MapPinned size={18} color={C.ink} />
      <Text style={[s.caption,s.fill]}>地図を動かし、中央の印を{picking==="block"?"通れない場所":"出発点"}に合わせてください。</Text>
    </View> : !(sideways&&height<388) && <View style={[s.row,styles.legend,{gap:width<370?6:compact||sideways?11:19,
      paddingHorizontal:width<370?5:14}]}>
      {(tab==="map" ? ISSUES.map(i=>[i.color,i.name]) :
        [[C.blue, "現在地"], [C.teal,"通信成功"], ["#264E8A","受信"], [C.red, "圏外"], ["#694FAC", "局・共有"]]).map(([color, text]) =>
        <View style={[s.row,{gap:width<370?3:5}]} key={text}>
          <View style={{width:10,height:10,borderRadius:text==="現在地"?6:2,backgroundColor:color}} />
          <Text style={[s.label,{fontSize:compact?12:13,color:C.muted}]}>{text==="現在地"&&fix?.source==="manual"?"出発点":text}</Text>
        </View>)}
      {!compact && !sideways && <Text style={[s.caption,{flex:1,textAlign:"right"}]}>{tab==="map"?"内容は未確認":"無色は未観測"}</Text>}
    </View>}
    {training && !compact && !picking && drillTools}
  </View>;
  const panel = <View style={[styles.panel, !compact && styles.card, compact ? s.fill : {width:sideways ? Math.min(395,width*0.48) : Math.min(445, width*0.425)}]}>
    {!compact && top}
    {tab === "info" || tab === "switch" ? <View style={[s.row,{paddingHorizontal:16,paddingVertical:5}]}>
      <Info size={19} color={C.teal}/><Text style={[s.title,s.fill]}>{tab === "switch" ? "訓練への切り替え" : "使い方と出典"}</Text>
      <CircleButton label="閉じる" icon={X} onPress={() => open("guide")} />
    </View> : <View style={[s.row,styles.tabs]}>
      {TABS.map(({ id,label,icon:Icon }) => <Pressable key={id} accessibilityRole="tab"
        accessibilityState={{selected:tab===id}} aria-selected={tab===id} accessibilityLabel={label}
        onPress={() => { highlight(null); open(id); }}
        style={[styles.tab,tab===id && {backgroundColor:C.white}]}>
        {(compact ? width>=370 : !sideways || width>=790) && <Icon size={17} color={tab===id?C.teal:C.muted} strokeWidth={2.25}/>}
        <Text style={{color:tab===id?C.teal:C.muted,fontSize:14,fontWeight:"700"}}>{label}</Text>
        {id==="map" && incidents.rows.length>0 && <View style={{width:7,height:7,borderRadius:5,backgroundColor:C.red}}/>}
      </Pressable>)}
    </View>}
    <ScrollView key={tab+(zone && tab==="near"?zone.cell:"")} style={s.fill}
      contentContainerStyle={{paddingHorizontal:compact?16:20,paddingTop:compact?8:12,paddingBottom:32}}
      keyboardShouldPersistTaps="handled">
      {tab === "switch" ? <View style={s.stack}>
        <Notice tone="warning">訓練に切り替えると、GPSを停止し、この画面の位置・通信記録・手動の通行止めを消します。{Platform.OS === "web" ? "Bluetoothも切断します。" : ""}送信済みの情報は消えません。</Notice>
        <Button label="今の地図に戻る" onPress={() => open("guide")} />
        <Button tone="outline" label="訓練に切り替える" onPress={change} />
      </View> : tab === "info" ? <Help/> : tab === "guide" ? <GuidePanel plan={result} route={route} now={now} fix={fix}
        zones={zones} explain={explain} training={training} selected={destination} choose={select} hazard={hazard}
        hint={hint} hasStations={stations.length>0} scene={scene} setScene={setScene}
        slow={slow} togglePace={() => setSlow(!slow)}
        onStations={() => { highlight(null); open("near"); }}
        setHazard={n => { changeHazard(n); select(null); }} noSteps={avoid} toggleSteps={() => exclude(!avoid)}
        addBlock={() => begin("block")} localBlocks={local.length} undo={() => changeLocal(b => b.slice(0,-1))}
        changed={!!blocked || local.length>0} arrival={finished} showConnection={() => open("contact")}
        editLocation={training ? null : <PositionPicker locating={field.locating} problem={field.problem}
          gps={() => { field.gps(); show(null); }} ready={ready} fix={fix} manual={() => begin("start")} />} /> :
        tab==="contact" ? <ConnectionPanel field={field} now={now} internet={internet} condition={condition}
          checkWeb={feed.checkWeb} cache={feed.cache} onStudy={feed.openStudy}
          training={training} onTest={() => test(true)} onChat={feed.openChat} showGuide={() => open("guide")}
          showMap={() => open("map")}/> :
        tab==="map" ? <View style={s.stack}><IncidentPanel field={field} fix={fix} now={now} training={training} model={incidents}
          connect={()=>open("contact")} see={seeIncident}
          avoid={p=>{changeLocal(b=>[...b,{lat:p.lat,lng:p.lng,radius:40,label:"投稿から指定した回避地点"}]);
            select(null);}}/>
          {!training&&<AtlasPicker atlas={atlas} change={data=>{setAtlas(data);focus("");show(data?.center??null);}}/>}
        </View> :
          <NearbyPanel field={field} training={training} now={now} origin={here} zones={zones}
            stations={stations} onGuide={() => open("guide")}
            highlighted={zone?.cell ?? ""} onSee={z => { highlight(z); show({lat:z.lat,lng:z.lng}); if(compact) expand(true); }}
            onContact={() => open("contact")} onClear={() => { setAtlas(null);incidents.clear();field.clear(); changeLocal([]); show(null); highlight(null); select(null); }} />}
    </ScrollView>
  </View>;
  return <View style={styles.page}>
    <Header compact={compact || sideways} training={training} change={switchMode} help={() => open("info")} back={feed.back}/>
    {compact && !full && <View style={{backgroundColor:C.white}}>{top}</View>}
    <View style={[styles.body, compact && {flexDirection:"column",padding:0,gap:0},!compact&&slim&&{padding:12},sideways&&{padding:4,gap:5}]}>
      {map}
      {(!compact || !full) && panel}
      {compact && full && !picking && <Button label="詳細に戻る" icon={X} tone="outline" onPress={() => expand(false)} />}
    </View>
    {compact && training && !full && drillTools}
  </View>;
}

const styles = StyleSheet.create({
  page: { flex:1, backgroundColor:C.canvas },
  header: { flexDirection:"row",alignItems:"center",backgroundColor:C.white,borderBottomWidth:1,borderBottomColor:C.line,gap:7 },
  logo: { width:35,height:35,borderRadius:12,backgroundColor:C.teal,alignItems:"center",justifyContent:"center" },
  body: { width:"100%", maxWidth:1550,alignSelf:"center",flex:1,flexDirection:"row",gap:18,padding:22 },
  card: { borderWidth:1,borderColor:C.line,borderRadius:22,overflow:"hidden" },
  mapCard: { backgroundColor:C.white },
  panel: { backgroundColor:C.white },
  tabs: { marginHorizontal:14,backgroundColor:C.canvas,padding:4,borderRadius:16,gap:4,marginTop:6 },
  tab: { flex:1,borderRadius:12,minHeight:44,alignItems:"center",justifyContent:"center",flexDirection:"row",gap:6 },
  tools: { backgroundColor:C.white,borderTopWidth:1,borderTopColor:C.line },
  legend: { paddingVertical:8,paddingHorizontal:14,backgroundColor:C.white,justifyContent:"center",flexWrap:"wrap" },
  statusIcon: { width:44,height:44,alignItems:"center",justifyContent:"center",borderRadius:15 },
});
