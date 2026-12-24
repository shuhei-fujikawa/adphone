import React, {useCallback, useEffect, useRef, useState} from "react";
import {Text,TextInput,View} from "react-native";
import {MapPinned,RadioTower,ScanLine,Send,ShieldCheck} from "lucide-react-native";
import {type Field} from "./field";
import {ageLabel, distance, type Fix} from "./geo";
import {gpsForIncident,ISSUES,mapKey,STATUS,type Incident} from "./incident";
import {type IncidentModel} from "./useIncidentMap";
import {StationScanner} from "./StationScanner";
import {Button, C, Notice, s} from "./ui";

function Unlock({model:m}:{model:IncidentModel}) {
  const [card,enter]=useState("");
  const [scanning,scan]=useState(false);
  const [failed,fail]=useState(false);
  const pair=useRef(m.pair);
  pair.current=m.pair;
  const read=useCallback((code:string)=>{scan(false);enter("");void pair.current(code);},[]);
  const cameraError=useCallback(()=>{scan(false);fail(true);},[]);
  useEffect(()=>{
    if(!scanning)return;
    const timer=setTimeout(cameraError,30_000);
    return ()=>clearTimeout(timer);
  },[scanning,cameraError]);
  if(m.waiting || m.busy) return <Notice>手元の局からの認証応答を待っています。</Notice>;
  return <View style={s.border}>
    <Text style={s.title}>手元の局 #{m.link?.addr} を確認</Text>
    <Text style={s.caption}>管理者から受け取った専用カードを使います。このカードは秘密です。他人への転送や公開は避けてください。</Text>
    {scanning?<><StationScanner onRead={read} onError={cameraError}/>
      <Button label="読み取りを中止" small tone="outline" onPress={()=>scan(false)}/></>:<>
      <Button label="専用カードのQRを読む" icon={ScanLine} tone="soft" onPress={()=>{enter("");fail(false);scan(true);}}/>
      {failed && <Notice tone="warning">読み取れませんでした。カメラの利用を許可するか、カードの文字列を入力してください。</Notice>}
      <TextInput accessibilityLabel="防災マップの専用コード" placeholder="ADPHONE-MAP/1/…"
        secureTextEntry autoCorrect={false} autoComplete="off" autoCapitalize="none" maxLength={112}
        value={card} onChangeText={enter} style={[s.body,s.border]}/>
      <Button label="専用コードで確認" disabled={!card.trim()} onPress={()=>read(card)}/>
    </>}
    <Text style={s.caption}>カードはこのページに保存しません。再接続時はもう一度確認が必要です。</Text>
  </View>;
}

function RadioLoad({model:m}:{model:IncidentModel}) {
  const level=m.meter;
  const disabled=m.loading || m.pageHold || m.busy || m.looking;
  return <View style={s.group}>
    {level && <>
      <Text style={s.title}>手元の局の通信量</Text>
      <Text style={s.body}>直近60秒の推定送信量　{level.used.toLocaleString("ja-JP")} / {level.budget.toLocaleString("ja-JP")} B</Text>
      <View style={{height:9,borderRadius:5,backgroundColor:"#deebea"}}>
        <View style={{height:9,borderRadius:5,backgroundColor:level.used/level.budget>=.6?"#a65110":C.teal,
          width:(100*level.used/level.budget+"%") as `${number}%`}}/>
      </View>
      <Text style={s.caption}>{new Date(level.at).toLocaleTimeString("ja-JP")} の集計　受領待ち {level.pending} 件　他局の記録 {level.records} 件</Text>
      <Text style={s.caption}>75秒以内に直接受信した局 {level.peers}（最大64局）。人数や現在の接続は分かりません。</Text>
      {level.used/level.budget>=.6 && <Text style={[s.caption,{color:C.red}]}>経路交換や不足分の取得を一時的に控えます。送信時間にも制限があります。</Text>}
    </>}
    <Text style={s.caption}>すでに届いた記録は、GPSを使わずに手元の局から12件ずつ読み直せます。LPWAへは送信しません。</Text>
    <View style={s.wrap}>
      <Button small tone="soft" label={m.loading?"読み込み中…":"この局の記録を読み直す"}
        disabled={disabled} onPress={()=>void m.readCache(false)}/>
      {m.more && <Button small tone="outline" label="さらに古い記録を読む"
        disabled={disabled} onPress={()=>void m.readCache(true)}/>}
    </View>
    {!!m.cacheNotice&&<Text accessibilityLiveRegion="polite" style={s.caption}>{m.cacheNotice}</Text>}
  </View>;
}

