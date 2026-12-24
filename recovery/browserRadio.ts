/** Foreground Web Bluetooth central for the stand-alone map. No cloud service or stored client ID. */
import {
  BROADCAST, Kind, SERVICE_UUID, TX_CHAR_UUID, RX_CHAR_UUID, META_CHAR_UUID,
  Reassembler, decodeFrame, chunk, encodeFrame, helloPayload, statusToState, utf8Decode, utf8Encode,
} from "../lib/bleProtocol";
import { isAddr, type Radio } from "./contact";
import { addReport, decodeReport } from "./report";
import { NodeDirectory, stationIds } from "../lib/nodeDirectory";

type Value = { target: { value: DataView } };
interface Characteristic {
  startNotifications(): Promise<unknown>;
  addEventListener(name: string, listener: (event: Value) => void): void;
  removeEventListener(name: string, listener: (event: Value) => void): void;
  writeValueWithResponse?(data: Uint8Array): Promise<void>;
  writeValue(data: Uint8Array): Promise<void>;
  readValue?(): Promise<DataView>;
}
interface WebDevice {
  gatt: {
    connect(): Promise<{ getPrimaryService(id: string): Promise<{ getCharacteristic(id: string): Promise<Characteristic> }> }>;
    disconnect(): void;
  };
  addEventListener(name: string, callback: () => void): void;
  removeEventListener(name: string, callback: () => void): void;
}
interface Bluetooth {
  requestDevice(options: { filters: { namePrefix: string }[]; optionalServices: string[] }): Promise<WebDevice>;
}
const bytes = ({ target: { value: v } }: Value) => new Uint8Array(v.buffer, v.byteOffset, v.byteLength).slice();

