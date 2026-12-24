import React,{useEffect,useRef,useState} from "react";
import {Text,View} from "react-native";
import {ATLAS_BYTES,readAtlas,type Atlas} from "./localAtlas";
import {Button,Notice,s} from "./ui";

export function AtlasPicker({atlas,change}:{atlas:Atlas|null;change(next:Atlas|null):void}){
  const file=useRef<HTMLInputElement>(null);
  const [opening,set]=useState(false);
  const [bad,error]=useState("");
  const gen=useRef(0);
  useEffect(()=>()=>{gen.current++;},[]);
  async function read(item:File|undefined){
    if(!item)return;
    const seq=++gen.current;
    try{
      set(true);error("");
      if(!item.size || item.size>ATLAS_BYTES)throw Error("size");
      const text=await item.text();
      if(seq===gen.current)change(readAtlas(text));
    }catch{
      if(seq===gen.current)error("道路を読み込めません。10 MB以下の小さな範囲に絞り、OSM XMLまたは道路のGeoJSONを選んでください。");
    }finally{
      if(seq===gen.current)set(false);
    }
  }
  return <View style={s.border}>
    <Text style={s.title}>端末に保存した道路地図</Text>
    <Text style={s.caption}>名護・渋谷周辺以外は、事前に保存した .osm または道路の .geojson も使えます。ファイルは送信しません。</Text>
    <input ref={file} type="file" hidden aria-label="保存済みのOSMファイル" accept=".osm,.xml,.geojson,.json"
      onChange={e=>{const item=e.currentTarget.files?.[0];e.currentTarget.value="";void read(item);}}/>
    <Button tone="soft" label={opening?"読み込み中…":"保存済みの地図を開く"} disabled={opening} onPress={()=>file.current?.click()}/>
    {!!bad&&<Notice tone="warning">{bad}</Notice>}
    {atlas&&<>
      <Notice>道路 {atlas.count} 区間を読み込みました。「防災」の表示専用です。避難先と経路の計算には同梱地図だけを使います。画面を再読み込みすると消えます。</Notice>
      <Button small tone="outline" label="同梱の道路地図に戻す" onPress={()=>{error("");change(null);}}/>
    </>}
  </View>;
}
