import React,{useState} from "react";
const labels={
  city1000:"1,000局・地区内と市域の移動",extra1000:"1,000局・受付を64局に増やす",
  free1000:"1,000局・市域を自由に移動",blind1000:"1,000局・自由移動で受付16局",
  all1000:"1,000局・984人の集中投稿",rush1000:"1,000局・5件ずつ同時投稿",
  one1000:"1,000局・同じ1件を共有",town4096:"4,096局・市域を自由に移動",
  wards4096:"4,096局・地区ごとに移動受付",notice4096:"4,096局・同じ1件を共有",
  walk100:"100局・移動する受付1局",crowd256:"256局・350 m四方に密集"
};
const names={map:"個別の問合せのみ",quiet:"指定受付を維持",auto:"別の受付も選択可",group:"従来の一斉送信",direct:"直接送信のみ",
  retain:"担当への経路を優先",
  hints:"候補を追加・指定先",best:"候補を追加・別の受付も可",paced:"間隔を調整",choice:"間隔を調整・別の受付も可",
  gradient:"残り中継数を共有",compact:"短縮形式で経路を共有",eleven:"短縮形式・上限10中継",
  fast:"最初の1件を優先",fastauto:"最初の1件を優先・別受付可",
  lean:"同じ情報の再確認を抑制",leanchoice:"再確認を抑制・別受付可",
  invited:"指名された局が先に照会",priority:"指定先と初回受信を優先",
  dense:"密集時に定期送信を抑制",densechoice:"密集時の抑制・別受付可"};
