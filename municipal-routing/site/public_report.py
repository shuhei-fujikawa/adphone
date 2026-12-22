"""Generate the public HTML with readable simulation event rows from the JSONL inputs."""
import argparse
import base64
import json
import struct
from pathlib import Path


def public_report(report, replay_paths):
    raw = Path(report).read_text(encoding="utf-8")
    prefix, payload = raw.split("const DATA=", 1)
    payload, suffix = payload.split(";\nconst $=", 1)
    model = json.loads(payload)
    expected = {(name, policy, case["seed"]) for name, case in model.items() for policy in case["values"]}
    seen = set()
    messages = 0
    events = 0
    for p in replay_paths:
        with Path(p).open(encoding="utf-8") as fp:
            for line in fp:
                if not line.strip():
                    continue
                row = json.loads(line)
                name, policy, seed = key = (row["case"], row["policy"], row["seed"])
                if key in seen or key not in expected:
                    raise ValueError(f"Unexpected or duplicate replay {key}")
                seen.add(key)
                view = model[name]["values"][policy]
                data = row["events"]
                if len(data) != len(view["pulses"]) or len(data) != len(model[name]["posts"]):
                    raise ValueError(f"Message count mismatch {key}")
                for i, (records, packed) in enumerate(zip(data, view["pulses"])):
                    if any(len(entry) != 4 or any(type(v) is not int for v in entry) for entry in records):
                        raise ValueError(f"Only integer radio events are allowed {key} {i}")
                    original = base64.b64decode(packed, validate=True)
                    check = [[start, start + duration, sender & 32767, sender >> 15]
                             for start, duration, sender in struct.iter_unpack(">HHH", original)]
                    if check != records:
                        raise ValueError(f"Event mismatch {key} {i}")
                    messages += 1
                    events += len(records)
                # Always use raw rows from the simulation. No compact strings enter the public output.
                view["pulses"] = data
    if seen != expected or (len(seen), messages, events) != (151, 13048, 785544):
        raise ValueError("Incomplete municipal simulation")
    begin = suffix.index("// 画面に表示する1通だけを復元。")
    end = suffix.index("const pulses=()=>pulseList;", begin)
    suffix = (suffix[:begin] + "// 開始と終了は1/100秒単位。続く2項目は送信局番号と受領通知フラグ。\n"
              "let pulseList;\n" + suffix[end:])
    old = "pulseList=unpack(data.values[method].pulses?.[index]);"
    if suffix.count(old) != 1:
        raise ValueError("Unexpected viewer template")
    suffix = suffix.replace(old, "pulseList=data.values[method].pulses[index];")
    payload = json.dumps(model, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    return prefix + "const DATA=" + payload + ";\nconst $=" + suffix


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("records", type=Path, help="Distribution root containing replays/ and results/")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    paths = sorted(args.records.glob("replays/*.jsonl")) + sorted(args.records.glob("results/*/events.jsonl"))
    result = public_report(args.report, paths)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        fp.write(result)
    print(f"151 series, 13048 messages, 785544 events verified. {len(result.encode('utf-8')):,} bytes.")

