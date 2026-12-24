import {Streets,type Road} from "./roads";
import {distance,type Point,valid} from "./geo";

export const ATLAS_BYTES=10*1024*1024;
export type Atlas={roads:Streets;center:Point;count:number};
const limit=80_000;
function number(s:unknown) {
  if(typeof s==="number" && Number.isFinite(s))return s;
  if(typeof s==="string" && /^-?\d{1,3}(\.\d{1,12})?$/.test(s))return Number(s);
  throw Error("coordinate");
}
function coord(lon:unknown,lat:unknown) {
  const p={lat:number(lat),lng:number(lon)};
  if(!valid(p)||Math.abs(p.lat)>85)throw Error("range");
  return [p.lng,p.lat];
}
function parseXml(text:string,add:(h:unknown,name:unknown,line:number[][])=>void){
  if(typeof DOMParser==="undefined" || /<!DOCTYPE|<!ENTITY|<\?xml-stylesheet|xmlns\s*[:=]/i.test(text))throw Error("xml");
  const doc=new DOMParser().parseFromString(text,"application/xml");
  if(doc.documentElement.nodeName!=="osm"||doc.getElementsByTagName("parsererror").length)throw Error("osm");
  const points=new Map<string,number[]>();
  const nodes=Array.from(doc.getElementsByTagName("node"));
  if(nodes.length>limit)throw Error("nodes");
  for(const node of nodes){
    const id=node.getAttribute("id");
    if(!id||points.has(id))throw Error("node id");
    points.set(id,coord(node.getAttribute("lon"),node.getAttribute("lat")));
  }
  for(const way of Array.from(doc.getElementsByTagName("way"))){
    let highway:string|null=null,name:string|null=null;
    for(const tag of Array.from(way.getElementsByTagName("tag"))){
      const k=tag.getAttribute("k"),v=tag.getAttribute("v");
      if(k==="highway")highway=v;
      if(k==="name"||k==="name:ja")name=v;
    }
    if(!highway) continue;
    let line:number[][]=[];
    for(const nd of Array.from(way.getElementsByTagName("nd"))){
      const vertex=points.get(nd.getAttribute("ref")||"");
      if(vertex)line.push(vertex);
      else{add(highway,name,line);line=[];} // Never bridge a gap in an incomplete extract.
    }
    add(highway,name,line);
  }
}

export function readAtlas(text:string):Atlas {
  if(!text.length || text.length>ATLAS_BYTES)throw Error("file size");
  const roads:Road[]=[];
  let count=0;
  let anchor:Point|undefined;
  function add(highway:unknown,name:unknown,line:number[][]){
    if(typeof highway!=="string"||!/^[a-z_]{1,36}$/.test(highway)||line.length<2||
       ["construction","proposed","abandoned"].includes(highway))return;
    if(count+line.length-1>limit)throw Error("too many segments");
    const road=typeof name==="string" && /^[\p{L}\p{N}\p{Zs}・ー（）()\-]{1,36}$/u.test(name)?name:"";
    let first=0;
    for(let i=1;i<=line.length;i++){
      if(i<line.length){
        const a={lat:line[i-1][1],lng:line[i-1][0]},b={lat:line[i][1],lng:line[i][0]};
        const length=distance(a,b);
        if(length>0 && length<=1500 && Math.abs(a.lng-b.lng)<.05 && Math.abs(a.lat-b.lat)<.025){
          count++;
          if(!anchor) anchor={lat:(a.lat+b.lat)/2,lng:(a.lng+b.lng)/2};
          continue;
        }
      }
      if(i-first>=2)roads.push({properties:{highway,name:road},geometry:{type:"LineString",coordinates:line.slice(first,i)}});
      first=i;
    }
  }
  if(text.trimStart().startsWith("<"))parseXml(text,add);
  else{
    const geo=JSON.parse(text);
    if(geo?.type!=="FeatureCollection"||!Array.isArray(geo.features)||geo.features.length>limit)throw Error("geojson");
    for(const row of geo.features){
      const h=row?.properties?.highway,g=row?.geometry;
      if(!h || !g || !["LineString","MultiLineString"].includes(g.type))continue;
      const lines=g.type==="MultiLineString"?g.coordinates:[g.coordinates];
      if(!Array.isArray(lines))throw Error("roads");
      for(const line of lines){
        if(!Array.isArray(line)||line.length>limit)throw Error("line");
        add(h,row.properties["name:ja"]??row.properties.name,line.map(p=>{
          if(!Array.isArray(p)||typeof p[0]!=="number"||typeof p[1]!=="number")throw Error("point");
          return coord(p[0],p[1]);
        }));
      }
    }
  }
  if(!count || !anchor)throw Error("no roads");
  return {center:anchor,count,roads:new Streets(roads)};
}
