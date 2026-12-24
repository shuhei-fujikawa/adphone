# -*- coding: utf-8 -*-
"""試験前の局登録。各局の署名付き公開 ANNOUNCE のみを持ち寄る。無線送信は行わない。

lpwa から python -m tools.station_book --help。書き込み前にブリッジを停止し、
局番号と公開カードの SHA-256 を配布元で別途照合する。署名だけでは運営者を特定できない。
"""
from __future__ import annotations

import argparse
import configparser
from dataclasses import replace
import hashlib
from pathlib import Path
import unicodedata

from mesh import packet as P
from mesh.config import MeshConfig, load_mesh_config
from mesh.directory import MAX_ROWS
from mesh.identity import AnnounceInfo, CryptoError, Identity
from mesh.nodedb import NodeDB


def _existing_identity(mc: MeshConfig) -> Identity:
    if not 1 <= mc.address < P.BROADCAST_ADDR:
        raise ValueError("自局番号は1〜65534で指定してください")
    with Path(mc.identity_path).open("rb") as f:
        seed = f.read(65)
    if len(seed) != 64:
        raise ValueError("既存の局鍵を読み込めません")
    return Identity.from_seed(seed)


def _printable(name: str) -> bool:
    return (len(name.encode("utf-8")) <= 16 and "\ufffd" not in name and
            all(not unicodedata.category(c).startswith("C") for c in name))


def card(mc: MeshConfig) -> bytes:
    identity = _existing_identity(mc)
    if not _printable(mc.node_name):
        raise ValueError("局名は制御文字を含まないUTF-8の16バイト以内にしてください")
    base = P.Packet(P.TYPE_ANNOUNCE, mc.address, P.BROADCAST_ADDR, 0, 0, 0)
    return replace(base, body=identity.announce_body(base.aad(), mc.role, mc.node_name)).encode()


def parse_card(data: bytes) -> tuple[int, AnnounceInfo]:
    pkt = P.Packet.decode(data)
    if (len(data) > P.MAX_PACKET or not 1 <= pkt.src < P.BROADCAST_ADDR or
            pkt.type != P.TYPE_ANNOUNCE or not pkt.is_broadcast or pkt.msg_id or pkt.hop_start
            or pkt.flags or pkt.path):
        raise ValueError("事前登録用の公開カードではありません")
    try:
        info = Identity.parse_announce(pkt.aad(), pkt.body)
    except CryptoError as exc:
        raise ValueError("公開カードの署名を確認できません") from exc
    if not _printable(info.name):
        raise ValueError("公開カードの局名が不正です")
    return pkt.src, info


def read_book(folder: Path):
    """ファイル名やディレクトリの並び順に依存せず、番号順で同じ一覧を作る。"""
    rows, ed, dh = {}, set(), set()
    for path in folder.glob("*.adpc"):
        if path.is_symlink() or not path.is_file() or len(rows) >= MAX_ROWS + 1:
            raise ValueError(f"通常ファイルで最大{MAX_ROWS + 1}枚を指定してください")
        with path.open("rb") as f:
            data = f.read(P.MAX_PACKET + 1)
        addr, info = parse_card(data)
        if addr in rows or info.ed_pub in ed or info.dh_pub in dh:
            raise ValueError(f"局番号または公開鍵が重複しています #{addr}")
        rows[addr] = (info, data)
        ed.add(info.ed_pub)
        dh.add(info.dh_pub)
    if not rows:
        raise ValueError("*.adpc が見つかりません")
    book = {}
    digest = hashlib.sha256()
    for addr, (info, raw) in sorted(rows.items()):
        digest.update(bytes([len(raw)]) + raw)
        book[addr] = (info, hashlib.sha256(raw).hexdigest())
    return book, digest.hexdigest()


