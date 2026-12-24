import React, { useEffect, useState } from "react";
import { AppState } from "react-native";
import { useIsFocused } from "@react-navigation/native";
import NetInfo from "@react-native-community/netinfo";
import * as Location from "expo-location";
import { useRouter } from "expo-router";
import { SafeAreaView } from "react-native-safe-area-context";
import { useBleContext } from "@/contexts/BleContext";
import { useDisasterReport } from "@/contexts/DisasterReportContext";
import { BROADCAST, subscribeMessages } from "@/lib/ble2";
import { type Internet, network, type Radio } from "@/recovery/contact";
import { Experience } from "@/recovery/Experience";
import type { PlatformFeed } from "@/recovery/field";
import { valid } from "@/recovery/geo";

const watch: PlatformFeed["watch"] = async (update, fail) => {
  if (!(await Location.requestForegroundPermissionsAsync()).granted) {
    fail("位置情報の許可がありません。地図で出発点を指定できます。");
    return () => {};
  }
  const subscription = await Location.watchPositionAsync({
    accuracy: Location.Accuracy.High, timeInterval: 5000, distanceInterval: 0,
  }, ({ coords, timestamp }) => update({
    lat:coords.latitude, lng:coords.longitude, accuracy:coords.accuracy ?? Infinity,
    at:timestamp, source:"gps",
  }), () => fail("測位できません。GPSの設定を確認してください。"));
  return () => subscription.remove();
};
const listen: Radio["listen"] = handler => subscribeMessages(msg => {
  if (msg.dest === BROADCAST) handler(msg.text, msg.src);
});

export default function RecoveryScreen() {
  const router = useRouter();
  const ble = useBleContext();
  const focused = useIsFocused();
  const { disasterEvents } = useDisasterReport();
  const [active, change] = useState(AppState.currentState === "active");
  const [net, setNet] = useState<Internet>("unknown");
  useEffect(() => {
    const sub = AppState.addEventListener("change", state => change(state === "active"));
    const off = NetInfo.addEventListener(s => setNet(network(s.isConnected, s.isInternetReachable)));
    return () => { sub.remove(); off(); };
  }, []);
  const radio: Radio = {
    connection:ble.bleState, gateway:ble.piInfo, clients:ble.metaAt ? ble.connectedCount : null,
    stationInbox:ble.stationInbox,
    nodes:ble.nodes, nodeTotal:ble.nodeTotal, sampledAt:ble.nodesAt, devices:ble.discoveredDevices, fault:ble.radioError,
    scanEmptyAt:ble.scanEmptyAt, session:ble.session, deliveries:ble.deliveryStatus,
    scan:ble.startScan, connect:ble.connectToDevice, disconnect:ble.disconnect, requestNodes:ble.requestNodes,
    send:(text,key,to) => ble.sendText(text, {key,to}), listen,
  };
  return <SafeAreaView style={{flex:1,backgroundColor:"white"}}>
    <Experience feed={{
      internet:net, foreground:active && focused, radio, watch,
      blocks:disasterEvents.filter(e => e.category !== "injured" && valid(e)).map(e => ({
        lat:e.lat, lng:e.lng, radius:e.stars === 3 ? 100 : 60, label:"被害報告（未確認）",
      })),
      back:() => router.canGoBack() ? router.back() : router.replace("/"),
      openChat:() => router.push({ pathname:"/chat", params:{channel:ble.piInfo ? "lpwa":"cloud"} }),
    }} />
  </SafeAreaView>;
}