function ByNumber({model:m, training}:{model:IncidentModel;training:boolean}) {
  const [input,enter]=useState("");
  const desk=m.manual;
  const valid=/^[1-9]\d{0,4}$/.test(input) && Number(input)<65535;
  if(m.alternate!==-1 && !desk)return <Button small tone="outline" label="受付局を番号で指定" onPress={()=>m.select(-1)}/>;
  return <View style={s.group}>
    <Text style={s.caption}>{training?"訓練用の受付局は #18 と #31 です。":
      "手元の局の名簿を照会します。番号を指定しても無線へは送信されません。"}</Text>
    <TextInput accessibilityLabel="受付局の番号" placeholder="受付局番号 1〜65534" keyboardType="number-pad"
      autoCorrect={false} autoComplete="off" maxLength={5} value={input} editable={!m.looking && !m.busy}
      onChangeText={value=>{enter(value);if(desk)m.select(-1);}} style={[s.body,s.border]}/>
    <View style={s.row}>
      <Button small grow tone="soft" label={m.looking?"照会中":"番号を照会して選ぶ"}
        disabled={!valid || m.looking || m.busy} onPress={()=>void m.lookup(Number(input))}/>
      <Button small tone="outline" label="指定をやめる" disabled={m.busy}
        onPress={()=>{enter("");m.select(0);}}/>
    </View>
    {desk && desk.links!==-2 && !m.staleChoice && <Notice>
      受付局 #{desk.dest} {desk.name} を選択中。{desk.links===-1?
        "経路は未確認です。送信後、最長3分探索します。":desk.links===0?
        "手元の受付局に記録します。":"照会時の経路は中継"+(desk.links-1)+"回です。"}
    </Notice>}
  </View>;
}

