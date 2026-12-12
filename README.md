# OrderDesk

Take orders in a private Telegram chat, show a cart and send a receipt to the customer and an optional staff chat. I used SQLite transactions to keep repeated checkout updates from creating extra orders.

![Telegram ordering bot example](preview.png)

## Build and test

Python 3.10 or newer with SQLite. Run these commands in the repository root on Linux.

```sh
python3 tests/test_project.py
```

## Try it

Use fresh output paths for the following example.

```sh
python3 orderdesk.py --replay conversation.jsonl --notify 900
```

In the offline cafe demo, two lattes and a cinnamon roll total EUR 11.80. The repeated checkout creates just one order.

[Example output](sample/orders.jsonl) · [Tests](tests/test_project.py) · [Source](orderdesk.py)

## Input and output

Edit `menu.json` to change the products. Prices are integer euro cents. Send `/menu`, `/add OAT 2`, `/cart`, `/clear` or `/checkout` in a private chat. The sample includes six updates, two with the same ID.

## Scope

Replay uses an in-memory database and prints messages as JSON Lines. For live polling, configure `TELEGRAM_BOT_TOKEN` in the environment and run `python3 orderdesk.py --poll --db shop.db` with an optional `--notify CHAT_ID`. Run one process per bot. An interrupted delivery remains queued until restart. A crash between sending and acknowledging can repeat a notification. Checkout records an order without processing payments.
