import React, { useEffect, useMemo, useRef, useState } from "react";
import { PanResponder, Pressable, StyleSheet, Text, View, type GestureResponderEvent } from "react-native";
import Svg, { Circle, G, Path } from "react-native-svg";
import { Crosshair, Flag, Layers, LocateFixed, Maximize2, Minus, Plus, Users } from "lucide-react-native";
import { distance, METRES, scaleX, shift, valid, type Fix, type Point } from "./geo";
import { type Zone } from "./contact";
import { type Block, type Route, type Site } from "./route";
import { DangerLayer, StreetLayer, viewport, ZoneLayer, StationLayer, IncidentLayer, type Frame } from "./MapDrawing";
import {ISSUES,mapKey,type Incident} from "./incident";
import type { StationHint } from "./stationRoute";
import { Button, C, CircleButton, s } from "./ui";

export const NAGO = { lat: 26.592, lng: 127.98 };
const SHIBUYA = { lat: 35.658, lng: 139.7016 };
export type Picking = "start" | "block" | null;
type Props = {
  fix: Fix | null; ready: boolean; route: Route | null; sites: Site[];
  zones: Zone[]; blocks: Block[]; picking: Picking; expanded: boolean; compact: boolean;
  pick(p: Point): void; cancel(): void; onExpand(): void; onSelect(p: Site): void;
  onZone(z: Zone): void; onSource(): void; jump: Point | null;
  hint: StationHint | null;
  incidents?: Incident[];
  onIncident?(point:Incident):void;
  focused?: string;
  atlas?: import("./localAtlas").Atlas|null;
};

function fit(origin: Point, route: Route | null, width: number, height: number) {
  const points = route ? [origin, ...route.path, route.site] : [origin];
  let west = origin.lng, east = origin.lng, north = origin.lat, south = origin.lat;
  for (const p of points) {
    west = Math.min(west, p.lng); east = Math.max(east, p.lng);
    north = Math.max(north, p.lat); south = Math.min(south, p.lat);
  }
  const ppm = Math.min(
    Math.max(140, width - 120) / Math.max(245, (east-west) * scaleX(origin)),
    Math.max(96, height - 128) / Math.max(155, (north-south) * METRES),
    width > 600 ? 1.38 : 0.96);
  const mid = { lat: (north+south)/2, lng: (west+east)/2 };
  return { origin: shift(mid, 16/ppm, 14/ppm), ppm };
}
const pinch = (e: GestureResponderEvent) => {
  const [a,b] = e.nativeEvent.touches ?? [];
  return a && b ? Math.hypot(a.pageX-b.pageX, a.pageY-b.pageY) : 0;
};
function bounded(ppm: number) { return Math.max(0.085, Math.min(5, ppm)); }

