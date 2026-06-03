"""
API Backend - Leitor de Folhas de Respostas
Flask + SQLite
"""

import os
import json
import sqlite3
import uuid
import base64
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory, g
from flask_cors import CORS

# Importar o leitor (com fallback simulado para demo sem imagem real)
try:
    from reader import processar_imagem
    READER_AVAILABLE = True
except Exception as e:
    print(f"[warn] Reader não disponível: {e}")
    READER_AVAILABLE = False

app = Flask(__name__, static_folder="static")
CORS(app)

DB_PATH     = os.path.join(os.path.dirname(__file__), "db", "exames.db")
UPLOAD_DIR  = os.path.join(os.path.dirname(__file__), "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

# ---------------------------------------------------------------------------
# Banco de dados
# ---------------------------------------------------------------------------

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(e=None):
    db = g.pop("db", None)
    if db:
        db.close()

def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS leituras (
            id          TEXT PRIMARY KEY,
            criado_em   TEXT NOT NULL,
            nome        TEXT,
            codigo      TEXT,
            fraude      INTEGER DEFAULT 0,
            ausente     INTEGER DEFAULT 0,
            disciplina1 TEXT,
            disciplina2 TEXT,
            respostas   TEXT,
            imagem_b64  TEXT,
            status      TEXT DEFAULT 'ok'
        );

        CREATE TABLE IF NOT EXISTS gabaritos (
            id          TEXT PRIMARY KEY,
            nome        TEXT NOT NULL,
            disciplina1 TEXT,
            disciplina2 TEXT,
            respostas   TEXT NOT NULL,
            criado_em   TEXT NOT NULL
        );
        """)
    print(f"[info] DB inicializado: {DB_PATH}")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _row_to_dict(row):
    d = dict(row)
    if d.get("respostas"):
        try:
            d["respostas"] = json.loads(d["respostas"])
        except:
            pass
    d["fraude"]  = bool(d.get("fraude", 0))
    d["ausente"] = bool(d.get("ausente", 0))
    return d

def _calcular_nota(respostas_aluno: dict, gabarito: dict) -> dict:
    """Compara respostas e retorna pontuação por disciplina."""
    notas = {}
    for disc_key in ["disciplina_1", "disciplina_2"]:
        resp_a = respostas_aluno.get(disc_key, {})
        resp_g = gabarito.get(disc_key, {})
        if not resp_g:
            continue
        acertos = sum(1 for q, r in resp_a.items() if resp_g.get(q) == r)
        total   = len(resp_g)
        notas[disc_key] = {
            "acertos": acertos,
            "total":   total,
            "pct":     round(acertos / total * 100, 1) if total > 0 else 0,
        }
    return notas

# ---------------------------------------------------------------------------
# ROTAS DA API
# ---------------------------------------------------------------------------

@app.route("/api/health")
def health():
    return jsonify({"status": "ok", "reader": READER_AVAILABLE, "ts": datetime.utcnow().isoformat()})


@app.route("/api/leituras", methods=["GET"])
def listar_leituras():
    db   = get_db()
    page = int(request.args.get("page", 1))
    per  = int(request.args.get("per", 20))
    off  = (page - 1) * per
    busca = request.args.get("q", "").strip()

    if busca:
        rows  = db.execute(
            "SELECT * FROM leituras WHERE nome LIKE ? OR codigo LIKE ? ORDER BY criado_em DESC LIMIT ? OFFSET ?",
            (f"%{busca}%", f"%{busca}%", per, off)
        ).fetchall()
        total = db.execute(
            "SELECT COUNT(*) FROM leituras WHERE nome LIKE ? OR codigo LIKE ?",
            (f"%{busca}%", f"%{busca}%")
        ).fetchone()[0]
    else:
        rows  = db.execute(
            "SELECT * FROM leituras ORDER BY criado_em DESC LIMIT ? OFFSET ?", (per, off)
        ).fetchall()
        total = db.execute("SELECT COUNT(*) FROM leituras").fetchone()[0]

    # Remover imagem da listagem (pesado)
    items = []
    for r in rows:
        d = _row_to_dict(r)
        d.pop("imagem_b64", None)
        items.append(d)

    return jsonify({"items": items, "total": total, "page": page, "per": per})


@app.route("/api/leituras/<lid>", methods=["GET"])
def obter_leitura(lid):
    db  = get_db()
    row = db.execute("SELECT * FROM leituras WHERE id = ?", (lid,)).fetchone()
    if not row:
        return jsonify({"erro": "Não encontrado"}), 404
    return jsonify(_row_to_dict(row))


@app.route("/api/leituras/<lid>", methods=["DELETE"])
def deletar_leitura(lid):
    db = get_db()
    db.execute("DELETE FROM leituras WHERE id = ?", (lid,))
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/processar", methods=["POST"])
def processar():
    """Recebe imagem (multipart ou base64 JSON) e retorna leitura."""
    imagem_data = None
    imagem_b64  = None

    if "imagem" in request.files:
        f = request.files["imagem"]
        imagem_data = f.read()
        imagem_b64  = base64.b64encode(imagem_data).decode()
    elif request.is_json:
        body = request.get_json()
        if "imagem_b64" in body:
            imagem_b64  = body["imagem_b64"]
            imagem_data = base64.b64decode(imagem_b64)
        else:
            return jsonify({"erro": "Campo 'imagem_b64' obrigatório"}), 400
    else:
        return jsonify({"erro": "Envie imagem via multipart ou JSON com imagem_b64"}), 400

    # Processar com o leitor ou simular
    if READER_AVAILABLE and imagem_data:
        try:
            resultado = processar_imagem(imagem_data)
        except Exception as e:
            return jsonify({"erro": f"Falha no processamento: {str(e)}"}), 500
    else:
        # Modo demo: retorna dados simulados
        resultado = _simular_resultado()

    # Salvar no banco
    lid = str(uuid.uuid4())
    ts  = datetime.utcnow().isoformat()
    db  = get_db()
    db.execute("""
        INSERT INTO leituras (id, criado_em, nome, codigo, fraude, ausente,
                              disciplina1, disciplina2, respostas, imagem_b64, status)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
    """, (
        lid, ts,
        resultado.get("nome_completo", ""),
        resultado.get("codigo_candidato", ""),
        int(resultado.get("fraude", False)),
        int(resultado.get("ausente", False)),
        resultado["exame_integrado"].get("disciplina_1", ""),
        resultado["exame_integrado"].get("disciplina_2", ""),
        json.dumps(resultado.get("respostas", {})),
        imagem_b64,
        "demo" if not READER_AVAILABLE else "ok",
    ))
    db.commit()

    resultado["id"]        = lid
    resultado["criado_em"] = ts
    return jsonify(resultado), 201


@app.route("/api/estatisticas", methods=["GET"])
def estatisticas():
    db = get_db()
    total   = db.execute("SELECT COUNT(*) FROM leituras").fetchone()[0]
    fraudes = db.execute("SELECT COUNT(*) FROM leituras WHERE fraude=1").fetchone()[0]
    ausentes= db.execute("SELECT COUNT(*) FROM leituras WHERE ausente=1").fetchone()[0]
    por_disc= db.execute("""
        SELECT disciplina1 as disc, COUNT(*) as n FROM leituras
        WHERE disciplina1 != '' GROUP BY disciplina1 ORDER BY n DESC
    """).fetchall()
    recentes = db.execute("""
        SELECT DATE(criado_em) as dia, COUNT(*) as n
        FROM leituras GROUP BY dia ORDER BY dia DESC LIMIT 14
    """).fetchall()
    return jsonify({
        "total":    total,
        "fraudes":  fraudes,
        "ausentes": ausentes,
        "por_disciplina": [dict(r) for r in por_disc],
        "por_dia":  [dict(r) for r in recentes],
    })


@app.route("/api/gabaritos", methods=["GET"])
def listar_gabaritos():
    db   = get_db()
    rows = db.execute("SELECT * FROM gabaritos ORDER BY criado_em DESC").fetchall()
    return jsonify([_row_to_dict(r) for r in rows])


@app.route("/api/gabaritos", methods=["POST"])
def criar_gabarito():
    body = request.get_json()
    if not body or "nome" not in body or "respostas" not in body:
        return jsonify({"erro": "Campos 'nome' e 'respostas' obrigatórios"}), 400
    gid = str(uuid.uuid4())
    ts  = datetime.utcnow().isoformat()
    db  = get_db()
    db.execute("""
        INSERT INTO gabaritos (id, nome, disciplina1, disciplina2, respostas, criado_em)
        VALUES (?,?,?,?,?,?)
    """, (
        gid, body["nome"],
        body.get("disciplina1", ""),
        body.get("disciplina2", ""),
        json.dumps(body["respostas"]),
        ts,
    ))
    db.commit()
    return jsonify({"id": gid, "ok": True}), 201


@app.route("/api/gabaritos/<gid>", methods=["DELETE"])
def deletar_gabarito(gid):
    db = get_db()
    db.execute("DELETE FROM gabaritos WHERE id = ?", (gid,))
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/corrigir/<lid>/<gid>", methods=["GET"])
def corrigir(lid, gid):
    db   = get_db()
    leit = db.execute("SELECT * FROM leituras WHERE id=?", (lid,)).fetchone()
    gab  = db.execute("SELECT * FROM gabaritos WHERE id=?", (gid,)).fetchone()
    if not leit or not gab:
        return jsonify({"erro": "Leitura ou gabarito não encontrado"}), 404
    resp_aluno = json.loads(leit["respostas"] or "{}")
    resp_gab   = json.loads(gab["respostas"] or "{}")
    notas = _calcular_nota(resp_aluno, resp_gab)
    return jsonify({"leitura_id": lid, "gabarito_id": gid, "notas": notas})


# ---------------------------------------------------------------------------
# Simulador para demo (sem imagem real)
# ---------------------------------------------------------------------------

def _simular_resultado():
    import random
    alts = ["A","B","C","D","E"]
    return {
        "fraude":           False,
        "ausente":          False,
        "nome_completo":    "DEMO - Envie imagem real",
        "codigo_candidato": "".join([str(random.randint(0,9)) for _ in range(10)]),
        "exame_integrado": {
            "disciplina_1": "Matemática I",
            "disciplina_2": "Física I",
        },
        "respostas": {
            "disciplina_1": {str(i): random.choice(alts) for i in range(1, 41)},
            "disciplina_2": {str(i): random.choice(alts) for i in range(41, 81)},
        },
    }


# ---------------------------------------------------------------------------
# Servir frontend
# ---------------------------------------------------------------------------

@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def serve_frontend(path):
    if path and os.path.exists(os.path.join(app.static_folder, path)):
        return send_from_directory(app.static_folder, path)
    return send_from_directory(app.static_folder, "index.html")


if __name__ == "__main__":
    init_db()
    app.run(host="localhost", port=8081, debug=True)
