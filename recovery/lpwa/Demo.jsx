import React,{useEffect,useMemo,useRef,useState} from "react";
import {createRoot} from "react-dom/client";
import Svg from "react-native-svg";
import {Radio, CheckCircle2, Circle, Pause, Play, RotateCcw, ChevronDown, Send, MapPinned, Timer, Download,
  WifiOff, ShieldCheck, RadioTower, Compass, Route} from "lucide-react-native";
import {StreetLayer,viewport} from "../MapDrawing";
import {ISSUES} from "../incident";
import {shift,scaleX,valid} from "../geo";
import {ATLAS_BYTES,readAtlas} from "../localAtlas";
import {plan} from "../route";
import scenes from "../../assets/recovery/lpwa-traces.json";
import {Study} from "./Study";

const nago={lat:26.5905,lng:127.9795};
const streetsFile="data:application/geo+json;charset=utf-8,"+encodeURIComponent(__TRAINING_ROADS__);
const coordinate=p=>p.lat.toFixed(4)+", "+p.lng.toFixed(4);
function trainingPoint(p){
  const point={lat:Math.round(10000*p.lat)/10000,lng:Math.round(10000*p.lng)/10000};
  if(!valid(point)||Math.abs(point.lat)>85)throw Error("invalid training point");
  return point;
}
const labels={direct:"直接届く",relay:"1局が中継",change:"移動で経路が変化",offline:"分断が続く",return:"85秒後に経路が戻る",noack:"地図に表示・受領証なし"};
const desc={direct:"送信局から受付局へ、直接届く場合です。",relay:"局2が報告と返事の両方を中継します。",
  change:"最初の経路が切れます。別の中継局を見つけるまで報告を保管します。",offline:"他の局と通信できません。3回試して返事を待ちます。",
  return:"分断して85秒後に局4と通信できるようになります。",
  noack:"85秒で経路が復旧。局3は差分の共有で報告を受け取ります。送信元で確認できる情報と比べます。"};
