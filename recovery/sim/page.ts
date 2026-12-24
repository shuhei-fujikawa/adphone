import { coords, epoch, frame, scenes, type Scene } from "./model";
import { METRES, onPath, type Point } from "../geo";
import { stationEvidence, STATION_CELL } from "../station";
import probes from "../../docs/station-probes.json";

const $=<T extends HTMLElement=HTMLElement>(id:string)=>document.getElementById(id) as T;
const action=(id:string,fn:()=>void)=>{ $(id).onclick=fn; };
const content=(id:string,s:string)=>{ $(id).textContent=s; };
const select=$<HTMLSelectElement>("scene"), truth=$<HTMLInputElement>("truth");
const slider=$<HTMLInputElement>("timeline");
const modal=$<HTMLDialogElement>("sender");
const hosted=location.protocol!=="file:";
$("parent").hidden=$("copyLink").hidden=!hosted;
const descriptions:Record<Scene,string>={
  local:"50 mずつ3回進み、通信を試してみましょう。局の場所を知らなくても、道沿いの観測区画が手がかりになります。",
  mobile:"局17は最初の共有後に北へ移動します。更新が届くまでは以前の区画が残ります。局の位置を表示して比べられます。",
  closed:"通行止めを避けるために道が変わりました。通行止めと重なる区画は案内しません。",
  offline:"位置共有が届いていません。記録がなくても局が近くにいる場合があります。",
  poor:"共有側の測位誤差は62 m。30 mを超えるため、観測区画を作成しません。",
  old:"測位から4分経過した記録は表示しません。新しい記録が届くまで道だけを表示します。",
  interrupted:"近くの局には接続できても、その先の中継区間が切れています。通信結果を比べてみましょう。",
  code:"出発時に、顔を合わせた人から局17の記録を受け取った設定です。グループからの更新はありません。",
};
for(const [key,label] of Object.entries(scenes))select.add(new Option(label,key));
let scene:Scene="local", step=0, slow=false, result=false;
let timer:number|undefined;
const isScene=(s:string):s is Scene=>Object.prototype.hasOwnProperty.call(scenes,s);
function play(on:boolean) {
  window.clearInterval(timer);timer=undefined;
  if(on) timer=window.setInterval(()=>advance(5),350);
  $("play").setAttribute("aria-label",on?"歩行を一時停止":"歩行を再生");
  $("playMark").setAttribute("href",on?"#stopIcon":"#playIcon");
}
function setScene(key:Scene){
  play(false);scene=key;step=0;result=false;select.value=scene;truth.checked=false;render();
}
function reset(){play(false);step=0;result=false;render();}
function advance(amount:number) {
  step+=amount;
  result=false;
  render();
}
const points=(path:Point[])=>path.map(p=>{const q=coords(p);return q.x.toFixed(1)+","+q.y.toFixed(1);}).join(" ");
const stroke=(path:Point[],color:string,w:number,extra="")=>'<polyline points="'+points(path)+'" stroke="'+color+'" stroke-width="'+w+'" fill="none" stroke-linejoin="round" stroke-linecap="round" '+extra+'/>';
function render() {
  const f=frame(scene,step,slow), end=Math.ceil(f.route.length), goal=f.remaining.length<.1;
  step=goal?end:Math.max(0,Math.round(f.step));
  if(goal)play(false);
  slider.max=String(end);
  slider.value=String(step);
  slider.setAttribute("aria-valuetext",step+" m / "+end+" m");
  $<HTMLButtonElement>("step").disabled=goal;
  $<HTMLButtonElement>("play").disabled=goal;
  $("normal").setAttribute("aria-pressed",String(!slow));
  $("slow").setAttribute("aria-pressed",String(slow));
  content("walked",step+" m");
  content("rest",goal?"到着":Math.max(1,Math.round(f.remaining.length))+" m");
  $("step").querySelector("span")!.textContent=goal?"到着済み":f.remaining.length<50?"終点まで進む":"50 m 進む";
  content("elapsed",Math.floor(f.seconds/60)+"分 "+String(f.seconds%60).padStart(2,"0")+"秒");
  content("note",descriptions[scene]);
  $("copyResult").textContent="";
  $("url").hidden=true;
  const spot=coords(f.pos);
  const front=coords(onPath(f.route.path,Math.min(f.step+3,f.route.length)));
  const angle=goal?0:Math.atan2(front.x-spot.x,spot.y-front.y)*180/Math.PI;
  $("walker").setAttribute("transform","translate("+spot.x+" "+spot.y+") rotate("+angle+")");
  $("startText").style.display=step>6?"none":"";
  $("closure").innerHTML=f.blocks.map(b=>{
    const p=coords(b);
    return '<g transform="translate('+p.x+' '+p.y+')"><circle r="23" fill="#c13725" fill-opacity=".14" stroke="#bf3a29" stroke-width="2" stroke-dasharray="5 3"/><circle r="12" fill="#b52b1f" stroke="white" stroke-width="2"/><path d="M-7 0H7" stroke="white" stroke-width="4"/><text text-anchor="middle" y="41" font-size="14" font-weight="700" fill="#9c291a" stroke="white" stroke-width="4" paint-order="stroke">通行止め</text></g>';
  }).join("");
  const h=f.hint;
  if(h) {
    const q=coords(h.station), size=METRES*STATION_CELL;
    $("cells").innerHTML='<g transform="translate('+(q.x-size/2)+' '+(q.y-size/2)+')"><rect width="'+size+'" height="'+size+'" rx="5" fill="#9d70e5" fill-opacity=".25" stroke="#694399" stroke-width="2.4" stroke-dasharray="6 4"/><rect x="3" y="4" width="77" height="22" rx="5" fill="#604588"/><text x="41" y="20" fill="white" font-size="13" font-weight="700" text-anchor="middle">観測区画</text></g>';
  } else $("cells").replaceChildren();
  $("path").innerHTML=stroke(f.route.path,"#77959d",4,'stroke-dasharray="3 6"')+
    (h?stroke(h.points,"#7953b2",15):"")+stroke(f.remaining.path,"white",10)+stroke(f.remaining.path,"#245fc9",6);
  $("answer").hidden=!truth.checked;
  $("reveal").innerHTML=truth.checked?f.stations.map(({station,place})=>{
    const {x,y}=coords(place);
    return '<g transform="translate('+x+' '+y+')"><circle r="25" fill="#e5872f" fill-opacity=".18" stroke="#9b4f09" stroke-width="1.8" stroke-dasharray="3 3"/><rect x="-11" y="-11" width="22" height="22" fill="#874206" stroke="white" stroke-width="2" rx="5"/><text text-anchor="middle" fill="white" y="4" font-size="12" font-weight="700">'+station+'</text></g>';
  }).join(""):"";
  let mode="empty", title="", info="";
  if(result){
    const probe=scene==="interrupted"?probes.split:probes.linked;
    if(!f.near){
      mode="warn";title="近くの局を発見できません";
      info="仮想局が25 m以内にありません。電波を探して迂回せず、避難を優先します。";
    }else if(probe.ack_s===null){
      mode="warn";title="局"+f.near.station+"に接続・応答なし";
      info="中継先が途絶。60秒の仮想試験で宛先の局から応答を確認できませんでした。";
    }else{
      mode="success"; title="相手局から応答あり";
      info="局"+f.near.station+"に接続し、1局を中継。仮想試験では約"+probe.ack_s.toFixed(1)+"秒で応答が返りました。";
    }
  }else if(goal) {
    mode="success";title="高台の広場に到着";
    info="訓練の終点です。別の状況に切り替えて、案内と通信結果を比べられます。";
  }else if(h){
    mode="hint";title=h.distance<5?"観測区画を通過中":"道沿い約"+Math.max(10,Math.round(h.distance/10)*10)+" m先に観測区画";
    const kind=h.station.via==="code"?"の手渡し情報":h.station.ack?"と接続し、他局も応答":"とBluetooth接続のみ";
    info="局"+h.station.station+kind+"（"+f.age+"秒前）。現在の接続は未確認です。";
  }else{
    title="道沿いに新しい手がかりなし";
    info=scene==="mobile" && f.seconds>=120?"局17の観測区画が変わりました。避難経路はそのままです。":scene==="closed"?"通行止めを避ける経路です。局のある方向には曲がりません。":"局の記録を探して待たず、青い経路で避難を続けます。";
  }
  $("cue").dataset.state=mode;
  content("headline",title);content("explain",info);
  content("count",f.rows.length+"局・4分未満");
  $("records").replaceChildren();
  if(!f.rows.length) {
    const p=document.createElement("p");p.textContent="有効な記録はありません。";$("records").append(p);
  }
  for(const row of f.rows) {
    const el=document.createElement("div");el.className="row";
    const src=row.via==="code"?"手渡し・未確認":row.pattern==="changed"?"区画が変化":row.pattern==="repeated"?"同じ区画で再観測":stationEvidence(row);
    el.innerHTML="<b>局"+row.station+"</b><span>"+src+"</span><small>"+Math.round((epoch+f.seconds*1000-row.at)/1000)+"秒前</small>";
    $("records").append(el);
  }
}
select.onchange=()=>{ if(isScene(select.value)) setScene(select.value); };
truth.onchange=render;
slider.oninput=()=>{play(false);step=Number(slider.value);result=false;render();};
action("play",()=>play(!timer));
action("restart",reset);
action("step",()=>{play(false);advance(50);});
action("probe",()=>{play(false);result=true;render();});
action("normal",()=>{play(false);slow=false;result=false;render();});
action("slow",()=>{play(false);slow=true;result=false;render();});
action("sendDemo",()=>{
  play(false); $("confirm").hidden=true; $("measure").hidden=false;
  content("size","未確定");content("precision","未取得");modal.showModal();
});
action("measure",()=>{
  content("precision","仮の誤差 9 m"); content("size","約100 m四方");
  $("measure").hidden=true;$("confirm").hidden=false;$("group").focus();
});
action("group",()=>{modal.close();slow=false;setScene("local");});
action("qr",()=>{modal.close();slow=false;setScene("code");});
action("cancel",()=>modal.close());
action("copyLink",async()=>{
  play(false);
  const url=new URL(location.pathname,location.origin);
  url.hash=[scene,step,slow?1:0,truth.checked?1:0].join("/");
  try{await navigator.clipboard.writeText(url.href);content("copyResult","訓練の条件と距離をコピーしました。");}
  catch{
    const box=$<HTMLInputElement>("url");box.value=url.href;box.hidden=false;box.focus();box.select();content("copyResult","下のURLをコピーしてください。");
  }
});
function load(){
  play(false);result=false;
  const m=/^#([a-z]+)\/(\d{1,3})\/([01])\/([01])$/.exec(location.hash);
  scene=m&&isScene(m[1])?m[1]:"local";step=m?Number(m[2]):0;
  slow=m?.[3]==="1"; truth.checked=m?.[4]==="1";
  select.value=scene;render();
}
window.addEventListener("hashchange",load);
document.addEventListener("visibilitychange",()=>{if(document.hidden)play(false);});
load();
