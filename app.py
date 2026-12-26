#!/usr/bin/env python3
"""Draft Shopify Inbox replies from column J of the products CSV, for merchant review.

Run:  python3 app.py   then open http://127.0.0.1:8765
"""
import csv
import json
import re
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PRODUCTS = ROOT / "shopify_dev_store_products_nov2026_33469634a7de46848516073832c4f9de.csv"
QUESTIONS = ROOT / "shopify_inbox_shopper_questions_4764976ae3e5450e9a9d60d23eca36e5.csv"
SENT_LOG = ROOT / "sent_replies.jsonl"
PORT = 8765

COLUMN_J = 9  # zero-based position of spreadsheet column J
THANKS = "Thank you for your question."
FALLBACK = "We will revert to you in 24 hours."

# What a shopper may ask about, and the wording that shows column J covers it.
TOPICS = {
    "tree nuts": (r"\b(tree nuts?|nuts?|almonds?|walnuts?|cashews?|macadamias?)\b", r"\btree nuts?\b"),
    "peanuts": (r"\bpeanuts?\b", r"\bpeanuts?\b"),
    "coconut": (r"\bcoconn?uts?\b", r"\bcoconut\b"),
    "shea": (r"\b(shea|butyrospermum)\b", r"\bshea\b"),
    "oat": (r"\boats?\b", r"\boat\b"),
    "lanolin": (r"\b(lanolin|wool)\b", r"\blanolin\b"),
    "honey": (r"\bhoney\b", r"\bhoney\b"),
    "propolis": (r"\bpropolis\b", r"\bpropolis\b"),
    "beeswax": (r"\bbeeswax\b", r"\bbeeswax\b"),
    "fragrance": (r"\b(fragrances?|perfumes?|parfum|scent)\b", r"\bfragrance\b"),
    "essential oils": (r"\bessential oils?\b", r"\bessential oils\b"),
    "linalool": (r"\blinalool\b", r"\blinalool\b"),
    "parabens": (r"\bparabens?\b", r"\bparabens?\b"),
    "alcohol": (r"\balcohols?\b", r"\balcohol\b"),
    "retinol": (r"\bretin(ol|oids?)\b", r"\bretinol\b"),
    "vitamin E": (r"\b(vit(amin)? e|tocopherol)\b", r"\bvitamin e\b"),
    "menthol": (r"\bmenthol\b", r"\bmenthol\b"),
    "camphor": (r"\bcamphor\b", r"\bcamphor\b"),
    "tea tree": (r"\btea tree\b", r"\btea tree\b"),
    "salicylates": (r"\b(salicylates?|willow)\b", r"\bsalicylates\b"),
    "patch test": (r"\bpatch test\b", r"\bpatch test\b"),
}

send_lock = threading.Lock()


def read_rows(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.reader(f))


def load_products():
    header, *rows = read_rows(PRODUCTS)
    products = {}
    for row in rows:
        product = dict(zip(header, row))
        product["column_j"] = row[COLUMN_J].strip() if len(row) > COLUMN_J else ""
        products[product["product_id"]] = product
    return products


def column_j_answers(question, column_j):
    """True only if column J mentions every topic the shopper asked about."""
    asked = [j_words for q_words, j_words in TOPICS.values() if re.search(q_words, question, re.I)]
    return bool(asked) and all(re.search(j_words, column_j, re.I) for j_words in asked)


def draft_reply(question, column_j):
    """Reply from column J only; anything it does not cover gets the standard reply."""
    if not column_j_answers(question, column_j):
        return f"{THANKS}\n\n{FALLBACK}"
    return f"{THANKS}\n\nBased on your question: {column_j}"


def deliver(entry):
    """Record an approved reply. This is where a real Shopify Inbox hand-off would go."""
    with open(SENT_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def load_sent():
    if not SENT_LOG.exists():
        return {}
    with open(SENT_LOG, encoding="utf-8") as f:
        return {e["question_id"]: e for e in (json.loads(line) for line in f if line.strip())}


def load_items():
    products, sent = load_products(), load_sent()
    header, *rows = read_rows(QUESTIONS)
    items = []
    for row in rows:
        q = dict(zip(header, row))
        p = products.get(q["product_id"], {})
        column_j = p.get("column_j", "")
        items.append({
            "id": q["question_id"],
            "shopper": q["shopper_first_name"],
            "question": q["question_text"],
            "category": q["question_category"],
            "product": p.get("title", "Unknown product"),
            "product_id": q["product_id"],
            "column_j": column_j,
            "from_column_j": column_j_answers(q["question_text"], column_j),
            "draft": draft_reply(q["question_text"], column_j),
            "sent": sent.get(q["question_id"]),
        })
    return items


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def local_host(self):
        port = self.server.server_port
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def do_GET(self):
        if not self.local_host():
            return self.reply(403, {"error": "Forbidden"})
        if self.path == "/":
            return self.reply(200, (ROOT / "index.html").read_bytes(), "text/html")
        if self.path == "/api/items":
            return self.reply(200, load_items())
        self.reply(404, {"error": "Not found"})

    def do_POST(self):
        # Requiring JSON stops other websites from submitting a send in the background.
        if not self.local_host() or self.headers.get("Content-Type") != "application/json":
            return self.reply(403, {"error": "Forbidden"})
        if self.path != "/api/send":
            return self.reply(404, {"error": "Not found"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            question_id, text = body["id"], body["text"].strip()
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.reply(400, {"error": "Invalid request"})
        if not text:
            return self.reply(400, {"error": "The reply is empty"})
        with send_lock:
            item = next((i for i in load_items() if i["id"] == question_id), None)
            if item is None:
                return self.reply(404, {"error": "Unknown question"})
            if item["sent"]:
                return self.reply(409, {"error": "A reply was already sent for this question"})
            entry = {
                "question_id": question_id,
                "product_id": item["product_id"],
                "reply": text,
                "edited": text != item["draft"],
                "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            deliver(entry)
        self.reply(200, entry)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
    print(f"Review replies at http://127.0.0.1:{port}  (Ctrl+C to stop)", flush=True)
    try:
        ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
    except KeyboardInterrupt:
        pass
