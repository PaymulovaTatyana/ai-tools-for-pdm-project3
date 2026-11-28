"""Run the course acceptance scenarios against an isolated SQLite database."""
import argparse
import json
import shutil
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import create_app

EXPECTED = json.loads((ROOT / "checks/expected.json").read_text())


def verify(db, mode):
    app = create_app(db)
    client = app.test_client()
    url = "/api/cases"
    assert len(client.get(url).json["cases"]) == 16
    records = []
    for case_id, expected in EXPECTED.items():
        item = f"{url}/{case_id}"
        initial = client.get(item).json
        assert initial["state"] == "OPEN"
        assert client.post(item + "/decide", json={"route": "RECOMMEND_APPROVE", "version": 0}).status_code == 409
        analyzed = client.post(item + "/analyze", json={"mode": mode, "version": 0})
        assert analyzed.status_code == 200, analyzed.json
        response = analyzed.json
        analysis = response["analysis"]
        assert response["authorization"] is None
        assert analysis["route"] == expected, (case_id, analysis["route"], expected)
        assert response["order"]["order_number"] == response["case"]["order_number"]
        assert all(rule in response["policy"] for rule in analysis["rule_ids"])
        assert all(quote in response["case"]["letter"] for quote in analysis["quotes"])
        assert response["audit"][0]["detail"]["history"] == [row["record_id"] for row in response["history"]]

        client.post("/api/role", json={"role": "client"})
        restricted = client.get(item).json
        assert restricted["public_text"] is None
        assert not {"analysis", "decision", "audit", "history", "authorization", "policy"} & restricted.keys()
        assert client.post(item + "/decide", json={"route": expected, "version": 1}).status_code == 403
        assert client.post(item + "/analyze", json={"version": 1}).status_code == 403
        client.post("/api/role", json={"role": "manager"})

        if expected != "RECOMMEND_APPROVE":
            assert client.post(item + "/decide", json={"route": "RECOMMEND_APPROVE", "version": 1}).status_code == 409
        saved_response = client.post(item + "/decide", json={"route": expected, "version": 1})
        assert saved_response.status_code == 200, saved_response.json
        saved = saved_response.json
        assert (saved["authorization"] is not None) == (expected == "RECOMMEND_APPROVE")
        assert saved["decision"]["actor"] == "manager"
        assert client.post(item + "/decide", json={"route": expected, "version": 1}).status_code == 409
        client.post("/api/role", json={"role": "client"})
        assert client.get(item).json["public_text"] == saved["public_text"]
        client.post("/api/role", json={"role": "manager"})
        records.append(saved)
        print(f"{case_id} {expected} {analysis['mode']} {saved['state']}", flush=True)
    assert create_app(db).test_client().get(f"{url}/RC-6016").json["authorization"] == "TRAIN-RC-6016"
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", action="store_true")
    parser.add_argument("--export", type=Path)
    parser.add_argument("--demo-db", type=Path, help="Save a new copy of the reviewed practice queue.")
    args = parser.parse_args()
    if args.demo_db and args.demo_db.exists():
        parser.error("Choose a new demo database path.")
    with TemporaryDirectory() as folder:
        db = Path(folder) / "acceptance.sqlite3"
        rows = verify(db, "ollama" if args.model else "rules")
        if args.demo_db:
            args.demo_db.parent.mkdir(parents=True, exist_ok=True)
            with db.open("rb") as source, args.demo_db.open("xb") as target:
                shutil.copyfileobj(source, target)
    if args.export:
        args.export.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf8")