export function createBrowserRadio(getBluetooth: () => Bluetooth | undefined = () =>
  (navigator as Navigator & { bluetooth?: Bluetooth }).bluetooth) {
  const listeners = new Set<() => void>();
  const handlers = new Set<(text: string, source: number) => void>();
  const keys = new Map<number, string>();
  const directory = new NodeDirectory();
  let release = () => {};
  let tx: Characteristic | undefined;
  let stream = 1;
  let serial = Promise.resolve();
  let state: Radio = {
    session: 0, connection: "disconnected", clients: null, gateway: null,
    deliveries: {}, nodes: [], sampledAt: 0, devices: [], scanEmptyAt: 0, fault: "",
    scan, connect: async () => scan(), disconnect: async () => close(),
    listen(fn) { handlers.add(fn); return () => { handlers.delete(fn); }; },
    requestNodes: async () => {
      if (state.connection !== "connected") return;
      const session = state.session;
      const frame = directory.request(state.gateway?.addr);
      if (!frame) return;
      try { await write(frame.kind, frame.msgId, frame.dest, frame.payload); }
      catch { if (session === state.session) close("局への通信が途切れました。再接続してください。"); }
    },
    send: async (text, key, dest = BROADCAST) => {
      if (!state.gateway || state.connection !== "connected" || !tx) return null;
      if (state.gateway.routing === "map" && (dest !== state.gateway.addr || !/^ADMX1\|[a-f0-9]{56,378}$/.test(text))) return null;
      if (state.gateway.routing !== "map" && text.startsWith("ADMX1|")) return null;
      const session = state.session;
      let id: number;
      do { id = crypto.getRandomValues(new Uint32Array(1))[0]; } while (!id || keys.has(id));
      if (state.gateway.routing === "map") {
        // STATUS frames on the old protocol have no proof of delivery.
        // Use the authenticated map messages even for a local refusal.
        try { await write(Kind.MSG, id, dest, utf8Encode(text)); }
        catch { return null; }
        return session === state.session ? key : null;
      }
      if (keys.size >= 50) {
        const oldest = keys.entries().next().value!;
        const remaining = { ...state.deliveries };
        delete remaining[oldest[1]];
        keys.delete(oldest[0]);
        set({ deliveries: remaining });
      }
      keys.set(id, key);
      set({ deliveries: { ...state.deliveries, [key]: { state: "sending", updatedAt: Date.now() } } });
      try { await write(Kind.MSG, id, dest, utf8Encode(text)); }
      catch {
        if (session !== state.session) return null;
        set({ deliveries: { ...state.deliveries, [key]: { state: "failed", updatedAt: Date.now() } } });
      }
      return key;
    },
  };
  function set(update: Partial<Radio>) {
    state = { ...state, ...update };
    listeners.forEach(fn => fn());
  }
  function close(fault = "") {
    const clean = release;
    release = () => {};
    tx = undefined;
    keys.clear();
    directory.reset();
    serial = Promise.resolve();
    set({ connection: "disconnected", session: state.session + 1, fault, clients: null,
      sampledAt: 0, gateway: null, nodes: [], nodeTotal: 0, stationInbox: [], deliveries: {}, mapFrames: [] });
    clean();
  }
  function write(kind: number, msgId = 0, dest = BROADCAST, payload: Uint8Array = new Uint8Array()) {
    const session = state.session;
    const chunks = chunk(encodeFrame({ kind, msgId, src: 0, dest, payload }), stream);
    const pending = serial.then(async () => {
      for (const c of chunks) {
        if (state.session !== session || !tx) throw Error("disconnected");
        if (tx.writeValueWithResponse) await tx.writeValueWithResponse(c);
        else await tx.writeValue(c);
      }
    });
    serial = pending.catch(() => {});
    return pending;
  }
  function consume(data: Uint8Array) {
    const f = decodeFrame(data);
    if (!f) return;
    if (f.kind === Kind.MSG && f.payload.length <= 512) {
      const text = utf8Decode(f.payload);
      if (state.gateway?.routing === "map") {
        if (!f.msgId && f.src === state.gateway.addr && f.dest === f.src && /^ADMX1\|[a-f0-9]{56,378}$/.test(text))
          set({mapFrames:[...(state.mapFrames ?? []).slice(-95), text]});
        return;
      }
      if (text.startsWith("ADMX1|")) return;
      if (f.msgId === 0 && !(f.dest === BROADCAST && text.startsWith("ADST|"))) return;
      if (text.startsWith("ADST|") && (!state.gateway || state.gateway.addr === f.src)) return;
      if (f.dest === BROADCAST) handlers.forEach(fn => fn(text, f.src));
      else if (state.gateway && text.startsWith("ADPR|")) {
        const now = Date.now();
        const row = decodeReport(text, f, state.gateway.addr, now);
        if (row) set({ stationInbox: addReport(state.stationInbox ?? [], row, now) });
      }
    } else if (f.kind === Kind.STATUS) {
      if (state.gateway?.routing === "map") return;
      const key = keys.get(f.msgId);
      const status = statusToState(f.payload[0]);
      if (key && status) set({
        deliveries: { ...state.deliveries, [key]: { state: status, updatedAt: Date.now() } },
      });
    } else if (f.kind === Kind.NODES || f.kind === Kind.NODE_PAGE) {
      const list = directory.consume(f, state.gateway?.addr, state.gateway?.node_pages === 1);
      if (list) set({ nodes: list.nodes, sampledAt: list.at, nodeTotal: list.total });
    } else if (f.kind === Kind.INFO) {
      try {
        const json = JSON.parse(utf8Decode(f.payload));
        if (state.gateway?.routing === "map" && (json?.routing !== "map" ||
            json?.addr !== state.gateway.addr || json?.map_boot !== state.gateway.map_boot ||
            json?.map_desk !== state.gateway.map_desk)) {
          close("局の設定が変わりました。再接続してください。");
          return;
        }
        if (f.kind === Kind.INFO && json && isAddr(json.addr))
          set({ gateway: { addr: json.addr, group: json.routing !== "map" && json.group === true, routing: json.routing,
            ...(json.routing === "map" ? {map_desk:json.map_desk,map_boot:json.map_boot,map_listen:json.map_listen} : {}),
            contact_stations: stationIds(json.contact_stations, json.addr), node_pages: json.node_pages,
            area_hops: [0,1,2].includes(json.area_hops) ? json.area_hops : undefined,
            mobile_routing: json.mobile_routing, hop_limit: json.hop_limit,
            extended_unicast: json.extended_unicast === true,
            return_receipts: json.return_receipts === true,
            name: typeof json.name === "string" ? json.name.slice(0, 30) : "" } });
      } catch { /* truncated or malformed snapshot: keep ageing the previous one */ }
    }
  }
  async function scan() {
    if (state.connection !== "disconnected") return;
    const bluetooth = getBluetooth();
    if (!bluetooth) {
      set({ fault: "この環境ではBluetoothを使えません。対応ブラウザのHTTPSページかアプリ版を使ってください。" });
      return;
    }
    const session = state.session + 1;
    set({ session, connection: "scanning", fault: "" });
    try {
      const device = await bluetooth.requestDevice({
        filters: [{ namePrefix: "Adphone" }, { namePrefix: "ADREN" }],
        optionalServices: [SERVICE_UUID],
      });
      if (state.session !== session) return;
      const gone = () => { if (state.session === session) close("局との接続が切れました。"); };
      const cleanup = [() => device.removeEventListener("gattserverdisconnected", gone)];
      release = () => { cleanup.forEach(fn => fn()); device.gatt.disconnect(); };
      device.addEventListener("gattserverdisconnected", gone);
      set({ connection: "connecting" });
      const server = await device.gatt.connect();
      if (state.session !== session) { device.gatt.disconnect(); return; }
      const service = await server.getPrimaryService(SERVICE_UUID);
      const writer = await service.getCharacteristic(TX_CHAR_UUID);
      const reasm = new Reassembler();
      async function watch(id: string, callback: (value: Uint8Array) => void) {
        const characteristic = await service.getCharacteristic(id);
        if (state.session !== session) return;
        const listen = (event: Value) => { if (state.session === session) callback(bytes(event)); };
        characteristic.addEventListener("characteristicvaluechanged", listen);
        cleanup.push(() => characteristic.removeEventListener("characteristicvaluechanged", listen));
        await characteristic.startNotifications();
        // A phone can start monitoring after the Pi's connection-count notification.
        if (id === META_CHAR_UUID && characteristic.readValue) {
          try {
            const value = await characteristic.readValue();
            if (state.session === session && state.clients === null) callback(bytes({ target: { value } }));
          } catch { /* notify-only devices */ }
        }
      }
      await watch(RX_CHAR_UUID, data => {
        const complete = reasm.add(data);
        if (complete && complete.stream === 0) consume(complete.frame);
      });
      await watch(META_CHAR_UUID, data => { if (data.length === 1) set({ clients: data[0] }); });
      if (state.session !== session) return;
      tx = writer;
      stream = crypto.getRandomValues(new Uint8Array(1))[0] || 1;
      const client = crypto.getRandomValues(new Uint8Array(8));
      await write(Kind.HELLO, 0, BROADCAST, helloPayload(client, 0));
      if (session === state.session) set({ connection: "connected" });
    } catch (err) {
      if (state.session === session) close((err as Error)?.name === "NotFoundError"
        ? "接続先が選ばれませんでした。周囲の通信状況は未確認です。"
        : "接続できません。Bluetoothとアドフォンの電源、ブラウザの権限を確認してください。");
    }
  }
  return {
    get: () => state,
    subscribe(fn: () => void) { listeners.add(fn); return () => { listeners.delete(fn); }; },
  };
}