const comparisons=[
  ["desk","担当と別の受付局",["quiet","retain","auto"]],
  ["fixed","指定先と周囲の受信",["quiet","compact","priority"]],
  ["path","指定先への経路探索",["quiet","gradient","compact","eleven"]],
  ["choices","複数の経路を交換",["quiet","hints","auto","best"]],
  ["pull","最初の1件を優先",["quiet","fast","lean","invited"]],
  ["pullany","最初の1件・別受付可",["auto","fastauto","leanchoice"]],
  ["crowding","密集時の送信を抑制",["quiet","dense","auto","densechoice"]],
  ["legacy","直接・個別・一斉送信",["quiet","direct","map","group"]],
];
const fmt=v=>v.toLocaleString("ja-JP",{maximumFractionDigits:1});
const uniq=a=>Array.from(new Set(a));
function Bar({value,total,color,label}){
  return <div className="bar"><div><span>{label}</span><strong>{fmt(value)} / {fmt(total)}</strong></div>
    <div className="track"><div style={{width:(100*value/total)+"%",background:color}}/></div></div>;
}
function Walkers({records}){
  if(!records.length || !records.every(row=>row.walkers))return null;
  return <div className="walkers">
    {["local","city"].map(scope=>{
      const sum=k=>records.reduce((a,r)=>a+r.walkers[scope][k],0);
      return <div key={scope}>
        <Bar label={scope==="local"?"地区内を移動":"市域全体を移動"}
          total={sum("posts")} value={sum("desk180")} color={scope==="local"?"#2364b5":"#805a0a"}/>
        <p className="fine">うち受領証 {fmt(sum("ack180"))} 件。宛先の変更は {fmt(sum("switched"))} 件です。</p>
      </div>;
    })}
  </div>;
}
function RouteComparison({records}){
  if(!records.length || records.some(r=>!r.distance))return null;
  const sum=k=>records.reduce((n,r)=>n+r.distance[k],0);
  const total=sum("total"), compared=sum("compared");
  return <>
    <p className="fine">3分以内に個別経路で届いた{fmt(total)}件の、無線区間の合計距離は平均{fmt(sum("length")/total)} mでした。取り寄せによる到達は除きます。</p>
    {compared>0&&<>
      <Bar label="最少の中継回数" value={sum("links")} total={compared} color="#2364b5"/>
      <Bar label="最短の合計距離" value={sum("meters")} total={compared} color="#007268"/>
      <p className="fine">届いた試行の送信開始時点で、平均受信電力が全区間で足りた{fmt(compared)}件を比較しました。最短との差は平均{fmt(sum("added")/compared)} mです。徒歩の距離は別に計算します。</p>
    </>}
  </>;
}
function MultiRun({records}){
  if(records.length<2)return null;
  const sum=k=>records.reduce((n,r)=>n+r[k],0);
  const one=records[0].posts===1;
  const total=one?sum("nodes")-records.length:sum("posts");
  return <details className="measure aggregate">
    <summary>共通の{records.length}配置を合計する</summary>
    <p className="fine">配置 {records.map(r=>r.seed).join("、")} の延べ{fmt(total)}{one?"局（各送信元を除く）":"件"}を集計しました。</p>
    {one?<><Bar label="1分以内に受信" value={sum("receivers60")} total={total} color="#466989"/>
      <Bar label="3分以内に受信" value={sum("receivers180")} total={total} color="#2364b5"/>
      <Bar label="約15分以内に受信" value={sum("receivers")} total={total} color="#007268"/>
      <p className="fine">約15分後も延べ {fmt(total-sum("receivers"))} 局で未受信でした。</p></>:
      <><Bar label="3分以内に到達" value={sum("desk180")} total={total} color="#2364b5"/>
        {records[0].mode!=="group"&&<Bar label="受領証が帰着" value={sum("ack180")} total={total} color="#007268"/>}
        <p className="fine">宛先の変更は {fmt(sum("switched"))} 件です。</p>
        <h3>他の局の報告を受け取れた局</h3>
        <Bar label="3分以内に1件以上" value={sum("receivers180")} total={sum("nodes")} color="#2364b5"/>
        <Bar label="試験終了までに全件" value={sum("all_pairs")} total={sum("nodes")} color="#007268"/>
        <p className="fine">受信件数は全局の合計で延べ {fmt(sum("pairs"))} 件です。同じ局での重複は除いています。</p>
        {records[0].walkers&&<><h3>移動範囲別の3分以内の到達</h3><Walkers records={records}/></>}
        {records.every(r=>r.distance)&&<><h3>全{records.length}配置で届いた経路の検算</h3><RouteComparison records={records}/></>}</>}
    <p className="fine">合計 {fmt(sum("tx"))} 回の送信のうち全局宛ては {fmt(sum("all_addr"))} 回です。</p>
  </details>;
}
function ReceptionTimes({timing:t}){
  if(!t)return null;
  const elapsed=n=>n==null?"未達":Math.floor(n/60)+"分"+String(n%60).padStart(2,"0")+"秒";
  return <details className="measure timing">
    <summary>半数・9割・全局への到達時間</summary>
    <p className="fine">送信元を除く {fmt(t.listeners)} 局のうち、受け取れなかった局も分母に含めます。</p>
    <dl>{[50,90,99,100].map(pct=>
      <div key={pct}><dt>{pct===100?"全局":pct+"%"}に到達</dt><dd>{elapsed(t["t"+pct+"_s"])}</dd></div>)}
    </dl>
    <Bar label="5分以内に受信" value={t.n300} total={t.listeners} color="#2364b5"/>
    <Bar label="10分以内に受信" value={t.n600} total={t.listeners} color="#007268"/>
    <p className="fine">秒未満を切り上げた値です。14分59秒で観測を終えています。</p>
  </details>;
}
function Comparator({row:r,records}){
  const one=r.posts===1;
  const audit=r.distance;
  const hasReceipt=r.mode!=="group";
  return <section className="report" data-mode={r.mode}>
    <div className="caseTitle"><h2>{names[r.mode]}</h2><small>{r.desks} 受付局</small></div>
    {one?<><Bar label="1分以内に受信した局" value={r.receivers60} total={r.nodes-1} color="#466989"/>
      <Bar label="3分以内に受信した局" value={r.receivers180} total={r.nodes-1} color="#2364b5"/>
      <Bar label="約15分以内に受信した局" value={r.receivers} total={r.nodes-1} color="#007268"/></>:
      <>
      <Bar label="3分以内に受付局へ到達" value={r.desk180} total={r.posts} color="#2364b5"/>
      {hasReceipt?<Bar label="3分以内に受領証が戻った" value={r.ack180} total={r.posts} color="#007268"/>:
        <p>比較用の一斉送信には受領証がありません。</p>}
      </>}
    {r.timing&&<ReceptionTimes timing={r.timing}/>}
    <dl>{[
      ...(one?[["約15分後も未受信",fmt(r.nodes-1-r.receivers)+" 局"]]:[]),
      ...(one?[["受付局へ3分以内に到達",r.desk180?"到達":"未達"],
        ...(hasReceipt?[["受領証が3分以内に帰着",r.ack180?"確認済み":"未確認"]]:[])]:
        [["当初の担当から宛先を変更",fmt(r.switched)+" 件"]]),
      ["無線の全送信回数",fmt(r.tx)+" 回"],
      ["うち全局宛て",fmt(r.all_addr)+" 回"],
      ["全局の推定送信量",fmt(r.wire_bytes/1024)+" KiB"],
      ...(r.budget60?[["1局の最大送信量／60秒",fmt(r.peak_bytes60)+" B"],
        ["上限で見送った送信",fmt(r.blocked)+" 回"],["1局の平均累計",fmt(r.mean_total)+" B"]]:[]),
      ["全局の送信時間の合計",fmt(r.air_s)+" 秒"],
      ["1局の最大送信時間／60秒",fmt(r.peak60_s)+" 秒"],
      ["最大フレームの長さ",fmt(r.max_raw+10)+" B"],
      ...(!one?[["3分以内に他局の投稿を1件以上受信",fmt(r.receivers180)+" 局"],
        ["終了までに1件以上受信",fmt(r.receivers)+" 局"],["終了までに他局の全投稿を受信",fmt(r.all_pairs)+" 局"],
        ["受信した延べ件数",fmt(r.pairs)+" 件"]]:[]),
    ].map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
    {r.walkers&&<details className="measure breakdown">
      <summary>移動範囲別の3分以内の到達</summary>
      <Walkers records={[r]}/>
    </details>}
    <MultiRun records={records}/>
    {audit?<details className="measure">
      <summary>届いた経路の距離と中継回数</summary>
      <RouteComparison records={[r]}/>
    </details>:r.viable>0 && <p className="fine">投稿時点で経路全体を把握した {r.known} 件のうち、平均電力でつながると判定した {r.viable} 件を採点。{r.shortest} 件が最少中継回数と一致しました。</p>}
  </section>;
}
function ShareTrial({href}){
  const [status,show]=useState("");
  async function copy(){
    try{
      await navigator.clipboard.writeText(href);
      show("done");
    }catch{show("manual");}
  }
  return <div className="shareTrial">
    <button onClick={copy}>この条件のURLをコピー</button>
    <span role="status" className="fine">{status==="done"?"コピーしました":status==="manual"?"下のURLを選んでコピーしてください。":""}</span>
    {status==="manual"&&<input aria-label="試験条件のURL" value={href} readOnly onFocus={e=>e.currentTarget.select()}/>}
  </div>;
}
function Overview({ordered,records,common,combined,toggle,href}){
  const many=common.length>1;
  const total=many&&combined;
  const one=ordered[0].posts===1;
  return <section className="overview" aria-label="通信方式の比較">
    <div className="comparisonTop">
      <h2>{one?"3分以内に受信した局":"3分以内に受付に届いた報告"}</h2>
      {many&&<button aria-pressed={total} onClick={toggle}>{total?"選択中の配置で見る":common.length+"配置をまとめる"}</button>}
    </div>
    <p className="fine">{total?"配置 "+common.join("・")+" の合計":"配置 "+ordered[0].seed}　{one?"送信元は除きます":"受領証の有無を問いません"}</p>
    <div className="quickList">{ordered.map(r=>{
      const trials=total?records(r):[r];
      const sum=k=>trials.reduce((a,t)=>a+t[k],0);
      const denominator=one?sum("nodes")-trials.length:sum("posts");
      const value=sum(one?"receivers180":"desk180");
      return <div className="quickRow" key={r.mode} data-trial={r.mode}>
        <div className="quickTitle"><b>{names[r.mode]}</b><strong>{value<denominator&&100*value/denominator>99.95?"99.9%超":fmt(100*value/denominator)+"%"}</strong></div>
        <div className="track"><div style={{width:(100*value/denominator)+"%",background:"#007268"}}/></div>
        <span>{fmt(value)} / {fmt(denominator)}{one?" 局":" 件"}　総送信 {fmt(sum("tx"))} 回</span>
        <span>{one?"約15分後も未受信 "+fmt(denominator-sum("receivers"))+" 局":
          "宛先変更 "+fmt(sum("switched"))+" 件　受領証 "+(r.mode==="group"?"対象外":fmt(sum("ack180"))+" 件")}</span>
        {!one&&ordered.some(v=>v.mode==="priority")&&<>
          <span>3分以内に他局の報告を受信 {fmt(sum("receivers180"))} / {fmt(sum("nodes"))} 局</span>
          <span>終了までの受信は延べ {fmt(sum("pairs"))} 件</span>
        </>}
      </div>;
    })}</div>
    {total&&<p className="fine">下の詳細は選択中の配置です。各方式の「共通の{common.length}配置を合計する」から合計の内訳を開けます。</p>}
    {location.protocol!=="file:"&&<ShareTrial key={href} href={href}/>}
  </section>;
}
const profile=r=>r.sf+"-"+r.radius;
export function Study({rows,caps,Select,Download,query=""}){
  const params=new URLSearchParams(query);
  const cap=["1024","2048","4096"].find(n=>n===params.get("budget"));
  const [limit,limitMode]=useState(Boolean(cap));
  const [budget,setBudget]=useState(cap||"2048");
  const [comparison,compare]=useState(params.get("compare")||"desk");
  const [combined,combine]=useState(params.get("total")==="1");
  const source=limit?caps:rows;
  const cases=Object.keys(labels).filter(k=>source.some(r=>r.case===k));
  const [area,choose]=useState(params.get("case")||"town4096");
  const name=cases.includes(area)?area:cases[0];
  const [wanted,change]=useState(params.get("radio")||"7-200");
  const [seed,pick]=useState(params.get("seed")||"41");
  const links=source.filter(r=>r.case===name && (!limit || String(r.budget60)===budget));
  const profiles=uniq(links.map(profile)).sort((a,b)=>a.localeCompare(b));
  const radio=profiles.includes(wanted)?wanted:profiles[0];
  const models=links.filter(r=>profile(r)===radio);
  const seeds=uniq(models.map(r=>String(r.seed)));
  const s=seeds.includes(seed)?seed:seeds[0];
  const choices=models.filter(r=>String(r.seed)===s);
  const groups=comparisons.filter(([id, ,modes])=>(id!=="fixed"||choices.some(r=>r.mode==="priority"))
    && modes.filter(m=>choices.some(r=>r.mode===m)).length>=2);
  const group=groups.find(g=>g[0]===comparison)??groups[0];
  const ordered=(limit?["auto","fastauto"]:group[2])
    .map(mode=>choices.find(r=>r.mode===mode)).filter(Boolean);
  const r=ordered[0];
  const one=r.posts===1;
  // Keep modes with fewer trials out of the other modes' denominators.
  const common=seeds.filter(seed=>ordered.every(row=>models.some(sample=>
    sample.mode===row.mode && sample.interval===row.interval && String(sample.seed)===seed)));
  const records=row=>models.filter(v=>v.mode===row.mode && v.interval===row.interval && common.includes(String(v.seed)));
  // Only share the public trial selectors. Omit URL search tokens, location
  // input and imported files, even if they were present before navigation.
  const clean=new URLSearchParams(limit?{case:name,budget}:{case:name,radio,seed:s,compare:group[0]});
  if(combined&&common.length>1)clean.set("total","1");
  const href=location.origin+location.pathname+"#scale?"+clean;
  return <>
    <div className="switch studySwitch">
      <button aria-pressed={!limit} onClick={()=>limitMode(false)}>到達と中継</button>
      <button aria-pressed={limit} onClick={()=>{if(!caps.some(r=>r.case===area))choose("one1000");limitMode(true);}}>1局の通信量</button>
    </div>
    <div className="controls scale">
      <Select name="移動と投稿の条件" value={name} onChange={choose} options={cases.map(k=>[k,labels[k]])}/>
      {limit?<Select name="送信量の上限／局・60秒" value={budget} onChange={setBudget}
        options={["1024","2048","4096"].map(n=>[n,(Number(n)/1024)+" KiB（"+fmt(Number(n))+" B）"])}/>:
      <>
      <Select name="電波の仮定" value={radio} onChange={change} options={profiles.map(k=>[k,"SF"+k.split("-")[0]+"・"+k.split("-")[1]+" m"])}/>
      <Select name="初期配置" value={s} onChange={pick} options={seeds.map((n,i)=>[n,"配置 "+(i+1)+"（"+n+"）"])}/>
      <Select name="比較する方式" value={group[0]} onChange={compare} options={groups.map(g=>g.slice(0,2))}/>
      </>}
    </div>
    <Overview ordered={ordered} records={records} common={common} combined={combined} toggle={()=>combine(!combined)} href={href}/>
    <div className="studyIntro">
      <h2>{fmt(r.nodes)} 局が移動・{fmt(r.posts)} 件の投稿</h2>
      {name==="wards4096"&&<p>256地区に歩いて移動する受付を1局ずつ置きます。一般局の5分の1は市域全体を移動します。自由移動の比較と投稿者・時刻・当初の担当は同じです。</p>}
      {ordered.some(row=>row.mode==="retain")&&<p>「担当への経路を優先」では、指定受付までの経路を把握していない場合に限り、別の候補を選びます。利用者の位置や居住地区を使う判定はありません。</p>}
      {name==="notice4096"&&<p>移動する4,096局のうち1局だけが投稿します。全員が別々に投稿する条件とは負荷が異なります。</p>}
      {limit&&<p>SF7・200 m・配置 41。直近60秒で各局が無線機へ渡すバイト数を制限します。制御と報告に上限を設け、受領証用の余裕を残します。</p>}
      <p>{one?"送信元を除いた全局に、同じ1件がどれだけ行き渡ったかを測ります。":
        "受付局への到達と、送信者への返事を分けて測ります。別の受付を選べる条件では、少ない中継で届きそうな登録局を送信前に選びます。"}</p>
      {!limit && group[0]==="path" && <p>宛先を変えず、どの局を通ると少ない回数で受付へ近づけるかを交換します。通常は最大7中継です。</p>}
      {!limit && group[0]==="fixed" && <p>全方式で当初の受付局を維持します。「指定先と初回受信を優先」では、残りの中継回数に加えて、いつ、どの強さで電波が届いたかを考慮します。最初の報告を取り寄せる機会を残し、すでに報告を持つ局への追加配信を抑えます。</p>}
      {!limit && group[0]==="crowding" && <p>直近75秒で受付5局以上から直接受信したら、一般局の定期送信を90秒間控えます。短い個別要求が増えるので、送信回数と時間の両方を比較してください。</p>}
      {!limit && group[0]==="choices" && <p>経路の通知に、別の受付への経路を最大2件追加します。1回の送信が長くなり、ほかの局の電波と重なることがあります。</p>}
      {!limit && group[0]==="legacy" && <p>一斉送信は以前の方式を比べるための試験です。直接送信では中継も周囲への情報共有も行いません。</p>}
      {(limit||group[0].startsWith("pull")) && <p>最初の報告を早く取得するため、近くの1局に短い要求を出します。要求が重なると送信回数が増える場合があります。</p>}
      {ordered.some(row=>row.mode==="invited")&&<p>指名された局は先に短い取得要求を送り、周囲の局は時間をずらします。同じ情報を全局宛てに送る仕組みは使いません。</p>}
      <p>無線モデルによる試験です。実際の通信距離や到達は保証できません。</p>
    </div>
    <div className={ordered.length===3?"results three":"results"}>{ordered.map(row=><Comparator key={name+row.mode+radio+budget} row={row}
      records={records(row)}/>)}</div>
    <details className="details">
      <summary>条件と数字の読み方</summary>
      <p>「3分以内」は各投稿の発信時刻から測ります。複数の投稿を扱う試験では、他局のどれか1件を受け取るだけで「1件以上」に数えます。受信した延べ件数は、同じ局が同じ投稿を複数回受け取っても1件に数えます。全員が同じ情報を共有できたかは「同じ1件を共有」で確認してください。</p>
      <p>全局が歩き、固定中継局はありません。ルーターが使うのは、事前に確認した公開鍵と局番号、受信した経路情報です。実際の電波が届く距離は地形や建物、無線設定で変わります。</p>
      <p>初期配置ごとに、移動と投稿の時刻を通信方式間でそろえています。表示は条件別に実行した記録で、操作後の再計算は行いません。</p>
      <p>SFは拡散率です。表示の距離で平均受信電力が受信感度と一致するよう調整したモデルです。帯域幅は125 kHz。電波の衝突、電力差、確率的な受信失敗を含みます。送信時間の合計には経路交換と返信、並行する送信も含みます。</p>
      <p>受付局は報告を受け取る移動端末です。避難所の開設を意味しません。到達には不足していた報告を受付局が取り寄せた場合も含めます。受領証は受付局への宛先指定で送った報告について、証明が送信元まで戻った件数です。受領証で人が読んだとは判定できません。</p>
      <p>個別の問合せのみの方式では自局宛てだけを受信します。受付を維持・選択できる方式では、同じ周波数の署名付き経路情報を周囲の局も利用します。報告の本文は1局ずつ暗号化して渡します。</p>
      <p>一斉送信の比較では全局宛ての旧方式を使います。その他の方式は1局ずつ宛先を指定します。データ量は無線機の宛先と外枠を含む推定値です。</p>
      <p>一部の試験では、実際に通った各局の座標を試験終了後にモデルから取得し、同じ宛先・同じ中継上限で最短になる経路と比べました。通信中に他局の座標一覧は使いません。</p>
      <a className="download" href="./results.csv" download="adphone-lpwa.csv"><Download size={17} color="#00685c"/>到達と中継のCSV</a>{" "}
      <a className="download" href="./capacity.csv" download="adphone-capacity.csv"><Download size={17} color="#00685c"/>通信量のCSV</a>
      {" "}<a className="download" href="./distance.csv" download="adphone-distance.csv"><Download size={17} color="#00685c"/>経路と距離のCSV</a>
      {rows.some(r=>r.walkers)&&<>{" "}<a className="download" href="./wards.csv" download="adphone-wards.csv"><Download size={17} color="#00685c"/>移動範囲別のCSV</a></>}
      {rows.some(r=>r.timing)&&<>{" "}<a className="download" href="./reach.csv" download="adphone-reach.csv"><Download size={17} color="#00685c"/>受信時間のCSV</a></>}
    </details>
  </>;
}