export function OfflineMap({ fix, ready, route, sites, zones, blocks, picking, pick, cancel, expanded,
  onExpand, onSelect, onSource, compact, onZone, jump, hint, incidents, onIncident, focused, atlas }: Props) {
  const [size, measure] = useState({ width: 350, height: 310 });
  const [custom, move] = useState<{ origin: Point; ppm: number } | null>(null);
  const routeName = route?.site.name;
  useEffect(() => { move(null); }, [routeName, fix?.source]);
  const [signals, showSignals] = useState(true);
  useEffect(() => {
    move(jump ? { origin: jump, ppm: 0.84 } : null);
    if (jump) showSignals(true);
  }, [jump]);
  const { width, height } = size;
  const focus = fix && valid(fix) ? fix : NAGO;
  const target = custom ?? fit(focus, route, width, height);
  const { origin, ppm } = target;
  const frame = useMemo<Frame>(() => ({ origin: { lat: origin.lat, lng: origin.lng }, width, height, ppm }),
    [origin.lat, origin.lng, width, height, ppm]);
  const { x, y, toPoint } = viewport(frame);
  const activePoint=focused && incidents?.find(p=>mapKey(p)===focused);
  const inside = (p: Point, pad = 0) => x(p.lng) > pad && x(p.lng) < width - pad && y(p.lat) > pad && y(p.lat) < height - pad;
  const visible = sites.filter(p => inside(p, 14) && x(p.lng)<width-54 && y(p.lat)>54 && y(p.lat)<height-40 &&
    p !== route?.site && (!route || distance(p, route.site)*ppm > 45));
  const path = route && "M" + route.path.map(p => x(p.lng) + "," + y(p.lat)).join("L");
  const start = useRef({ ...target, span: 0, moved: false });
  const handlers = useRef({ frame, click: (_a: number, _b: number) => {} });
  handlers.current = {
    frame,
    click(a,b) {
      const point = toPoint(a,b);
      if (!valid(point)) return;
      if (picking) { move({ origin: point, ppm }); return; }
      const hit=incidents?.find(p=>Math.hypot(x(p.lng)-a,y(p.lat)-22-b)<20);
      if (hit && onIncident) { onIncident(hit);return; }
      const site = visible.find(s => distance(point, s) * ppm < 22);
      if (site) { onSelect(site); return; }
      if (signals) {
        const zone = zones.find(z => Math.abs(z.lat - point.lat) < 0.001 && Math.abs(z.lng - point.lng) < 0.001);
        if (zone) onZone(zone);
      }
    },
  };
  const pan = useMemo(() => PanResponder.create({
    onStartShouldSetPanResponder: () => true,
    onMoveShouldSetPanResponder: () => true,
    onPanResponderGrant: e => { start.current = { ...handlers.current.frame, span: pinch(e), moved: false }; },
    onPanResponderMove: (e,g) => {
      const d = start.current;
      const span = pinch(e);
      if (span > 0 && !d.span) d.span = span;
      if (!span && Math.abs(g.dx)+Math.abs(g.dy) < 4) return;
      d.moved = true;
      const next = shift(d.origin, -g.dx / d.ppm, g.dy / d.ppm);
      if (valid(next)) move({ origin: next, ppm: bounded(span && d.span ? d.ppm * span/d.span : d.ppm) });
    },
    onPanResponderRelease: (e, g) => {
      if (!start.current.moved && Math.abs(g.dx)+Math.abs(g.dy) < 5)
        handlers.current.click(e.nativeEvent.locationX, e.nativeEvent.locationY);
    },
  }), []);
  const zoom = (k: number) => move({ origin, ppm: bounded(ppm * k) });
  const scale = [10,20,50,100,200,500,1000].filter(n => n * ppm <= 82).pop() ?? 10;
  const userOn = fix && inside(fix);
  const selected = route?.site;
  const nearEnd = selected && fix && distance(selected, fix) * ppm < 35;
  const tap = picking === "block" ? "ここを避ける" : "ここを出発点に";
  return <View testID="offline-map" style={styles.container}
    onLayout={e => {
      const { width: w, height: h } = e.nativeEvent.layout;
      if (w >= 100 && h >= 100 && (width !== w || height !== h)) measure({ width: w, height: h });
    }}>
    <View style={StyleSheet.absoluteFill} {...pan.panHandlers}
      accessibilityLabel="オフライン地図。北が上です。通信記録と避難先は一覧でも確認できます。">
      <View pointerEvents="none" style={StyleSheet.absoluteFill}>
        <Svg width={width} height={height} viewBox={"0 0 " + width + " " + height}>
          <StreetLayer frame={frame} atlas={atlas} />
          {signals && <ZoneLayer frame={frame} zones={zones} />}
          {signals && hint && !picking && <StationLayer frame={frame} hint={hint} />}
          <DangerLayer frame={frame} blocks={blocks} />
          {path && <G>
            <Path d={path} fill="none" stroke="white" strokeWidth={10} strokeLinecap="round" strokeLinejoin="round" />
            <Path d={path} fill="none" stroke={C.blue} strokeWidth={5.5} strokeLinecap="round" strokeLinejoin="round" />
            <Path d={path} fill="none" stroke="#fff" strokeWidth={2} strokeDasharray="2 21" strokeLinecap="round" />
          </G>}
          {route && <Circle cx={x(route.path[route.path.length-1].lng)} cy={y(route.path[route.path.length-1].lat)}
            r={5} fill={C.blue} stroke="#fff" strokeWidth={2} />}
          {visible.map(site => <G key={site.name+site.lat}>
            <Circle cx={x(site.lng)} cy={y(site.lat)} r={12} fill="#fff" stroke={C.navy} strokeWidth={1.7} />
            <Path d={"M"+(x(site.lng)-3)+","+(y(site.lat)+5)+"v-10l8 2-8 3"} fill={C.navy}
              stroke={C.navy} strokeWidth={1.6} strokeLinecap="round" />
          </G>)}
          {fix && userOn && <G>
            {ready && fix.source !== "manual" && <Circle cx={x(fix.lng)} cy={y(fix.lat)} r={Math.max(18, fix.accuracy*ppm)}
              fill={C.blue} fillOpacity={0.14} stroke={C.blue} strokeOpacity={0.33} strokeWidth={1} />}
            <Circle cx={x(fix.lng)} cy={y(fix.lat)} r={10} fill={ready ? C.blue : "#64747C"} stroke="white" strokeWidth={3.5} />
          </G>}
          {!!incidents?.length && !picking && <IncidentLayer frame={frame} incidents={incidents}/>}
        </Svg>
        {selected && inside(selected) && !picking && <>
          <View style={[styles.siteIcon, { left: x(selected.lng)-17, top: y(selected.lat)-(nearEnd ? 43 : 17) }]}>
            <Flag color="#fff" fill="#fff" size={16} />
          </View>
          {height > 300 && !nearEnd && y(selected.lat) > 55 && <View style={[styles.pin, { width: Math.min(186,width - 90),
            left: Math.max(7, Math.min(width - 242, x(selected.lng)-92)),
            top: Math.max(4,y(selected.lat)-53) }]}>
            <Text style={[s.label, {color:C.ink}]} numberOfLines={1}>{selected.name}</Text>
          </View>}
        </>}
        {signals && !picking && zones.filter(z => z.kind === "present" && inside(z, 20)).map(z => <View key={z.cell}
          style={[styles.check, { left: x(z.lng)-14, top: y(z.lat)-14 }]}>
          <Users size={16} color="#5942A6" />
        </View>)}
        {picking && <View style={styles.cross}><Crosshair color={picking === "block" ? C.red : C.ink} size={34} strokeWidth={2.6}/></View>}
      </View>
    </View>
    <View style={styles.upper} pointerEvents="box-none">
      {picking === "start" ? <View style={s.row}>
        <Button tone="outline" small onPress={() => move({origin:NAGO,ppm:0.65})} label="名護" />
        <Button tone="outline" small onPress={() => move({origin:SHIBUYA,ppm:0.65})} label="渋谷" />
      </View> : <View style={styles.north} pointerEvents="none">
        <Svg width={13} height={16}><Path d="M6.5 0L13 16L6.5 12L0 16Z" fill={C.ink} /></Svg>
        <Text style={[s.label,{color:C.ink}]}>北</Text>
        {atlas?<Text style={[s.label,{color:C.muted}]}>・追加地図</Text>:
          !fix && !custom && <Text style={[s.label,{color:C.muted}]}>・名護市の地図</Text>}
      </View>}
      <View style={[s.row, {gap:6}]}>
        <CircleButton icon={Layers} label={signals ? "通信記録を隠す" : "通信記録を表示"} active={signals}
          onPress={() => showSignals(!signals)} />
        {compact && !picking && <CircleButton icon={Maximize2} label={expanded ? "地図を戻す" : "地図を拡大"} active={expanded} onPress={onExpand} />}
      </View>
    </View>
    {!picking && activePoint && inside(activePoint,10) && height>=229 && <View pointerEvents="none"
      style={{position:"absolute",bottom:32,left:10,maxWidth:width-82,borderRadius:12,borderColor:C.line,borderWidth:1,
        borderLeftWidth:5,borderLeftColor:ISSUES[activePoint.kind-1].color,backgroundColor:"#ffffff",paddingVertical:7,paddingHorizontal:10}}>
      <Text style={[s.title,{color:ISSUES[activePoint.kind-1].color}]}>{activePoint.drill?"訓練　":""}
        {ISSUES[activePoint.kind-1].name}　#{activePoint.src}</Text>
      <Text style={s.caption}>{new Date(activePoint.at).toLocaleTimeString("ja-JP")} の投稿・未確認</Text>
    </View>}
    {!picking && height < 229 && <View style={{position:"absolute",left:10,bottom:32}}>
      <CircleButton icon={LocateFixed} label="現在地とルートを表示" onPress={() => move(null)} />
    </View>}
    <View style={[styles.controls, { bottom: picking && height >= 280 ? 80 : 34, gap:height<239?1:5 }]}>
      {(!picking || height >= 270) && <>
        <CircleButton icon={Plus} onPress={() => zoom(1.55)} label="拡大" disabled={ppm >= 5} />
        <CircleButton icon={Minus} onPress={() => zoom(1/1.55)} label="縮小" disabled={ppm <= 0.085} />
      </>}
      {!picking && height >= 229 && <CircleButton icon={LocateFixed} label="現在地とルートを表示" onPress={() => move(null)} />}
    </View>
    {!picking ? <View style={styles.foot}>
      <View style={[styles.scale,{width:scale*ppm}]} pointerEvents="none"><Text style={styles.small}>{scale} m</Text></View>
      <Pressable accessibilityRole="button" accessibilityLabel="地図の出典を確認" onPress={onSource} hitSlop={6}>
        <Text style={styles.small}>© OpenStreetMap contributors · 国土地理院</Text>
      </Pressable>
    </View> : <View style={styles.confirm}>
      <Button small tone="outline" label="やめる" onPress={() => { move(null); cancel(); }} />
      <Button small icon={Crosshair} label={tap} onPress={() => { pick(origin); move(null); }} />
    </View>}
  </View>;
}

