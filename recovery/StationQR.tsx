import React, { useMemo } from "react";
import { View } from "react-native";
import Svg, { Path, Rect } from "react-native-svg";

// Only ASCII station codes are passed to this offline encoder. Use the same
// QR module as the Expo toolchain, with a four-module quiet zone on all sides.
//! QRCode for JavaScript, Copyright (c) 2009 Kazuhiko Arase. MIT license.
const QR = require("qrcode-terminal/vendor/QRCode") as new(version: number, level: number) => {
  addData(text: string): void; make(): void; getModuleCount(): number; isDark(r:number,c:number): boolean;
};
const {Q} = require("qrcode-terminal/vendor/QRCode/QRErrorCorrectLevel") as {Q:number};

export function StationQR({ text }: {text:string}) {
  const {n,path} = useMemo(() => {
    const code = new QR(-1,Q);
    code.addData(text);
    code.make();
    const n = code.getModuleCount(), lines:string[]=[];
    for (let y=0;y<n;y++) {
      for (let x=0;x<n;x++) if (code.isDark(y,x)) lines.push("M"+(x+4)+" "+(y+4)+"h1v1h-1z");
    }
    return {n:n+8,path:lines.join("")};
  },[text]);
  return <View testID="station-qr" accessible accessibilityRole="image" accessibilityLabel="手渡し用の局QRコード"
    style={{alignSelf:"center",width:"100%",maxWidth:n*5,aspectRatio:1,backgroundColor:"#fff"}}>
    <Svg width="100%" height="100%" viewBox={"0 0 "+n+" "+n}>
      <Rect width={n} height={n} fill="white" />
      <Path d={path} fill="#071F2F" />
    </Svg>
  </View>;
}
