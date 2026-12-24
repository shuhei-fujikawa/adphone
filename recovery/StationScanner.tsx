import React, { useEffect } from "react";
import { CameraView, useCameraPermissions } from "expo-camera";

type ReaderProps = { onRead(code:string): void; onError(): void };

export function StationScanner({onRead,onError}:ReaderProps) {
  const [permission,request] = useCameraPermissions();
  useEffect(() => {
    if (!permission || permission.granted) return;
    if (permission.status === "denied") { onError(); return; }
    let active=true;
    request().catch(()=>{ if(active) onError(); });
    return ()=>{ active=false; };
  },[permission,request,onError]);
  if(!permission?.granted) return null;
  return <CameraView style={{height:230,borderRadius:12}} facing="back"
    barcodeScannerSettings={{barcodeTypes:["qr"]}} onMountError={onError}
    onBarcodeScanned={evt=>onRead(evt.data)} />;
}
