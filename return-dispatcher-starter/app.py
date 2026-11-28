"""Local Flask UI and versioned SQLite case workflow."""
from contextlib import closing, contextmanager
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3

from flask import Flask, abort, jsonify, request, send_from_directory, session

from agent import FINAL_TEXT, ModelUnavailable, analyze
from rules import APPROVE, DENY, DUPLICATE, MANUAL, MORE

ROOT = Path(__file__).resolve().parent


def timestamp():
    return datetime.now(UTC).isoformat(timespec="seconds")


def load_source(name, key):
    return json.loads((ROOT / "data" / name).read_text(encoding="utf8"))[key]


def load_policy():
    policy = {}
    for name in ("return-policy.md", "category-rules.md"):
        source = (ROOT / "policy" / name).read_text(encoding="utf8")
        for part in re.split(r"(?m)^## ", source)[1:]:
            heading, body = part.strip().split("\n", 1)
            key = heading.split(".")[0]
            policy[key] = {"file": name, "title": heading, "body": body.strip()}
    return policy


def decode(value):
    return json.loads(value) if value else None


def create_app(database=None):
    server = Flask(__name__)
    server.config.update(
        SECRET_KEY=secrets.token_hex(32), TRUSTED_HOSTS=["127.0.0.1", "localhost"],
        MAX_CONTENT_LENGTH=12000, SESSION_COOKIE_SAMESITE="Strict",
    )
    db_path = Path(database or os.getenv("RETURNS_DB", ROOT / "data/runtime/returns.sqlite3"))
    db_path.parent.mkdir(parents=True, exist_ok=True)
    cases = {row["case_id"]: row for row in load_source("open-cases.json", "cases")}
    orders = {row["order_number"]: row for row in load_source("orders.json", "orders")}
    history = load_source("return-history.json", "history")
    policy = load_policy()

    @contextmanager
    def connection(write=False):
        with closing(sqlite3.connect(db_path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def audit(db, case_id, action, actor, before, after, detail):
        db.execute("""INSERT INTO audit(case_id, at, action, actor, before, after, detail)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""",
                   (case_id, timestamp(), action, actor, before, after, json.dumps(detail, ensure_ascii=False)))

    with connection(True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS cases (
            id TEXT PRIMARY KEY, state TEXT NOT NULL DEFAULT 'OPEN',
            version INTEGER NOT NULL DEFAULT 0, analysis TEXT, decision TEXT,
            authorization TEXT UNIQUE, public_text TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS replies (
            id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, text TEXT NOT NULL, at TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS audit (
            id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, at TEXT NOT NULL,
            action TEXT NOT NULL, actor TEXT NOT NULL, before TEXT, after TEXT, detail TEXT NOT NULL)""")
        db.execute("""CREATE INDEX IF NOT EXISTS audit_case ON audit(case_id, id)""")
        for case_id in cases:
            if db.execute("INSERT OR IGNORE INTO cases(id) VALUES (?)", (case_id,)).rowcount:
                audit(db, case_id, "import", "server", None, "OPEN", {"source": "open-cases.json"})

    def manager():
        return session.get("role", "manager") == "manager"

    def data():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            abort(400, "Нужен JSON-объект.")
        return payload

    def fetch(db, case_id):
        row = db.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        if not row:
            abort(404, "Дело не найдено.")
        return row

    def same_version(row, payload):
        if type(payload.get("version")) is not int or payload["version"] != row["version"]:
            abort(409, "Дело изменилось. Обновите карточку и повторите действие.")

    def options(analysis):
        route = analysis["route"]
        if route == DUPLICATE:
            return [DUPLICATE, MANUAL]
        if route == MORE:
            return [MORE, MANUAL]
        if route == MANUAL:
            return [MANUAL, DENY]
        return [route, MANUAL] if route == DENY else [APPROVE, DENY, MANUAL]

    def context(case_id):
        case = cases[case_id]
        order = orders.get(case["order_number"])
        records = [row for row in history if row["order_number"] == case["order_number"]]
        return case, order, records

    @server.before_request
    def local_origin():
        origin = request.headers.get("Origin")
        if request.method == "POST" and origin and origin != request.host_url.rstrip("/"):
            abort(403, "Запрос разрешён только с локальной страницы.")

    @server.errorhandler(400)
    @server.errorhandler(403)
    @server.errorhandler(404)
    @server.errorhandler(409)
    def handled(error):
        return jsonify(error=error.description), error.code

    @server.errorhandler(ModelUnavailable)
    def model_failed(error):
        return jsonify(error=str(error)), 502

    @server.get("/")
    def index():
        return send_from_directory(ROOT, "index.html")

    @server.post("/api/role")
    def change_role():
        role = data().get("role")
        if role not in ("manager", "client"):
            abort(400, "Неизвестная учебная роль.")
        session["role"] = role
        return jsonify(role=role)

    @server.get("/api/cases")
    def queue():
        with connection() as db:
            rows = db.execute("SELECT * FROM cases ORDER BY id").fetchall()
        return jsonify(role="manager" if manager() else "client", cases=[
            {"id": row["id"], "subject": cases[row["id"]]["subject"], "date": cases[row["id"]]["opened_at"],
             "state": row["state"] if manager() or row["state"] not in ("OPEN", "REVIEW") else "PENDING"}
            for row in rows
        ])

    @server.get("/api/cases/<case_id>")
    def detail(case_id):
        with connection() as db:
            row = fetch(db, case_id)
            case, order, records = context(case_id)
            replies = [dict(rec) for rec in db.execute(
                "SELECT text, at FROM replies WHERE case_id = ? ORDER BY id", (case_id,))]
            result = {
                "case": {key: case[key] for key in ("case_id", "subject", "letter", "opened_at", "order_number")},
                "state": row["state"] if manager() or row["state"] not in ("OPEN", "REVIEW") else "PENDING",
                "version": row["version"], "replies": replies, "public_text": row["public_text"],
            }
            if manager():
                analysis = decode(row["analysis"])
                result.update(
                    order=order, history=records, analysis=analysis, decision=decode(row["decision"]),
                    authorization=row["authorization"], options=options(analysis) if analysis and row["state"] == "REVIEW" else [],
                    policy={key: policy[key] for key in analysis["rule_ids"]} if analysis else {},
                    audit=[{**dict(item), "detail": decode(item["detail"])} for item in db.execute(
                        "SELECT * FROM audit WHERE case_id = ? ORDER BY id DESC", (case_id,))],
                )
        return jsonify(result)

    @server.post("/api/cases/<case_id>/analyze")
    def run_analysis(case_id):
        if not manager():
            abort(403, "Анализ запускает менеджер.")
        payload = data()
        mode = payload.get("mode", "ollama")
        if mode not in ("ollama", "rules"):
            abort(400, "Неизвестный режим анализа.")
        with connection() as db:
            row = fetch(db, case_id)
            same_version(row, payload)
            if row["state"] not in ("OPEN", "REVIEW"):
                abort(409, "Анализ доступен для открытого дела.")
            replies = [item["text"] for item in db.execute("SELECT text FROM replies WHERE case_id=? ORDER BY id", (case_id,))]
        case, order, records = context(case_id)
        try:
            analysis = analyze(case, order, records, policy, replies, mode == "ollama")
        except ModelUnavailable:
            with connection(True) as db:
                current = fetch(db, case_id)
                audit(db, case_id, "model_unavailable", "server", current["state"], current["state"], {})
            raise
        with connection(True) as db:
            current = fetch(db, case_id)
            same_version(current, payload)
            db.execute("UPDATE cases SET state='REVIEW', analysis=?, version=version+1 WHERE id=?",
                       (json.dumps(analysis, ensure_ascii=False), case_id))
            audit(db, case_id, "analyze", "server", current["state"], "REVIEW",
                  {"order": case["order_number"], "history": [item["record_id"] for item in records],
                   "sources": ["open-cases.json", "orders.json", "return-history.json",
                               "return-policy.md", "category-rules.md"],
                   "rules": analysis["rule_ids"], "route": analysis["route"], "mode": analysis["mode"],
                   "model_route": analysis["model_route"]})
        return detail(case_id)

    @server.post("/api/cases/<case_id>/decide")
    def decide(case_id):
        if not manager():
            abort(403, "Решение может принять только менеджер.")
        payload = data()
        route = payload.get("route")
        note = payload.get("note", "")
        if not isinstance(route, str) or not isinstance(note, str) or len(note) > 700:
            abort(400, "Нужен допустимый маршрут и комментарий до 700 символов.")
        with connection(True) as db:
            row = fetch(db, case_id)
            same_version(row, payload)
            analysis = decode(row["analysis"])
            if row["state"] != "REVIEW" or not analysis or route not in options(analysis):
                abort(409, "Решение недоступно для этого дела.")
            if route != analysis["route"] and not note.strip():
                abort(400, "Укажите причину изменения предложенного маршрута.")
            case, order, records = context(case_id)
            auth = None
            state = "AWAITING_INFO" if route == MORE else "DECIDED"
            if route == APPROVE:
                if analysis["route"] != APPROVE or any(rec.get("authorization_reference") for rec in records):
                    abort(409, "Правила запрещают выдачу нового разрешения.")
                auth = "TRAIN-" + case_id
                public = f"Менеджер подтвердил возврат. Учебное разрешение {auth}."
            elif route == MORE:
                public = analysis["customer_draft"]
            else:
                public = FINAL_TEXT[route]
            decision = {"route": route, "note": note.strip(), "at": timestamp(), "actor": "manager"}
            db.execute("""UPDATE cases SET state=?, decision=?, authorization=?, public_text=?,
                          version=version+1 WHERE id=?""",
                       (state, json.dumps(decision, ensure_ascii=False), auth, public, case_id))
            audit(db, case_id, "decide", "manager", "REVIEW", state,
                  {"route": route, "changed": route != analysis["route"], "authorization": auth})
        return detail(case_id)

    @server.post("/api/cases/<case_id>/reply")
    def reply(case_id):
        if manager():
            abort(403, "Ответ на уточнение отправляется из роли клиента.")
        payload = data()
        text = payload.get("text")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1200:
            abort(400, "Введите ответ длиной до 1200 символов.")
        with connection(True) as db:
            row = fetch(db, case_id)
            same_version(row, payload)
            if row["state"] != "AWAITING_INFO":
                abort(409, "Дело не ожидает уточнений.")
            db.execute("INSERT INTO replies(case_id, text, at) VALUES (?, ?, ?)",
                       (case_id, text.strip(), timestamp()))
            db.execute("""UPDATE cases SET state='OPEN', version=version+1, analysis=NULL,
                          public_text=NULL, decision=NULL WHERE id=?""", (case_id,))
            audit(db, case_id, "reply", "client", "AWAITING_INFO", "OPEN", {})
        return detail(case_id)

    return server


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=int(os.getenv("PORT", "5058")))
