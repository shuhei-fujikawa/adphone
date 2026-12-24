import React, { useEffect, useRef } from "react";
import jsQR from "jsqr";

export type ReaderProps = { onRead(code:string): void; onError(): void };

// Live video frames stay inside the page. Never store a photo or follow a
// decoded URL. The panel validates the code and requires a separate tap.
export function StationScanner({onRead,onError}: ReaderProps) {
  const camera = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const video=camera.current!;
    const canvas=document.createElement("canvas");
    const ctx=canvas.getContext("2d",{willReadFrequently:true});
    let stream:MediaStream|undefined;
    let stopped=false;
    let timer:ReturnType<typeof setTimeout>|undefined;
    const release=()=>{
      stopped=true;
      clearTimeout(timer);
      stream?.getTracks().forEach(t=>t.stop());
      stream=undefined;
      video.srcObject=null;
      canvas.width=canvas.height=0;
    };
    const fail=()=>{if(!stopped){ release(); onError(); }};
    const scan=()=>{
      if(stopped || !ctx) return;
      try {
        if (video.readyState >= 2 && video.videoWidth && video.videoHeight) {
          const size=Math.min(video.videoWidth,video.videoHeight);
          const width=Math.min(size,640);
          canvas.width=canvas.height=width;
          ctx.drawImage(video,(video.videoWidth-size)/2,(video.videoHeight-size)/2,size,size,0,0,width,width);
          const qr=jsQR(ctx.getImageData(0,0,width,width).data,width,width,{inversionAttempts:"dontInvert"});
          if(qr) { release(); onRead(qr.data); return; }
        }
        timer=setTimeout(scan,300);
      } catch { fail(); }
    };
    const start=async()=>{
      if(!ctx || !navigator.mediaDevices?.getUserMedia) { fail(); return; }
      try {
        const source=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:"environment"}},audio:false});
        if(stopped) { source.getTracks().forEach(t=>t.stop()); return; }
        stream=source;
        video.srcObject=source;
        await video.play();
        if(!stopped) scan();
      } catch { fail(); }
    };
    const visibility=()=>{ if(document.hidden) fail(); };
    document.addEventListener("visibilitychange",visibility);
    window.addEventListener("pagehide",fail);
    void start();
    return ()=>{ document.removeEventListener("visibilitychange",visibility); window.removeEventListener("pagehide",fail); release(); };
  },[onRead,onError]);
  return <video ref={camera} aria-label="局のQR読み取り" muted playsInline style={{width:"100%",maxHeight:260,
    aspectRatio:"1",objectFit:"cover",background:"#102D35",borderRadius:12}} />;
}