const styles = StyleSheet.create({
  container: { flex:1, backgroundColor:"#E6ECE9", overflow:"hidden", position:"relative" },
  upper: { position:"absolute", top:10,left:10,right:10, flexDirection:"row",justifyContent:"space-between",alignItems:"flex-start" },
  north: { flexDirection:"row",gap:5,alignItems:"center",paddingHorizontal:10,paddingVertical:7,borderRadius:12,
    backgroundColor:"#FFFFFFF5",borderWidth:1,borderColor:C.line },
  controls: { position:"absolute",right:10,gap:5 },
  foot: { position:"absolute", bottom:0,left:0,right:0,flexDirection:"row",alignItems:"center",justifyContent:"space-between",
    gap:4,paddingHorizontal:8,paddingVertical:4,backgroundColor:"#FFFFFFE8" },
  scale: { borderColor:C.muted,borderBottomWidth:1.5,alignItems:"center",minWidth:26 },
  small: { color:"#384F59",fontSize:12,lineHeight:15,fontWeight:"600" },
  pin: { position:"absolute",backgroundColor:"white",paddingHorizontal:9,paddingVertical:5,borderColor:C.line,borderWidth:1,
    borderRadius:9, alignItems:"center" },
  siteIcon: { position:"absolute",width:34,height:34,backgroundColor:C.navy,borderRadius:18,borderWidth:2,borderColor:"white",alignItems:"center",justifyContent:"center" },
  check: { position:"absolute",width:28,height:28,borderRadius:15,backgroundColor:"white",alignItems:"center",justifyContent:"center" },
  cross: { position:"absolute",left:"50%",top:"50%",marginLeft:-17,marginTop:-17,backgroundColor:"#FFFFFFCE",borderRadius:24 },
  confirm: { position:"absolute",left:6,right:6,bottom:12,flexDirection:"row",justifyContent:"center",gap:5 },
});