def register(mc: MeshConfig, folder: Path, approved: str, *, contacts_only=False) -> tuple[int, int]:
    """事前に照合した一覧を一度に反映。競合が1件でもあればファイルに触れない。"""
    book, checksum = read_book(folder)
    if checksum != approved:
        raise ValueError("一覧の照合値が違います。review で再確認してください")
    local = _existing_identity(mc)
    if contacts_only:
        if not mc.contact_stations or not set(mc.contact_stations).issubset(book):
            raise ValueError("contact_stations を設定し、指定局をすべて用意してください")
        book = {a: book[a] for a in mc.contact_stations}
    if mc.address in book:
        me = book.pop(mc.address)[0]
        if (me.ed_pub, me.dh_pub) != (local.ed_pub, local.dh_pub):
            raise ValueError("自局番号を別の局が使用しています")
    if not 1 <= len(book) <= MAX_ROWS:
        raise ValueError(f"自局を除く1〜{MAX_ROWS}局を指定してください")
    path = Path(mc.nodedb_path)
    if path.is_symlink():
        raise ValueError("局一覧のシンボリックリンクには書き込めません")
    previous = path.read_bytes() if path.exists() else None
    db = NodeDB(str(path))
    if previous is not None and not db.nodes and previous.strip() != b"{}":
        raise ValueError("既存の局一覧を読み込めません")
    # learn は通常は局ごとに保存する。ここでは全件の照合が終わるまでメモリーだけに保持。
    db.path = None
    by_ed = {n.ed_pub: a for a, n in db.nodes.items()}
    by_dh = {n.dh_pub: a for a, n in db.nodes.items()}
    by_ed[local.ed_pub] = by_dh[local.dh_pub] = mc.address
    count = 0
    for addr, (info, _) in book.items():
        existing = db.get(addr)
        if by_ed.get(info.ed_pub, addr) != addr or by_dh.get(info.dh_pub, addr) != addr:
            raise ValueError(f"この公開鍵は別の局番号で使用中です #{addr}")
        if existing is not None:
            if (existing.ed_pub, existing.dh_pub) != (info.ed_pub, info.dh_pub):
                raise ValueError(f"登録済みの公開鍵と異なります #{addr}")
            continue  # 無線で観測した時刻や名前を古いカードで上書きしない
        db.learn(addr, info, 0.0)  # 受信実績なし。presence と neighbors にも記録しない。
        count += 1
    if count:
        if previous != (path.read_bytes() if path.exists() else None):
            raise ValueError("既存の局一覧が変化しました。ブリッジを停止してください")
        db.path = str(path)
        db.save()
    return count, len(book) - count


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(required=True, dest="command")
    write = sub.add_parser("export", help="自局の署名付き公開カードを新規作成")
    write.add_argument("ini", type=Path)
    write.add_argument("folder", type=Path)
    check = sub.add_parser("review", help="配布元と照合する番号・局名・SHA-256を表示")
    check.add_argument("folder", type=Path)
    apply = sub.add_parser("apply", help="ブリッジ停止時に照合済みの局を追加")
    apply.add_argument("ini", type=Path)
    apply.add_argument("folder", type=Path)
    apply.add_argument("--reviewed", required=True, help="review で確認した一覧のSHA-256")
    apply.add_argument("--contacts-only", action="store_true", help="contact_stations の局だけ登録")
    args = p.parse_args(argv)
    try:
        if args.command == "review":
            book, digest = read_book(args.folder)
            for a, (info, checksum) in book.items():
                print(f"#{a}\t{info.role}\t{info.name}\t{checksum}")
            print(f"全{len(book)}局　一覧のSHA-256 {digest}")
            return
        cfg = configparser.ConfigParser(interpolation=None)
        with args.ini.open(encoding="utf-8-sig") as f:
            cfg.read_file(f)
        mc = load_mesh_config(cfg, str(args.ini))
        if args.command == "export":
            data = card(mc)
            args.folder.mkdir(exist_ok=True, parents=True)
            with (args.folder / f"{mc.address}.adpc").open("xb") as f:
                f.write(data)
            print(f"#{mc.address}　{mc.node_name}　SHA-256 {hashlib.sha256(data).hexdigest()}")
        else:
            new, old = register(mc, args.folder, args.reviewed, contacts_only=args.contacts_only)
            print(f"追加{new}局　登録済み{old}局　通信の可否は未確認です")
    except configparser.Error:
        p.error("局設定の形式を確認してください")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
