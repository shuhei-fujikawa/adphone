import {useEffect, useRef, useState} from "react";
import {Platform} from "react-native";
import {type Field} from "./field";
import {type Fix} from "./geo";
import {
  addIncident, canSubmit, challenge, draftIncident, fresh, isTxStopped, mapCryptoAvailable, mapSession,
  newMapNonce, pairMap, pointText, readChoice, readDesk, readIncident, readMeter, readPage, readRoutes, readStatus,
  type RouteCheck,
  type Choice, type Desk, type Incident, type LocalMap, type MapMeter, type NoticeState, type Pair,
} from "./incident";

type Auth = {key:Pair; token:string; since:number; verified:boolean};
type Draft = {point:Incident; to:LocalMap; manual?:Desk};
type Result = {point:Incident; checked?:NoticeState; started:number; boot:string};
const DEMO:LocalMap = {addr:1,desk:18,boot:"practice",session:0,listen:true};
const badKey = "確認できません。手元の局の専用カードと両方の端末の時刻を確認してください。";
const newPosition = "時間が経ったか、現在地や経路が変わりました。もう一度、地点と宛先を確認してください。";

export function useIncidentMap(field:Field, fix:Fix|null, training:boolean, now:number) {
  const radio=field.radio;
  const link=training?DEMO:field.active && radio.connection==="connected"?mapSession(radio.gateway,radio.session):null;
  const supported=training || (Platform.OS==="web" && mapCryptoAvailable());
  const id=link && [link.session,link.addr,link.desk,link.boot].join("-");
  const [auth,setAuth]=useState<Auth|null>(null);
  const [stoppedBoot,setStoppedBoot]=useState("");
  const blocked=useRef("");
  const stopped=!!link && !training && stoppedBoot===link.boot;
  const [rows,setRows]=useState<Incident[]>([]);
  const [suggestion,setSuggestion]=useState<Choice|null>(null);
  const [checkedRoutes,showRoutes]=useState<RouteCheck|null>(null);
  const [lastCheck,markCheck]=useState(0);
  const routes=checkedRoutes && fresh(checkedRoutes.at,now,45_000)?checkedRoutes:null;
  const [draft,review]=useState<Draft|null>(null);
  const [result,progress]=useState<Result|null>(null);
  const [alert,tell]=useState("");
  const [busy,setBusy]=useState(false);
  const [alternate,select]=useState(0);
  const [manual,setManual]=useState<Desk|null>(null);
  const [looking,searching]=useState(false);
  const request=useRef<{token:string;dest:number;since:number}|null>(null);
  const page=useRef<{token:string;since:number}|null>(null);
  const [level,setLevel]=useState<MapMeter|null>(null);
  const [cursor,setCursor]=useState("0");
  const [loading,load]=useState(false);
  const [cacheNotice,cacheText]=useState("");
  const [lastPage,setLastPage]=useState(0);
  const meter=level && fresh(level.at,now,45_000)?level:null;
  const claimed=useRef(false);
  const generation=useRef(0);
  const handled=useRef(new Set<string>());
  const live=useRef<Auth|null>(null);
  const seq=useRef(0);
  const delay=result?Math.max(0,Math.ceil((result.started+20_000-now)/1000)):0;
  const choice=training?{dest:31,links:2,at:now}:suggestion && fresh(suggestion.at,now,45_000)?suggestion:null;
  const staleChoice=looking || (manual?manual.links===-2 || !fresh(manual.at,now,45_000):
    !!alternate && alternate!==choice?.dest);
  const target=link && !staleChoice?{...link,desk:alternate||link.desk}:null;
  const ready=!!link && (training || (!!auth?.verified && auth.key.link.session===link.session &&
    auth.key.link.boot===link.boot && auth.key.link.addr===link.addr && auth.key.link.desk===link.desk));
  const current=useRef({target,ready,fix,radio});
  current.current={target,ready,fix,radio};

  function lock() {
    generation.current++;
    live.current=null;
    request.current=null;
    showRoutes(null);markCheck(0);
    page.current=null;load(false);setLevel(null);setCursor("0");cacheText("");setLastPage(0);
    setManual(null);searching(false);
    handled.current.clear();
    claimed.current=false;
    setBusy(false); setAuth(null); setSuggestion(null); select(0); review(null); tell("");
  }
  function clear() {
    lock();
    setRows([]); progress(null);
  }
  useEffect(()=>{
    lock();
    return ()=>{ generation.current++; live.current=null; };
  },[id]);
  useEffect(()=>{
    if (auth && !auth.verified && now-auth.since>12_000) {lock();tell(badKey);}
    if(request.current && now-request.current.since>12_000) {
      tell(request.current.dest===0?"経路情報を読み取れませんでした。手元の局の接続と対応版を確認してください。":
        "名簿の確認ができませんでした。もう一度照会してください。");
      request.current=null;searching(false);
    }
    if(page.current && now-page.current.since>20_000) {
      page.current=null;load(false);cacheText("記録の読み込みを確認できません。もう一度お試しください。");
    }
    if (rows.some(p=>!fresh(p.at,now))) setRows(r=>r.filter(p=>fresh(p.at,now)));
    if (result && !fresh(result.point.at,now)) progress(null);
    if (draft && (!target || !ready || !canSubmit(draft.point,fix,target,draft.to,now))) {
      review(null); tell(newPosition);
    }
  },[auth,now,rows,result,draft,ready,target,fix]);

  async function pair(card:string) {
    if (training || !link || !supported || live.current || claimed.current) return;
    tell(""); setBusy(true); claimed.current=true;
    const tokenId=++generation.current;
    try {
      const key=await pairMap(card,link);
      const token=challenge();
      const encrypted=await key.seal("SYNC|"+token);
      if(tokenId!==generation.current) return;
      const wait={key,token,since:Date.now(),verified:false};
      // Ignore buffered values until a proof with this fresh phone nonce arrives.
      handled.current=new Set(current.current.radio.mapFrames??[]);
      live.current=wait;setAuth(wait);
      if(!await radio.send(encrypted,"sync-"+token,link.addr)) throw Error("link");
    } catch {
      if(tokenId===generation.current) { lock();tell(badKey); }
    } finally {
      if(tokenId===generation.current) { setBusy(false);claimed.current=false; }
    }
  }

  function choose(addr:number) {
    request.current=null;searching(false);setManual(null);select(addr);review(null);tell("");
  }
  const routeHold=now<lastCheck+2500;
  async function checkRoutes() {
    if(!auth?.verified || !link || !ready || training || draft || claimed.current || busy ||
       request.current || page.current || routeHold)return;
    const token=challenge();
    const since=Date.now();
    request.current={token,dest:0,since};searching(true);markCheck(since);tell("");
    try{
      const encrypted=await auth.key.seal("ROUTES|"+token);
      if(request.current?.token!==token)return;
      if(!await current.current.radio.send(encrypted,"routes-"+token,link.addr))throw Error("link");
    }catch{
      if(request.current?.token===token){
        request.current=null;searching(false);tell("手元の局から経路を読み取れませんでした。");
      }
    }
  }
  async function lookup(dest:number) {
    if(!Number.isInteger(dest)||dest<1||dest>=65535||!ready||busy||claimed.current||request.current)return;
    choose(-1);
    if(training) {
      const found=dest===18 || dest===31;
      setManual({dest,links:found?2:-2,at:Date.now(),token:"practice",name:found?"訓練受付":""});
      select(dest);return;
    }
    if(!auth?.verified || !link)return;
    const token=challenge();
    request.current={token,dest,since:Date.now()};searching(true);
    try {
      const encrypted=await auth.key.seal("LOOKUP|"+dest+"|"+token);
      if(request.current?.token!==token)return;
      if(!await current.current.radio.send(encrypted,"desk-"+token,link.addr))throw Error("link");
    } catch {
      if(request.current?.token===token) {
        request.current=null;searching(false);tell("手元の局で受付番号を確認できませんでした。");
      }
    }
  }
  const pageHold=!auth?.verified || now<Math.max(lastPage,auth.since)+2500;
  async function readCache(next:boolean) {
    if(!ready||training||!link||!auth?.verified||busy||looking||pageHold||page.current)return;
    const token=challenge();
    const since=Date.now();
    page.current={token,since};load(true);cacheText("");setLastPage(since);
    try {
      const encrypted=await auth.key.seal("CACHE|"+token+"|"+(next?cursor:"0"));
      if(page.current?.token!==token)return;
      if(!await current.current.radio.send(encrypted,"cache-"+token,link.addr))throw Error("link");
    } catch {
      if(page.current?.token===token) {
        page.current=null;load(false);cacheText("手元の局に接続できません。");
      }
    }
  }
  const chain=useRef(Promise.resolve());
  useEffect(()=>{
    if(!auth || training || !id) return;
    const {key,token}=auth;
    const tokenId=generation.current;
    const frames=radio.mapFrames??[];
    for(const raw of frames) {
      if(handled.current.has(raw))continue;
      handled.current.add(raw);
      chain.current=chain.current.then(async()=>{
        if(tokenId!==generation.current) return;
        const plain=await key.open(raw);
        if(tokenId!==generation.current || !live.current) return;
        const at=Date.now();
        if(!live.current.verified) {
          const proof=plain.split("|");
          if(proof.length!==5 || proof[0]!=="READY" || proof[1]!==String(key.link.addr) ||
             proof[2]!==String(key.link.desk) || !/^[1-9]\d{9}$/.test(proof[3]) ||
             !fresh(+proof[3]*1000,at,15_000) || proof[4]!==token ||
             at-live.current.since>12_000) return;
          live.current={...live.current,verified:true};setAuth(live.current);tell("");return;
        }
        if(isTxStopped(plain,key.link)){
          // A transport reconnect or another READY cannot restore admission.
          // Keep the stop until a different station boot has been paired.
          blocked.current=key.link.boot;setStoppedBoot(key.link.boot);
          request.current=null;searching(false);review(null);tell("");
          showRoutes(null);select(0);setManual(null);return;
        }
        const opt=readChoice(plain,at);
        if(opt) {setSuggestion(old=>!old||old.at<=opt.at?opt:old);return;}
        const usage=readMeter(plain,at);
        if(usage) {setLevel(old=>!old||old.at<=usage.at?usage:old);return;}
        const read=page.current;
        if(read && at-read.since<=20_000) {
          const done=readPage(plain,read.token,at);
          if(done) {
            page.current=null;load(false);setCursor(done.cursor);
            cacheText(done.count?"手元の局から"+done.count+"件分の応答がありました。重複はまとめて表示します。":
              "手元の局にこの範囲の記録はありません。");
            return;
          }
        }
        const q=request.current;
        if(q && at-q.since<=12_000) {
          if(q.dest===0){
            const paths=readRoutes(plain,q.token,key.link,at);
            if(paths){
              request.current=null;searching(false);showRoutes(paths);
              setSuggestion(old=>!old||old.at<=paths.at?paths:old);
              return;
            }
          }
          const found=readDesk(plain,q.dest,q.token,at);
          if(found) {
            request.current=null;searching(false);setManual(found);select(found.dest);tell("");return;
          }
        }
        const p=readIncident(plain,at);
        if(p && p.src!==key.link.addr) {setRows(prev=>addIncident(prev,p,at));return;}
        const checked=readStatus(plain,at);
        if(!checked) return;
        progress(old=>{
          if(!old || old.boot!==key.link.boot || old.point.src!==key.link.addr || old.point.nonce!==checked.nonce ||
            old.point.at>checked.at+5000 || (old.checked && (old.checked.at>checked.at ||
            ["received","local","expired","refused"].includes(old.checked.state) ||
            (old.checked.state==="sent" && checked.state==="queued"))))return old;
          return {...old,checked};
        });
      }).catch(()=>{ /* data without an authenticated envelope cannot update the map */ });
    }
    if(handled.current.size>192) handled.current=new Set(frames);
  },[auth,id,radio.mapFrames,training]);
  useEffect(()=>{
    if(!result?.checked || !["queued","sent","received","local"].includes(result.checked.state))return;
    setRows(old=>addIncident(old,result.point,Date.now()));
  },[result]);
  function preview(kind:number) {
    tell("");
    if(!ready || !target || blocked.current===target.boot || delay || busy) return;
    const nonce=training?(++seq.current).toString(16).padStart(8,"0"):newMapNonce();
    const point=draftIncident(fix,kind,target,nonce,Date.now(),training);
    if(!point) {tell(newPosition);return;}
    review({point,to:target,manual:manual??undefined});
  }
  function sample() {
    if(!training) return;
    const n=++seq.current;
    const p:Incident={src:17,dest:18,kind:2,lat:26.5914,lng:127.9796,at:Math.floor(Date.now()/1000)*1000,
      drill:true,nonce:n.toString(16).padStart(8,"0")};
    setRows(prev=>addIncident(prev,p,Date.now()));
  }
  async function submit() {
    const tokenId=generation.current;
    if(!draft || claimed.current || delay || !ready || stopped) return;
    const {point:p,to}=draft;
    const valid=()=>blocked.current!==to.boot && current.current.ready && tokenId===generation.current &&
      (!draft.manual || fresh(draft.manual.at,Date.now(),45_000)) &&
      canSubmit(p,current.current.fix,current.current.target,to,Date.now());
    if(!valid()) {review(null);tell(newPosition);return;}
    setBusy(true); claimed.current=true; tell("");
    try {
      if(training && p.drill) {
        const at=Date.now();
        progress({point:p,started:at,boot:to.boot,checked:{nonce:p.nonce,at,hops:2,state:"received"}});
      } else {
        if(!auth?.verified || p.drill || training) return;
        const encrypted=await auth.key.seal((draft.manual?"MAPTO|"+draft.manual.token+"|":"")+pointText(p));
        if(!valid()) {if(tokenId===generation.current && blocked.current!==to.boot) tell(newPosition); return;}
        progress({point:p,started:Date.now(),boot:to.boot});
        if(!await current.current.radio.send(encrypted,"map-"+p.nonce,p.src)) throw Error("link");
        if(draft.manual && tokenId===generation.current) {setManual(null);select(-1);}
      }
    } catch {
      if(tokenId===generation.current) tell("局との通信が途切れ、送信結果を確認できません。");
    } finally {
      if(tokenId===generation.current) {review(null);setBusy(false);claimed.current=false;}
    }
  }
  return {link,id,ready,stopped,supported,waiting:!!auth&&!auth.verified,choice,alternate,staleChoice,
    routes,checkRoutes,routeHold,checkingRoutes:looking && request.current?.dest===0,
    meter,loading,cacheNotice,readCache,more:cursor!=="0",pageHold,
    target,rows:rows.filter(p=>fresh(p.at,now)),delay,busy,result,alert,draft,
    cancel:()=>review(null),pair,lock,clear,select:choose,lookup,manual,looking,
    preview,sample,submit};
}
export type IncidentModel=ReturnType<typeof useIncidentMap>;