function RouteReview({model:m}:{model:IncidentModel}){
  if(!m.link || m.manual || m.alternate===-1)return null;
  const r=m.routes, primary=m.link.desk;
  const describe=(n:number)=>n===0?"手元の局で受付":n===1?"直接届く候補":n<0?"経路は未確認":"中継"+(n-1)+"回の候補";
  return <View style={s.group}>
    <Button small tone="soft" icon={RadioTower} label={m.checkingRoutes?"経路を確認中…":"手元の局で経路を確認"}
      disabled={m.routeHold||m.looking||m.busy||m.loading} onPress={()=>void m.checkRoutes()}/>
    {r?<View accessibilityLiveRegion="polite" style={s.group}>
      <Text style={s.body}>指定の受付局 #{primary}　{describe(r.primaryLinks)}</Text>
      {!!r.dest && r.dest!==primary&&<Text style={s.body}>別の受付局 #{r.dest}　{describe(r.links)}</Text>}
      <Text style={s.caption}>{new Date(r.at).toLocaleTimeString("ja-JP")} 時点の経路情報です。移動や混雑で届かない場合があります。</Text>
    </View>:<Text style={s.caption}>GPSは不要です。手元の局が覚えた経路を読みます。LPWAへの送信はありません。</Text>}
  </View>;
}

type Props={model:IncidentModel;field:Field;training:boolean;now:number;fix:Fix|null;
  connect():void;see(p:Incident):void;avoid(p:Incident):void;};
export function IncidentPanel({model:m,field,training,now,fix,connect,see,avoid}:Props) {
  const [count,limit]=useState(5);
  const [filter,selectFilter]=useState(0);
  const can=gpsForIncident(fix,now,training);
  const shown=m.rows.filter(p=>!filter || p.kind===filter);
  const alternate=m.choice && !!m.choice.dest && m.choice.dest!==m.link?.desk ? m.choice:null;
  const result=m.result, checked=result?.checked;
  const posted=m.draft?.point;
  return <View style={s.stack}>
    <View style={s.group}>
      <Text style={s.heading}>防災マップ　<Text style={{color:C.teal}}>{m.rows.length} 件</Text></Text>
      <Text style={s.caption}>直近15分の投稿です。内容・安全性は未確認です。自治体や現場の案内に従い、避難を優先してください。</Text>
    </View>
    {training?<View style={s.group}>
      <Notice tone="warning">訓練用の架空の地点です。GPSの取得や実際の送信は行いません。</Notice>
      <Button tone="soft" icon={RadioTower} label="他局から通行不能の報告を受け取る" onPress={m.sample}/>
    </View>:!m.supported?<Notice tone="warning">実機連携はWeb BluetoothとWeb Cryptoが使えるHTTPS版で試してください。訓練はこのまま利用できます。</Notice>:
    !m.link?<View style={s.group}>
      <Notice>通信には防災マップ対応の局が必要です。スマホは手元の局にBluetoothで接続し、局同士はLPWAで中継します。</Notice>
      {field.radio.connection==="connected" && <Notice tone="warning">局の設定を確認してください。専用モード routing=map が必要です。</Notice>}
      <Button label="アドフォンの接続へ" icon={RadioTower} onPress={connect}/>
    </View>:!m.ready?<Unlock key={m.id} model={m}/>:<View style={s.group}>
      {m.stopped?<Notice tone="warning">局 #{m.link.addr} はLPWA送信を停止しています。送信量を記録できません。受信と記録の読み直しは利用できます。管理者に点検を依頼してください。</Notice>:
        <Notice icon={ShieldCheck} tone="good">手元の局 #{m.link.addr} を確認しました。LPWAの到達は報告ごとに確認します。</Notice>}
      <Button label="この接続の鍵を忘れる" tone="outline" small onPress={m.lock}/>
    </View>}
    {!training && field.locating && (!m.ready || !m.link || m.stopped) &&
      <Button small tone="outline" label="GPSを止める" onPress={field.gps}/>}
    {!!m.alert && <Notice tone="warning">{m.alert}</Notice>}
    {result && <View style={s.group} accessibilityLiveRegion="polite">
      <Notice tone={checked?.state==="received" || checked?.state==="local"?"good":"warning"}>
        {training?"訓練　":""}{ISSUES[result.point.kind-1].name} → #{result.point.dest}　{m.stopped && result.boot===m.link?.boot && (!checked || ["queued","sent"].includes(checked.state))?"送信停止中。受付局の受領は未確認です":checked?
          (now-result.started>185_000 && ["queued","sent"].includes(checked.state)?STATUS.expired:STATUS[checked.state]):
          now-result.started>12_000?"局の受付を確認できません":"手元の局へ送信中"}
        {checked?.state==="received"?"（中継"+Math.max(0,checked.hops-1)+"回）":""}
      </Notice>
      <Text style={s.caption}>受領は局からの返事です。人が読んだか、全員に届いたかは分かりません。</Text>
    </View>}
    {m.ready && m.link && !m.stopped && <View style={s.border}>
      <Text style={s.title}>現在地から報告</Text>
      {!training && <View style={s.group}>
        <Text style={s.caption}>{can?"GPSの精度 約"+Math.ceil(fix!.accuracy)+" m":
          "直近15秒、精度30 m以内のスマホの位置が必要です。手動の出発点は送れません。"}</Text>
        {!!field.problem && <Text style={[s.caption,{color:C.red}]}>{field.problem}</Text>}
        <Button small tone="outline" label={field.locating?"GPSを止める":"GPSで位置を取得"} onPress={field.gps}/>
      </View>}
      {posted?<View style={s.group}>
        <Text style={s.title}>{ISSUES[posted.kind-1].name} を受付局 #{posted.dest} {m.draft?.manual?.name}へ</Text>
        <Text style={s.body}>緯度 {posted.lat.toFixed(4)}　経度 {posted.lng.toFixed(4)}</Text>
        <Text style={s.caption}>{new Date(posted.at).toLocaleTimeString("ja-JP")} の位置・種類・時刻・局番号を共有します。中継する登録局や、情報を取り寄せた他の利用者も読めます。送った情報は取り消せません。</Text>
        <Button label={training?"訓練で送信":"この位置をLPWAで送信"} icon={Send} onPress={()=>void m.submit()} disabled={m.busy || !can}/>
        <Button label="送信をやめる" small tone="outline" onPress={m.cancel}/>
      </View>:<>
        <Text style={s.eyebrow}>送り先を確認</Text>
        {!training && <RouteReview model={m}/>}
        <Button small label={"指定の受付局 #"+m.link.desk} selected={!m.alternate}
          tone={m.alternate?"outline":"navy"} onPress={()=>m.select(0)}/>
        {alternate && <Button small label={"別の受付局 #"+alternate.dest+" ・中継候補"+Math.max(0,alternate.links-1)+"回"}
          selected={!m.manual && m.alternate===alternate.dest} tone={!m.manual && m.alternate===alternate.dest?"navy":"outline"} onPress={()=>m.select(alternate.dest)}/>}
        {alternate && !m.manual && <Text style={s.caption}>ほかの受付でも対応できる報告なら、別の受付を選べます。最初の担当への転送は保証されません。</Text>}
        <ByNumber key={m.id} model={m} training={training}/>
        {m.looking?null:m.staleChoice?<Notice tone="warning">{m.manual?.links===-2?
          "この番号は受付局の名簿にありません。":m.manual?"照会から時間が経ちました。番号をもう一度確認してください。":
          "次の報告の送り先を選んでください。"}</Notice>:m.manual?null:
          <Text style={s.caption}>{m.choice?.dest===m.target?.desk?"把握した経路の中で中継回数が最小の候補です。":
            "指定した局を宛先にします。道中で通信が途切れたときは送信開始から最長3分、経路を探して再試行します。"}</Text>}
        <View style={s.wrap}>{ISSUES.map((issue,i)=><Button key={issue.name} small tone="outline" label={issue.name}
          onPress={()=>m.preview(i+1)} disabled={!can||m.staleChoice||!!m.delay||m.busy}/>)}</View>
        <Text style={s.caption}>{m.delay?"次の報告まであと"+m.delay+"秒":"種類を選ぶと、送信する位置を確認できます。"}</Text>
      </>}
    </View>}
    {!training && m.ready && <RadioLoad model={m}/>}
    <View style={s.group}>
      <Text style={s.title}>投稿一覧</Text>
      {!m.rows.length && <Text style={s.caption}>表示できる投稿がありません。報告がなくても危険な場所があります。</Text>}
      {(m.rows.length>4 || !!filter) && <View style={s.wrap}>
        {["すべて",...ISSUES.map(i=>i.name)].map((name,i)=><Button key={name} label={name} small
          selected={i===filter} tone={i===filter?"navy":"outline"} onPress={()=>{selectFilter(i);limit(5);}}/>)}
      </View>}
      {shown.map((p,i)=>i>=count?null:<View key={mapKey(p)} style={s.border}>
        <View style={s.row}>
          <Text style={[s.title,s.fill,{color:ISSUES[p.kind-1].color}]}>{ISSUES[p.kind-1].name}　{p.own?"自局":"#"+p.src}</Text>
          <Text style={s.caption}>{ageLabel(Math.min(p.at,now),now)}</Text>
        </View>
        <Text style={s.caption}>{p.lat.toFixed(4)}　{p.lng.toFixed(4)}
          {can?"　直線で約"+Math.round(distance(fix!,p))+" m":""}</Text>
        {!p.own && <Text style={s.caption}>受付局 #{p.dest} 宛ての地図情報です。送信者に受領の返事が届いたかは分かりません。</Text>}
        <View style={s.row}>
          <Button small grow tone="soft" icon={MapPinned} label="地図で見る" onPress={()=>see(p)}/>
          {p.kind!==5 && <Button grow small tone="outline" label="周囲40 mを避ける" onPress={()=>avoid(p)}/>}
        </View>
      </View>)}
      {shown.length>count && <Button small tone="outline" label="さらに投稿を表示" onPress={()=>limit(count+10)}/>}
      {m.rows.length>0 && <>
        <Text style={s.caption}>回避は自分の経路だけに反映し、「避難先」で解除できます。投稿が消えても手動の回避は残ります。</Text>
        <Button label="防災の記録と接続の鍵を消す" small tone="outline" onPress={m.clear}/>
      </>}
    </View>
    <Text style={s.caption}>受信した地点を地図に重ねます。道路の範囲外でも投稿の座標は確認できます。圏外での再表示には事前の地図保存が必要です。</Text>
  </View>;
}
