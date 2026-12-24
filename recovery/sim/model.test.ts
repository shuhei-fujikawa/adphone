import { describe, expect, it } from "vitest";
import { frame, itinerary, samples, scenes, type Scene } from "./model";

describe("phone drill and production filters",()=>{
  it("only a road closure can change the route",()=>{
    const initial=itinerary("local").route;
    for(const scene of Object.keys(scenes) as Scene[]) {
      const route=itinerary(scene).route;
      expect(route.site).toEqual(initial.site);
      if (scene==="closed") expect(route.length).toBeGreaterThan(initial.length);
      else expect(route.path).toEqual(initial.path);
    }
  });
  it("has separate radio, BLE range and receipt conditions",()=>{
    expect(frame("local",0).near).toBeUndefined();
    expect(frame("local",0).hint?.distance).toBeCloseTo(70,0);
    expect(frame("local",150).near?.station).toBe(17);
    expect(frame("interrupted",150).near?.station).toBe(17);
    expect(frame("interrupted",150).hint?.station.ack).toBe(false);
    expect(frame("local",300).near?.station).toBe(21);
  });
  it("movement vacates the first cell before the next eligible report",()=>{
    expect(frame("mobile",100).hint?.station.station).toBe(17);
    expect(frame("mobile",150).hint).toBeNull();
    expect(frame("mobile",150).near).toBeUndefined();
    expect(frame("mobile",150).rows[0].pattern).toBe("changed");
    expect(frame("mobile",200).hint?.station.station).toBe(21);
    expect(frame("mobile",300).near?.station).toBe(21);
  });
  it("has no false reports when the location is unavailable",()=>{
    for(const scene of ["old","poor","offline"] as const)
      for(const t of [0,120,180,250,480])expect(samples(scene,t)).toEqual([]);
    expect(frame("closed",0).hint).toBeNull();
    expect(frame("code",0).hint?.station.via).toBe("code");
    expect(frame("code",0,true).hint).toBeNull();
    expect(samples("code",240)).toHaveLength(0);
  });
  it("does not give guidance once the destination is reached",()=>{
    for(const scene of Object.keys(scenes) as Scene[]){
      for(const speed of [true,false]) {
        const f=frame(scene,900,speed);
        expect(f.remaining.length).toBe(0);
        expect(f.hint).toBeNull();
      }
    }
  });
});