const parts=["direct","relay","change","return","noack","offline"];
const ink="#14394a", teal="#00685c";
const readable=n=>n.toLocaleString("ja-JP",{maximumFractionDigits:2});
function Select({name,value,onChange,options}) {
  return <label className="picker"><span>{name}</span><span className="selectShell">
    <select value={value} onChange={e=>onChange(e.target.value)}>{options.map(([v,t])=><option key={v} value={v}>{t}</option>)}</select>
    <ChevronDown color={ink} size={18}/></span></label>;
}
function times(scene) {
  const trace=scenes.find(s=>s.scene===scene);
  const stages=["map_send","map_retry","map_forward","map_ack","map_ack_return","map_delivered","map_failed","restore"];
  if(scene==="noack")stages.push("map_fetch","map_delta");
  const events=trace.events.filter(e=>stages.includes(e.event) || (e.event==="point"&&e.addr===3));
  const end=events.findIndex(e=>e.event==="map_delivered"||e.event==="map_failed");
  return [{t:0,event:"ready"},...events.slice(0,end+1)];
}
function caption(e,scene) {
  const cut=["offline","return","change","noack"].includes(scene);
  const air=e.size?"　"+e.size+" B":"";
  switch(e.event) {
    case "ready":return ["模擬送信の準備ができました",desc[scene]];
    case "map_send":return cut?["局2へ送信・届かず","移動で以前の経路が途切れました。"+air]:
      ["局"+e.addr+"から局"+e.dest+"へ送信","次の1局だけを指定します。"+air];
    case "map_retry":return e.dest===4?["局4を使って再送","局が学習した別の経路を試します。"+air]:
      ["再送・返事なし","一斉送信に切り替えず、次の機会を待ちます。"+air];
    case "map_forward":return ["局"+e.addr+"が受付局へ中継","登録局が署名を検証し、次の1局へ渡します。"+air];
    case "map_fetch":return ["局4が不足分を要求","経路通知を手掛かりに局1だけに問い合わせます。"+air];
    case "map_delta":return ["局"+e.addr+"から局"+e.dest+"へ差分を送信","手元にない報告を1件だけ共有します。"+air];
    case "point":return ["受付局3の地図に表示","署名を検証しました。投稿内容の真偽は未確認です。"];
    case "map_ack":case "map_ack_return":return ["局"+e.addr+"から局"+e.dest+"へ返事","受付局が署名した受領証を送信元に戻します。"+air];
    case "map_delivered":return ["受付局からの返事を確認","受領したのは局です。利用者が読んだかは分かりません。"];
    case "restore":return ["局4との経路が復旧","保管中の報告を再送できる経路を探しています。"];
    case "map_failed":return scene==="noack"?
      ["地図に表示・受領証なし","局3は差分で受信しました。局1は3分で再試行を終え、局3に届いたか確認できません。"]:
      ["受領を確認できません","3分で再試行を終了しました。この試験では局3の地図にも届いていません。"];
  }
}
function useBox(){
  const ref=useRef(null);
  const [box,set]=useState({width:640,height:400});
  useEffect(()=>{
    const observer=new ResizeObserver(([r])=>{
      const {width,height}=r.contentRect;
      if(width&&height)set({width:Math.round(width),height:Math.round(height)});
    });
    observer.observe(ref.current);
    return ()=>observer.disconnect();
  },[]);
  return [ref,box];
}
function SavedRoads({atlas,load,choosePoint}){
  const input=useRef(null);
  const [reading,setReading]=useState(false);
  const [error,warn]=useState("");
  const request=useRef(0);
  useEffect(()=>()=>{request.current++;},[]);
  async function accept(file){
    if(!file)return;
    const token=++request.current;
    setReading(true);warn("");
    try{
      if(!file.size||file.size>ATLAS_BYTES)throw Error("size");
      const text=await file.text();
      if(token!==request.current)return;
      const map=readAtlas(text);
      load(map,trainingPoint(map.center));
    }catch{
      if(token===request.current)warn("道路が読み込めません。10 MiB以下の小範囲のOSM XMLか、道路を含むGeoJSONを選んでください。");
    }finally{if(token===request.current)setReading(false);}
  }
  return <details className="saved">
    <summary>保存した地図で訓練する</summary>
    <p className="fine">端末に保存済みの .osm、.xml、道路の .geojson を開きます。ファイルと選んだ場所は外部に送信しません。実際のGPSは使いません。</p>
    <a className="download" download="shibuya.geojson" href={streetsFile}><Download size={17}/>渋谷の練習用地図を保存</a>
    <p className="fine">地図を持っていない場合は上のファイルを保存し、下のボタンから開けます。© OpenStreetMap contributors（ODbL）</p>
    <input type="file" hidden accept=".osm,.xml,.geojson,.json" ref={input} aria-label="訓練用の道路ファイル"
      onChange={e=>{const f=e.currentTarget.files?.[0];e.currentTarget.value="";void accept(f);}}/>
    <button className="soft" disabled={reading} onClick={()=>input.current?.click()}>{reading?"読み込み中…":"保存済みの地図を開く"}</button>
    {error&&<p className="fail" role="alert">{error}</p>}
    {atlas&&<>
      <p className="fine" role="status">道路 {readable(atlas.count)} 区間を読み込みました。仮の報告地点の初期位置は最初の道路付近です。通信は同じ実験記録を再生します。追加地図は表示専用で、徒歩経路は計算しません。</p>
      <button className="soft" disabled={reading} onClick={choosePoint}>仮の報告地点を選び直す</button>
      <button className="soft" disabled={reading} onClick={()=>{warn("");load(null,nago);}}>名護の訓練地図に戻す</button>
    </>}
  </details>;
}
function Plot({scene,kind,received,confirmed,at,focus,setFocus,blocked,changeBlock,atlas,origin,onPick}) {
  const [ref,{width,height}]=useBox();
  const time=at.t;
  const desk=shift(origin,185+86*time/210,30*time/210);
  const course=useMemo(()=>{
    if(atlas||focus!=="walk")return null;
    const now=1797902400000;
    return plan({...desk,at:now,accuracy:7,source:"drill"},4,blocked?[{...origin,radius:40,label:"仮の投稿"}]:[],now,false);
  },[focus,blocked,desk.lat,desk.lng,origin,atlas]);
  const candidate=course?.routes[0];
  const frame=useMemo(()=>{
    if(focus==="pick")return {origin,width,height,ppm:.7};
    const pts=focus==="radio"?[origin,shift(origin,258,85),shift(origin,120,-84)]:
      focus==="walk"?[origin,desk,...(candidate?.path??[])]:[origin,shift(origin,45,60),shift(origin,-45,-60)];
    const l=pts.map(p=>p.lng),b=pts.map(p=>p.lat);
    const center={lat:(Math.min(...b)+Math.max(...b))/2,lng:(Math.min(...l)+Math.max(...l))/2};
    const dx=(Math.max(...l)-Math.min(...l))*scaleX(center),dy=(Math.max(...b)-Math.min(...b))*111195;
    return {origin:center,width,height,ppm:Math.min(2.2,(width-88)/Math.max(dx,1),(height-90)/Math.max(dy,1))};
  },[focus,candidate,width,height,origin]);
  const {x,y,toPoint}=viewport(frame);
  const xy=p=>[x(p.lng),y(p.lat)];
  const positions=[[0,0],[88,30],[185,0],[92,-45]].map(([a,b])=>xy(shift(origin,a+86*time/210,b+30*time/210)));
  const spot=xy(origin), issue=ISSUES[kind];
  const showReport=focus!=="radio" && received;
  const returning=at.event==="map_ack" || at.event==="map_ack_return";
  const recovery=scene==="return" || scene==="noack";
  const offline=scene==="offline"||recovery&&time<85;
  const changed=scene==="change" || recovery&&time>=85;
  const active=changed?4:2;
  const path=scene==="direct"?[[1,3]]:offline?[]:[[1,active],[active,3]];
  const leg=(a,b,tone,key,dash,width)=> <line key={key} x1={positions[a-1][0]} y1={positions[a-1][1]}
    x2={positions[b-1][0]} y2={positions[b-1][1]} stroke={tone} strokeWidth={width} strokeDasharray={dash} strokeLinecap="round"/>;
  return <>
    <div className="mapbox" ref={ref} role={focus==="pick"?"group":"img"} aria-label={focus==="pick"?"仮の地点を選ぶ地図":focus==="radio"?"仮想の移動局とLPWAの経路":
      received?"訓練用の"+issue.name+"投稿を受信した防災マップ":"受付局の地図はまだ報告を受信していません"}>
      <Svg width={width} height={height}><StreetLayer frame={frame} atlas={atlas}/></Svg>
      <svg className="overlay" width={width} height={height} aria-hidden="true">
        {focus==="radio"?<>
          {(changed||offline)&&[[1,2],[2,3]].map(([a,b])=>leg(a,b,"#ae5843","lost"+a,"4 6",2.5))}
          {path.map(([a,b])=>leg(a,b,confirmed?teal:"#567383",a,confirmed?"":"6 6",confirmed?4:3))}
          {at.dest && leg(at.addr,at.dest,returning?"#6848ab":offline||changed&&at.dest===2?"#be3b26":"#0564c3","current","",5)}
          {positions.map(([cx,cy],i)=>{
            if(i===3 && !changed && !recovery || scene==="direct"&&i===1)return null;
            const activeNode=at.dest===i+1;
            const disabled=(changed||offline)&&i===1||offline&&i===3;
            const color=disabled?"#86584f":i===0?"#165ac4":i===2?teal:ink;
            const title=i===0?"送信":i===2?"受付":disabled?"分断":"中継";
            return <g key={i} transform={"translate("+cx+","+cy+")"}>
              {activeNode && <circle r="25" fill="none" stroke={color} strokeOpacity=".45" strokeWidth="6"/>}
              <circle r="17" fill={color} stroke="white" strokeWidth="3"/>
              <text fill="#fff" y="5" textAnchor="middle" fontSize="16" fontWeight="800">{i+1}</text>
              <rect x="-22" width="44" y={i===1?-45:22} height="21" rx="7" fill="white" stroke="#c6d4d8"/>
              <text fill={color} y={i===1?-30:37} textAnchor="middle" fontSize="13" fontWeight="700">{title}</text>
            </g>;
          })}
        </>:<>
          {candidate && <>
            <path d={"M"+candidate.path.map(p=>xy(p).join(",")).join("L")} fill="none" stroke="white" strokeWidth="9"/>
            <path d={"M"+candidate.path.map(p=>xy(p).join(",")).join("L")} fill="none" stroke="#2153d1" strokeWidth="5" strokeLinecap="round"/>
            <circle cx={x(desk.lng)} cy={y(desk.lat)} r="9" fill="#2153d1" stroke="white" strokeWidth="3"/>
            <circle cx={x(candidate.site.lng)} cy={y(candidate.site.lat)} r="10" fill={teal} stroke="white" strokeWidth="3"/>
          </>}
          {showReport && <g data-testid="received-marker" transform={"translate("+spot.join(",")+")"}>
            {focus==="walk" && blocked && <circle r={frame.ppm*40} stroke="#bb381c" fill="#bb381c" fillOpacity=".18" strokeDasharray="5 4"/>}
            <path d="M0 0l-13-19h26z" fill={issue.color} stroke="white" strokeWidth="2"/>
            <circle cy="-24" r="17" fill={issue.color} stroke="white" strokeWidth="2.5"/>
            <text y="-18" fill="white" fontSize="16" fontWeight="800" textAnchor="middle">{issue.short}</text>
          </g>}
        </>}
      </svg>
      <span className="mapTag"><Compass size={15} color={ink}/>北が上  ·  {atlas?"追加地図":"名護市"}</span>
      <span className="mapScale" style={{width:(frame.ppm<.8?100:50)*frame.ppm}}>{frame.ppm<.8?100:50} m</span>
      <span className="attribution">© OpenStreetMap contributors{!atlas&&" · 国土地理院"}</span>
      {focus==="pick"?<button type="button" className="pinTarget" aria-label="タップした位置を報告地点にする"
        onClick={e=>{
          const rect=e.currentTarget.getBoundingClientRect();
          const p=e.detail===0?origin:toPoint(e.clientX-rect.left,e.clientY-rect.top);
          if(valid(p)&&Math.abs(p.lat)<=85&&Math.abs(p.lng)<179.99995)onPick(trainingPoint(p));
        }}><span>仮の報告地点をタップ</span></button>:
        focus!=="radio"&&<span className="mapFact">{!received?"未受信":issue.name+"　訓練・未確認"}</span>}
    </div>
    <div className="switch" aria-label="地図の表示">
      {[["radio","通信経路",RadioTower],["map","受付局の地図",MapPinned],["walk","徒歩の候補",Route]].map(([id,title,Icon])=>
        <button key={id} disabled={id==="walk"&&(!received||!!atlas)} aria-pressed={focus===id} onClick={()=>setFocus(id)}>
          <Icon size={17} color={focus===id?teal:ink}/>{title}
        </button>)}
    </div>
    {focus==="map" && <div className="readout">{received?<><strong>{issue.name}　{coordinate(origin)}</strong>
      <span>訓練用の架空の投稿です。実際の災害情報ではありません。</span></>:
      <span>局3に報告が届くと、この地図に地点を追加します。</span>}</div>}
    {focus==="walk" && received && <div className="readout">
      <strong>{candidate?"地震を想定　"+candidate.site.name+"付近まで約"+Math.round(candidate.length)+" m":course?.why}</strong>
      <span>受付局の仮の現在地から、収録道路を使った訓練です。現地の安全や通行は未確認です。</span>
      {kind!==4&&<button className="soft" aria-pressed={blocked} onClick={()=>changeBlock(!blocked)}>{blocked?"手動の回避を解除":"報告地点の周囲40 mを避けて再計算"}</button>}
    </div>}
  </>;
}
function LinkTest({sceneId}){
  const [atlas,setAtlas]=useState(null);
  const [origin,setOrigin]=useState(nago);
  const card=useRef(null);
  const [scene,choose]=useState(parts.includes(sceneId)?sceneId:"change");
  const [kind,issue]=useState(0);
  const [index,seek]=useState(0);
  const [playing,play]=useState(false);
  const [focus,show]=useState("radio");
  const [blocked,changeBlock]=useState(false);
  const sequence=useMemo(()=>times(scene),[scene]);
  const last=sequence.length-1, at=sequence[index];
  const received=sequence.slice(0,index+1).some(e=>e.event==="point");
  const done=at.event==="map_delivered";
  const failed=at.event==="map_failed";
  const [title,note]=caption(at,scene);
  const radio=scenes.find(s=>s.scene===scene).events.filter(e=>e.size&&e.t<=at.t);
  function stop(){play(false);seek(0);show("radio");changeBlock(false);}
  function go(next,auto=false){
    const n=Math.max(0,Math.min(next,last));
    if(!auto)play(false);
    if(sequence[n].event==="point")show("map");
    if(n===0||!sequence.slice(0,n+1).some(e=>e.event==="point"))show("radio");
    if(n===last)play(false);
    seek(n);
  }
  useEffect(()=>{
    if(!playing)return;
    const timer=setTimeout(()=>go(index+1,true),at.event==="point"?1600:950);
    return ()=>clearTimeout(timer);
  },[index,playing]);
  return <>
    <div className="controls">
      <Select name="通信の状況" value={scene} onChange={s=>{stop();choose(s);}} options={parts.map(k=>[k,labels[k]])}/>
      <Select name="報告の種類" value={kind} onChange={s=>{stop();issue(+s);}} options={ISSUES.map(({name},i)=>[i,name])}/>
    </div>
    <section className="work">
      <div className="mapcard" ref={card}>
        <Plot scene={scene} kind={kind} received={received} confirmed={done} at={at}
          focus={focus} setFocus={show} blocked={blocked} changeBlock={changeBlock}
          atlas={atlas} origin={origin} onPick={p=>{stop();setOrigin(p);}}/>
        <SavedRoads atlas={atlas} load={(map,p)=>{stop();setOrigin(p);setAtlas(map);}}
          choosePoint={()=>{stop();show("pick");card.current?.scrollIntoView({block:"start"});}}/>
      </div>
      <div className="controller">
        <div className="stepTitle">
          <span className={failed?"fail":done?"good":""}>{failed?<WifiOff size={18}/>:done?<CheckCircle2 size={18}/>:<Timer size={18}/>}
            {failed?"局1で受領未確認":done?"受領確認":index?"送信試験":"送信前"}</span>
          <b data-testid="time">{readable(at.t)} 秒</b>
        </div>
        <div className="explain" aria-live="polite"><h2>{title}</h2><p>{note}</p></div>
        <div className="actions">
          <button aria-label="最初に戻す" className="reset" onClick={stop}><RotateCcw color={ink} size={19}/></button>
          <button className="primary" onClick={()=>{
            if(playing){play(false);return;}
            if(index===last){stop();go(1,true);}else if(!index)go(1,true);
            play(true);
          }}>{playing?<Pause color="white" size={20}/>:!index?<Send color="white" size={19}/>:<Play color="white" size={19}/>}
            {playing?"一時停止":!index?"訓練で送信":index===last?"もう一度":"再生を続ける"}</button>
          <button className="next" onClick={()=>go(index+1)} disabled={index===last}>次へ</button>
        </div>
        <input aria-label="送受信の段階" type="range" min={0} max={last} step={1} value={index} onChange={e=>go(+e.target.value)}/>
        <div className="steps">
          {["局1が送信","局3に表示","局1に返事"].map((t,i)=>{
            const active=Boolean([index,received,done][i]);
            return <span key={t} data-on={active} role="img" aria-label={t+(active?"・確認済み":"・未確認")}>
              {active?<CheckCircle2 size={16} color={teal}/>:<Circle size={16} color="#899da5"/>}{t}</span>;
          })}
        </div>
        <div className="packet">
          <span><b>{ISSUES[kind].name}</b>・仮のGPS地点</span>
          <span data-testid="virtual-gps">{coordinate(origin)}</span>
        </div>
        <p className="fine">実験記録の再生です。待ち時間を縮めて表示します。地図の局配置は説明用です。</p>
      </div>
    </section>
    <details className="details">
      <summary>送信の内訳と試験条件</summary>
      <p>開始から表示時刻までに、経路確認を含めて {radio.length} 回、計 {readable(radio.reduce((sum,e)=>sum+e.size,0))} B を送信。全局の推定送信時間の合計は {readable(radio.reduce((sum,e)=>sum+e.cost,0))} 秒です。</p>
      <p>4局が歩く条件で、送信前に90秒間、経路を学習。SF7、帯域幅125 kHz、12秒基準の経路確認。通信可能な組を固定または切り替え、ランダムな電波損失を除いた再現試験です。種類を変更すると同じ長さの報告として表示を切り替えます。</p>
      {scene==="noack"&&<p>最初の1件の取得を早める試験設定です。差分の受信では指定先への配送を証明する受領証は出ません。実際の送信側からは、分断中と見分けられません。</p>}
      <p>本文は21 B。中継ごとに次の1局を指定し、署名、暗号化、経路、外枠などを加えます。画面のバイト数には無線機へ渡す10 Bの外枠も含みます。</p>
    </details>
  </>;
}

