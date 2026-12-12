"""Small-shop Telegram ordering with an offline update replay mode."""

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from urllib.request import Request, urlopen


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS seen(id INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS cart(chat INTEGER, sku TEXT, qty INTEGER,
            PRIMARY KEY(chat,sku));
        CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, chat INTEGER,
            items TEXT, cents INTEGER, created TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY, chat INTEGER, body TEXT);
    """)


def menu_from(path):
    menu = json.loads(path.read_text(encoding="utf-8"))
    if not menu or len(menu) > 30 or not isinstance(menu, dict):
        raise ValueError("Supply 1 to 30 products")
    for sku, p in menu.items():
        if (
            not sku.isalnum()
            or sku != sku.upper()
            or len(sku) > 16
            or not isinstance(p, dict)
            or set(p) != {"name", "cents"}
            or not isinstance(p.get("name"), str)
            or not 1 <= len(p["name"]) <= 50
            or type(p.get("cents")) is not int
            or not 0 < p["cents"] <= 10000000
        ):
            raise ValueError(f"Invalid product: {sku}")
    return menu


def euros(n):
    return f"EUR {n // 100}.{n % 100:02d}"


def command(db, chat, raw, menu, notify):
    parts = raw.strip().split()
    cmd = parts[0].split("@")[0].lower() if parts else ""
    if cmd == "/menu":
        return "\n".join(
            f"{s}  {p['name']}  {euros(p['cents'])}" for s, p in menu.items()
        )
    if cmd == "/clear":
        db.execute("DELETE FROM cart WHERE chat=?", (chat,))
        return "Cart cleared."
    if cmd == "/add":
        if len(parts) not in (2, 3) or parts[1].upper() not in menu:
            return "Use /add SKU 2. See /menu for product codes."
        sku = parts[1].upper()
        q = parts[2] if len(parts) == 3 else "1"
        if not q.isdecimal() or len(q) > 2 or not int(q):
            return "Quantity must be 1 to 99."
        updated = db.execute(
            """INSERT INTO cart VALUES(?,?,?)
           ON CONFLICT(chat,sku) DO UPDATE SET qty=qty+excluded.qty
           WHERE qty+excluded.qty <=99""",
            (chat, sku, int(q)),
        )
        if not updated.rowcount:
            return "Limit: 99 per product."
        return f"Added {int(q)} x {menu[sku]['name']}."
    if cmd not in ("/cart", "/checkout"):
        return "Try /menu, /add SKU 2, /cart, /clear or /checkout."
    rows = db.execute(
        "SELECT sku,qty FROM cart WHERE chat=? ORDER BY sku", (chat,)
    ).fetchall()
    if not rows:
        return "Your cart is empty."
    if any(sku not in menu for sku, _ in rows):
        return "The menu changed. Use /clear and start again."
    items = [dict(sku=s, quantity=q, **menu[s]) for s, q in rows]
    total = sum(p["cents"] * p["quantity"] for p in items)
    receipt = (
        "\n".join(f"{p['quantity']} x {p['name']}" for p in items)
        + "\nTotal "
        + euros(total)
    )
    if cmd == "/cart":
        return receipt
    number = db.execute(
        "INSERT INTO orders(chat,items,cents) VALUES(?,?,?)",
        (chat, json.dumps(items), total),
    ).lastrowid
    db.execute("DELETE FROM cart WHERE chat=?", (chat,))
    receipt = f"Order #{number:04d}\n" + receipt
    if notify is not None:
        db.execute("INSERT INTO outbox(chat,body) VALUES(?,?)", (notify, receipt))
    return receipt


def process(db, update, menu, notify=None):
    msg = update.get("message", {})
    chat = msg.get("chat", {})
    uid = update["update_id"]
    if type(uid) is not int:
        raise ValueError("Expected integer update_id")
    with db:
        if not db.execute("INSERT OR IGNORE INTO seen VALUES(?)", (uid,)).rowcount:
            return
        if chat.get("type") != "private" or not isinstance(msg.get("text"), str):
            return
        reply = command(db, chat["id"], msg["text"], menu, notify)
        db.execute("INSERT INTO outbox(chat,body) VALUES(?,?)", (chat["id"], reply))


def deliver(db, send):
    for row, chat, body in db.execute(
        "SELECT id,chat,body FROM outbox ORDER BY id"
    ).fetchall():
        send(chat, body)
        with db:
            db.execute("DELETE FROM outbox WHERE id=?", (row,))


def run(db, menu, args):
    initialize(db)
    if args.replay:
        for line in args.replay.read_text(encoding="utf-8").splitlines():
            if line.strip():
                process(db, json.loads(line), menu, args.notify)
        deliver(
            db,
            lambda chat, text: print(
                json.dumps({"chat": chat, "text": text}, ensure_ascii=False)
            ),
        )
        return
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise ValueError("Set TELEGRAM_BOT_TOKEN for live polling")

    def api(method, **kwargs):
        request = Request(
            f"https://api.telegram.org/bot{token}/{method}",
            data=json.dumps(kwargs).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=40) as response:
                payload = json.load(response)
            if not payload.get("ok"):
                raise ValueError()
            return payload["result"]
        except (OSError, ValueError, KeyError):
            raise RuntimeError(
                f"{method} failed. Check connectivity and bot configuration."
            ) from None

    offset = 0
    while True:
        deliver(db, lambda chat, text: api("sendMessage", chat_id=chat, text=text))
        for update in api(
            "getUpdates", offset=offset, timeout=25, allowed_updates=["message"]
        ):
            process(db, update, menu, args.notify)
            offset = update["update_id"] + 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--replay", type=Path)
    mode.add_argument("--poll", action="store_true")
    parser.add_argument("--db", type=Path)
    parser.add_argument("--notify", type=int, help="Staff chat ID")
    parser.add_argument(
        "--menu", type=Path, default=Path(__file__).with_name("menu.json")
    )
    args = parser.parse_args()
    if args.poll and not args.db:
        parser.error("Use --db PATH for persistent orders")
    if args.replay and args.db:
        parser.error("Replay uses an isolated in-memory database")
    try:
        db = sqlite3.connect(args.db or ":memory:")
        try:
            run(db, menu_from(args.menu), args)
        finally:
            db.close()
    except (OSError, sqlite3.Error, RuntimeError, KeyError, ValueError) as exc:
        sys.exit(str(exc))