function Demo(){
  const [section,setSection]=useState(location.hash);
  const scale=section==="#scale" || section.startsWith("#scale?");
  const sceneId=section.startsWith("#radio?")?new URLSearchParams(section.slice(7,87)).get("scene"):null;
  useEffect(()=>{
    const route=()=>setSection(location.hash);
    addEventListener("hashchange",route);
    return ()=>removeEventListener("hashchange",route);
  },[]);
  return <>
    <header><div className="inner"><div className="brand"><span><Radio size={24} color="white"/></span>アドフォン</div>
      <span className="badge">訓練専用</span>
      {location.protocol!=="file:"&&<a href="../">広域実験に戻る</a>}
    </div></header>
    <main>
      <div className="headline"><div><h1>LPWA 防災マップ</h1>
        <p>{scale?"受付の選び方と、電波を使う量を比べます。":"災害の報告が中継され、受信側の地図に載るまでを試せます。"}</p></div>
        <nav>{[["#radio","送受信"],["#scale","大規模試験"]].map(([id,t])=>
          <a key={id} href={id} aria-current={(id==="#scale")===scale?"page":undefined}>{t}</a>)}</nav>
      </div>
      {scale?<Study key={section} query={section.slice(7,247)} rows={__TRIALS__} caps={__BUDGETS__} Select={Select} Download={Download}/>:<LinkTest key={sceneId} sceneId={sceneId}/>}
      <aside><ShieldCheck size={20} color={teal}/><p>架空の訓練データだけを使用します。端末のGPS取得や電波の送信は行いません。実際の避難では自治体や現場の案内に従ってください。</p></aside>
    </main>
    <footer>{location.protocol!=="file:"&&<div><a className="download" href="./index.html" download="AdPhone-LPWA.html"><Download size={17}/>訓練画面を保存</a>
      <p>保存したHTMLをブラウザで開くと圏外でも訓練できます。端末によってはローカルHTMLを開けません。試験表のCSVは個別に保存してください。</p></div>}
      同梱地図 © <a href="https://www.openstreetmap.org/copyright" rel="noreferrer">OpenStreetMap contributors</a>（ODbL）・
      <a href="https://www.gsi.go.jp/bousaichiri/hinanbasho.html" rel="noreferrer">国土地理院</a>のデータを加工　名護市周辺</footer>
  </>;
}
createRoot(document.getElementById("demo")).render(<Demo/>);
