#!/usr/bin/env python3
"""
API mínima de sincronização (FastAPI + SQLite) — mesmo contrato do Google Apps Script.

Variáveis de ambiente (nunca coloque tokens no código):
  RODANTES_DB               caminho do SQLite (padrão: server/api/rodantes.db)
  RODANTES_TOKENS_APARELHO  tokens dos aparelhos, separados por vírgula
  RODANTES_TOKEN_AGENTE     token do script sincronizar.py
  RODANTES_CORS             origens permitidas, separadas por vírgula (padrão: *)
  RODANTES_APP_DIR          (opcional) pasta do PWA para servir em /app

Comandos:
  python server/api/app.py servir --host 0.0.0.0 --port 8000
  python server/api/app.py criar-admin --matricula 9999 --nome "Fulano"    (pede o PIN)
  python server/api/app.py importar-frotas frotas.json
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

AQUI = Path(__file__).resolve().parent
CAMPOS_MEDIDA = (
    ["elo_le", "elo_ld", "bucha_le", "bucha_ld", "passo_le", "passo_ld"]
    + [f"rol_inf_{l}{i}" for l in ("le", "ld") for i in range(1, 9)]
    + ["rol_sup_le", "rol_sup_ld", "motriz_le", "motriz_ld", "guia_le", "guia_ld"]
    + ["elevador_le", "elevador_ld"]
)
RE_DATA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RE_MATRICULA = re.compile(r"^[A-Za-z0-9._-]{1,30}$")
RE_HASH = re.compile(r"^[0-9a-f]{64}$")
MAX_LOTE = 500

ESQUEMA = """
CREATE TABLE IF NOT EXISTS inspetores (
  matricula TEXT PRIMARY KEY, nome TEXT NOT NULL, perfil TEXT NOT NULL, sal TEXT NOT NULL,
  pin_hash TEXT NOT NULL, ativo INTEGER NOT NULL DEFAULT 1, atualizado_em TEXT, atualizado_por TEXT);
CREATE TABLE IF NOT EXISTS inspecoes (
  id TEXT PRIMARY KEY, autor TEXT NOT NULL, frota TEXT, data TEXT, status TEXT NOT NULL DEFAULT 'PENDENTE',
  recebido_em TEXT NOT NULL, processado_em TEXT, aparelho TEXT, json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS eventos (
  id TEXT PRIMARY KEY, autor TEXT NOT NULL, frota TEXT, tipo TEXT, data TEXT, status TEXT NOT NULL DEFAULT 'PENDENTE',
  recebido_em TEXT NOT NULL, processado_em TEXT, aparelho TEXT, json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cancelamentos (
  chave TEXT PRIMARY KEY, id TEXT NOT NULL, autor TEXT NOT NULL, sync TEXT NOT NULL DEFAULT 'PENDENTE',
  recebido_em TEXT NOT NULL, json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS frotas (
  frota TEXT PRIMARY KEY, modelo TEXT, unidade TEXT, frente TEXT, ult_horimetro REAL, ult_data TEXT,
  fase TEXT, prioridade TEXT, atualizado_em TEXT);
CREATE TABLE IF NOT EXISTS meta (chave TEXT PRIMARY KEY, valor TEXT);
"""


def agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def caminho_db() -> str:
    return os.environ.get("RODANTES_DB", str(AQUI / "rodantes.db"))


@contextmanager
def conectar():
    con = sqlite3.connect(caminho_db(), timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    try:
        yield con
    finally:
        con.close()


@contextmanager
def transacao():
    with conectar() as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise


def iniciar_db():
    Path(caminho_db()).parent.mkdir(parents=True, exist_ok=True)
    with conectar() as con:
        con.executescript(ESQUEMA)


def hash_pin(sal: str, pin: str) -> str:
    """Mesma regra do PWA: SHA-256(sal + ':' + pin) em hexadecimal."""
    return hashlib.sha256(f"{sal}:{pin}".encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- autenticação
def _tokens(var: str) -> list[str]:
    return [t.strip() for t in os.environ.get(var, "").split(",") if t.strip()]


def _confere(token: str, validos: list[str]) -> bool:
    return any(hmac.compare_digest(token.encode(), v.encode()) for v in validos) if token else False


def _token_do_cabecalho(authorization: str | None) -> str:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return ""


def exige_aparelho(authorization: str | None = Header(default=None)) -> str:
    tk = _token_do_cabecalho(authorization)
    if _confere(tk, _tokens("RODANTES_TOKENS_APARELHO")) or _confere(tk, _tokens("RODANTES_TOKEN_AGENTE")):
        return tk
    raise HTTPException(status_code=401, detail="Token do aparelho inválido.")


def exige_agente(authorization: str | None = Header(default=None)) -> str:
    tk = _token_do_cabecalho(authorization)
    if _confere(tk, _tokens("RODANTES_TOKEN_AGENTE")):
        return tk
    raise HTTPException(status_code=401, detail="Token do agente inválido.")


def inspetor_ativo(con, matricula: str):
    r = con.execute("SELECT * FROM inspetores WHERE matricula=?", (str(matricula or ""),)).fetchone()
    return r if r and r["ativo"] else None


def exige_admin(con, matricula: str):
    r = inspetor_ativo(con, matricula)
    if not r or r["perfil"] != "ADMIN":
        raise HTTPException(status_code=403, detail="Apenas o perfil ADMIN pode fazer isso.")
    return r


# ---------------------------------------------------------------- regras (compartilhadas)
def validar_inspecao(reg: dict) -> str | None:
    """Retorna o motivo da recusa, ou None se a inspeção é válida."""
    if not isinstance(reg, dict):
        return "registro inválido"
    rid, autor, d = reg.get("id"), reg.get("autor"), reg.get("data")
    if not isinstance(rid, str) or not rid or len(rid) > 120:
        return "id inválido"
    if not isinstance(d, dict):
        return "ficha ausente"
    if d.get("id") not in (None, rid):
        return "id da ficha diferente do id do registro"
    if str(d.get("criado_por", autor)) != str(autor):
        return "criado_por diferente do autor"
    if not d.get("frota"):
        return "falta frota"
    if not isinstance(d.get("data"), str) or not RE_DATA.match(d["data"]):
        return "data inválida"
    if not isinstance(d.get("horimetro"), (int, float)) or isinstance(d.get("horimetro"), bool):
        return "horímetro inválido"
    if not rid.startswith(f"{d['frota']}_{d['data']}_"):
        return "id fora do padrão <frota>_<data>_<timestamp>"
    for c in CAMPOS_MEDIDA:
        v = d.get(c)
        if v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool)):
            return f"medida inválida em {c}"
    if len(json.dumps(d)) > 20000:
        return "ficha grande demais"
    return None


TIPOS_EVENTO = ("GIRO", "DESTRUICAO")


def validar_evento(reg: dict) -> str | None:
    """Lançamento de giro/destruição feito pela equipe de rodantes. Motivo da recusa ou None."""
    if not isinstance(reg, dict):
        return "registro inválido"
    rid, autor, d = reg.get("id"), reg.get("autor"), reg.get("data")
    if not isinstance(rid, str) or not rid or len(rid) > 120:
        return "id inválido"
    if not isinstance(d, dict):
        return "evento sem dados"
    if d.get("id") not in (None, rid):
        return "id do evento diferente do id do registro"
    if str(d.get("criado_por", autor)) != str(autor):
        return "criado_por diferente do autor"
    if d.get("tipo") not in TIPOS_EVENTO + ("", None):   # informativo: o tipo que vale é o da inspeção
        return "tipo deve ser GIRO, DESTRUICAO ou vazio"
    if not d.get("frota"):
        return "falta frota"
    if not isinstance(d.get("data"), str) or not RE_DATA.match(d["data"]):
        return "data inválida"
    if not isinstance(d.get("horimetro"), (int, float)) or isinstance(d.get("horimetro"), bool):
        return "horímetro inválido"
    if not rid.startswith(f"EV_{d['frota']}_{d['data']}_"):
        return "id fora do padrão EV_<frota>_<data>_<timestamp>"
    if len(json.dumps(d)) > 10000:
        return "evento grande demais"
    return None


def cadastro(con) -> dict:
    frotas = [dict(r) for r in con.execute("SELECT frota, modelo, unidade, frente, ult_horimetro, ult_data, fase, prioridade FROM frotas ORDER BY frota")]
    frentes = sorted({str(f["frente"]) for f in frotas if f.get("frente")})
    insp = [
        {"matricula": r["matricula"], "nome": r["nome"], "perfil": r["perfil"], "sal": r["sal"],
         "pin_hash": r["pin_hash"], "ativo": bool(r["ativo"])}
        for r in con.execute("SELECT * FROM inspetores ORDER BY nome")
    ]
    meta = con.execute("SELECT valor FROM meta WHERE chave='cadastro_atualizado_em'").fetchone()
    return {"ok": True, "frotas": frotas, "frentes": frentes, "inspetores": insp,
            "atualizado_em": meta["valor"] if meta else None}


def gravar_eventos(con, registros: list, aparelho: str = "") -> dict:
    return gravar_inspecoes(con, registros, aparelho, tabela="eventos")


def gravar_inspecoes(con, registros: list, aparelho: str = "", tabela: str = "inspecoes") -> dict:
    aceitos, recusados = [], []
    validar = validar_evento if tabela == "eventos" else validar_inspecao
    for reg in registros[:MAX_LOTE]:
        rid = reg.get("id") if isinstance(reg, dict) else None
        motivo = validar(reg)
        if not motivo and not inspetor_ativo(con, reg.get("autor")):
            motivo = "inspetor não autorizado"
        if motivo:
            recusados.append({"id": rid, "motivo": motivo})
            continue
        existe = con.execute(f"SELECT autor FROM {tabela} WHERE id=?", (rid,)).fetchone()
        if existe:   # upsert idempotente: inspeção é imutável, reenvio só confirma
            if existe["autor"] != reg["autor"]:
                recusados.append({"id": rid, "motivo": "id já usado por outro autor"})
            else:
                aceitos.append(rid)
            continue
        d = dict(reg["data"])
        d["id"] = rid
        d["status"] = "PENDENTE"
        if tabela == "eventos":
            con.execute(
                "INSERT INTO eventos (id, autor, frota, tipo, data, status, recebido_em, aparelho, json) VALUES (?,?,?,?,?,?,?,?,?)",
                (rid, str(reg["autor"]), str(d["frota"]), d["tipo"], d["data"], "PENDENTE", agora(), aparelho, json.dumps(d, ensure_ascii=False)),
            )
        else:
            con.execute(
                "INSERT INTO inspecoes (id, autor, frota, data, status, recebido_em, aparelho, json) VALUES (?,?,?,?,?,?,?,?)",
                (rid, str(reg["autor"]), str(d["frota"]), d["data"], "PENDENTE", agora(), aparelho, json.dumps(d, ensure_ascii=False)),
            )
        aceitos.append(rid)
    return {"ok": True, "aceitos": aceitos, "recusados": recusados}


def gravar_cancelamento(con, matricula: str, c: dict) -> dict:
    admin = exige_admin(con, matricula)
    if not isinstance(c, dict):
        raise HTTPException(400, "cancelamento inválido")
    rid, autor = str(c.get("id") or ""), str(c.get("autor") or "")
    motivo = str(c.get("motivo_cancelamento") or "").strip()
    if not rid or not autor:
        raise HTTPException(400, "cancelamento sem id/autor")
    if len(motivo) < 5:
        raise HTTPException(400, "motivo do cancelamento obrigatório")
    if str(c.get("cancelado_por")) != admin["matricula"]:
        raise HTTPException(403, "cancelado_por diferente do usuário ADMIN")
    chave = f"{autor}__{rid}"
    existente = con.execute("SELECT json FROM cancelamentos WHERE chave=?", (chave,)).fetchone()
    if existente:
        return {"ok": True, "chave": chave, "cancelamento": json.loads(existente["json"])}
    insp = (con.execute("SELECT status, json FROM inspecoes WHERE id=?", (rid,)).fetchone()
            or con.execute("SELECT status, json FROM eventos WHERE id=?", (rid,)).fetchone())
    no_dash = bool(insp and insp["status"] == "PROCESSADO")
    d = json.loads(insp["json"]) if insp else {}
    reg = {
        "autor": autor, "id": rid, "frota": str(d.get("frota", c.get("frota", ""))), "data": d.get("data", c.get("data", "")),
        "horimetro": d.get("horimetro", c.get("horimetro", 0)),
        "status_anterior": "PROCESSADO" if no_dash else "PENDENTE", "estava_no_dashboard": no_dash,
        "cancelado_em": str(c.get("cancelado_em") or agora()), "cancelado_por": admin["matricula"],
        "motivo_cancelamento": motivo[:1000], "sync": "PENDENTE",
    }
    con.execute("INSERT INTO cancelamentos (chave, id, autor, sync, recebido_em, json) VALUES (?,?,?,?,?,?)",
                (chave, rid, autor, "PENDENTE", agora(), json.dumps(reg, ensure_ascii=False)))
    return {"ok": True, "chave": chave, "cancelamento": reg}


def gravar_inspetor(con, matricula: str, i: dict) -> dict:
    admin = exige_admin(con, matricula)
    if not isinstance(i, dict):
        raise HTTPException(400, "inspetor inválido")
    m = str(i.get("matricula") or "").strip()
    if not RE_MATRICULA.match(m):
        raise HTTPException(400, "matrícula inválida")
    nome = str(i.get("nome") or "").strip()[:120]
    perfil = i.get("perfil")
    if not nome or perfil not in ("INSPETOR", "ADMIN"):
        raise HTTPException(400, "nome/perfil inválidos")
    sal, ph = str(i.get("sal") or ""), str(i.get("pin_hash") or "").lower()
    if not sal or not RE_HASH.match(ph):
        raise HTTPException(400, "PIN (sal/hash) inválido")
    ativo = 0 if i.get("ativo") in (False, 0, "0", "NÃO") else 1
    if m == admin["matricula"] and (not ativo or perfil != "ADMIN"):
        raise HTTPException(400, "o ADMIN não pode se desativar nem tirar o próprio perfil")
    con.execute(
        "INSERT INTO inspetores (matricula, nome, perfil, sal, pin_hash, ativo, atualizado_em, atualizado_por) VALUES (?,?,?,?,?,?,?,?) "
        "ON CONFLICT(matricula) DO UPDATE SET nome=excluded.nome, perfil=excluded.perfil, sal=excluded.sal, pin_hash=excluded.pin_hash, "
        "ativo=excluded.ativo, atualizado_em=excluded.atualizado_em, atualizado_por=excluded.atualizado_por",
        (m, nome, perfil, sal, ph, ativo, agora(), admin["matricula"]),
    )
    con.execute("INSERT OR REPLACE INTO meta (chave, valor) VALUES ('cadastro_atualizado_em', ?)", (agora(),))
    return {"ok": True, "matricula": m}


def status(con, ids: list, chaves: list) -> dict:
    out_i, out_c = {}, {}
    for rid in list(ids or [])[:2000]:
        r = (con.execute("SELECT status, processado_em FROM inspecoes WHERE id=?", (str(rid),)).fetchone()
             or con.execute("SELECT status, processado_em FROM eventos WHERE id=?", (str(rid),)).fetchone())
        if r:
            out_i[rid] = {"status": r["status"], "processado_em": r["processado_em"]}
    for k in list(chaves or [])[:2000]:
        r = con.execute("SELECT sync FROM cancelamentos WHERE chave=?", (str(k),)).fetchone()
        if r:
            out_c[k] = {"sync": r["sync"]}
    return {"ok": True, "inspecoes": out_i, "cancelamentos": out_c}


def exportar(con) -> dict:
    """Formato que o agente lê (leitura.json)."""
    # Todos os inspetores cadastrados (inclusive desativados): o servidor já recusou na chegada quem não
    # estava autorizado, e o agente descarta as inspeções de quem não está em `autorizados` -- se a lista
    # tivesse só os ativos, desativar um inspetor apagaria o histórico dele do dashboard.
    autorizados = [r["matricula"] for r in con.execute("SELECT matricula FROM inspetores ORDER BY matricula")]
    docs = []
    for r in con.execute("SELECT id, autor, status, processado_em, json FROM inspecoes ORDER BY recebido_em, id"):
        d = json.loads(r["json"])
        d["status"] = r["status"]
        if r["processado_em"]:
            d["processado_em"] = r["processado_em"]
        docs.append({"id": r["id"], "autor": r["autor"], "data": d})
    canc = {}
    for r in con.execute("SELECT chave, sync, json FROM cancelamentos ORDER BY recebido_em"):
        c = json.loads(r["json"])
        c["sync"] = r["sync"]
        canc[r["chave"]] = c
    eventos = []
    for r in con.execute("SELECT id, autor, status, processado_em, json FROM eventos ORDER BY recebido_em, id"):
        d = json.loads(r["json"])
        d["status"] = r["status"]
        if r["processado_em"]:
            d["processado_em"] = r["processado_em"]
        eventos.append({"id": r["id"], "autor": r["autor"], "data": d})
    return {"autorizados": autorizados, "docs": docs, "cancelamentos": canc, "eventos": eventos}


def listar_admin(con, matricula: str) -> dict:
    exige_admin(con, matricula)
    e = exportar(con)
    return {"ok": True, "docs": [{**d, "status": d["data"].get("status"), "processado_em": d["data"].get("processado_em")} for d in e["docs"]],
            "cancelamentos": e["cancelamentos"],
            "eventos": [{**x, "status": x["data"].get("status"), "processado_em": x["data"].get("processado_em")} for x in e["eventos"]]}


def marcar(con, processados: list, cancelamentos_ok: list) -> dict:
    n_i = n_c = 0
    for p in processados or []:
        rid = p.get("id") if isinstance(p, dict) else p
        quando = (p.get("processado_em") if isinstance(p, dict) else None) or agora()
        for tabela in ("inspecoes", "eventos"):
            r = con.execute(f"SELECT json FROM {tabela} WHERE id=?", (str(rid),)).fetchone()
            if not r:
                continue
            d = json.loads(r["json"])
            d["status"], d["processado_em"] = "PROCESSADO", quando
            con.execute(f"UPDATE {tabela} SET status='PROCESSADO', processado_em=?, json=? WHERE id=?",
                        (quando, json.dumps(d, ensure_ascii=False), str(rid)))
            n_i += 1
            break
    for k in cancelamentos_ok or []:
        r = con.execute("SELECT json FROM cancelamentos WHERE chave=?", (str(k),)).fetchone()
        if not r:
            continue
        c = json.loads(r["json"])
        c["sync"] = "OK"
        con.execute("UPDATE cancelamentos SET sync='OK', json=? WHERE chave=?", (json.dumps(c, ensure_ascii=False), str(k)))
        n_c += 1
    return {"ok": True, "inspecoes": n_i, "cancelamentos": n_c}


def publicar_frotas(con, frotas: list) -> dict:
    con.execute("DELETE FROM frotas")
    n = 0
    for f in frotas or []:
        if not isinstance(f, dict) or not f.get("frota"):
            continue
        fase = str(f.get("fase") or "1")
        con.execute(
            "INSERT OR REPLACE INTO frotas (frota, modelo, unidade, frente, ult_horimetro, ult_data, fase, prioridade, atualizado_em) VALUES (?,?,?,?,?,?,?,?,?)",
            (str(f["frota"]), f.get("modelo"), f.get("unidade"), None if f.get("frente") in (None, "") else str(f.get("frente")),
             f.get("ult_horimetro"), f.get("ult_data"), "2" if fase == "2" else "1",
             None if f.get("prioridade") in (None, "") else str(f.get("prioridade")), agora()),
        )
        n += 1
    con.execute("INSERT OR REPLACE INTO meta (chave, valor) VALUES ('cadastro_atualizado_em', ?)", (agora(),))
    return {"ok": True, "frotas": n}


# ---------------------------------------------------------------- app HTTP
def criar_app() -> FastAPI:
    iniciar_db()
    app = FastAPI(title="Rodantes – sincronização", version="1.0.0")
    origens = [o.strip() for o in os.environ.get("RODANTES_CORS", "*").split(",") if o.strip()]
    app.add_middleware(CORSMiddleware, allow_origins=origens, allow_methods=["GET", "POST", "OPTIONS"],
                       allow_headers=["Authorization", "Content-Type", "X-Aparelho"], max_age=86400)

    @app.exception_handler(HTTPException)
    async def _erro(_req, exc: HTTPException):
        codigo = "acesso" if exc.status_code == 401 else "dados"   # 403 = perfil: recusa do registro
        return JSONResponse({"ok": False, "erro": exc.detail, "codigo": codigo}, status_code=exc.status_code)

    async def corpo(req: Request) -> dict:
        try:
            d = json.loads((await req.body()) or b"{}")
        except ValueError:
            raise HTTPException(400, "JSON inválido")
        if not isinstance(d, dict):
            raise HTTPException(400, "JSON inválido")
        return d

    @app.get("/api/saude")
    def saude():
        return {"ok": True, "hora": agora()}

    @app.get("/api/cadastro")
    def get_cadastro(_tk: str = Depends(exige_aparelho)):
        with conectar() as con:
            return cadastro(con)

    @app.post("/api/inspecoes")
    async def post_inspecoes(req: Request, _tk: str = Depends(exige_aparelho), x_aparelho: str | None = Header(default=None)):
        d = await corpo(req)
        regs = d.get("registros")
        if not isinstance(regs, list):
            raise HTTPException(400, "registros ausentes")
        with transacao() as con:
            return gravar_inspecoes(con, regs, (x_aparelho or "")[:60])

    @app.post("/api/eventos")
    async def post_eventos(req: Request, _tk: str = Depends(exige_aparelho), x_aparelho: str | None = Header(default=None)):
        d = await corpo(req)
        regs = d.get("registros")
        if not isinstance(regs, list):
            raise HTTPException(400, "registros ausentes")
        with transacao() as con:
            return gravar_eventos(con, regs, (x_aparelho or "")[:60])

    @app.post("/api/cancelamentos")
    async def post_cancelamento(req: Request, _tk: str = Depends(exige_aparelho)):
        d = await corpo(req)
        with transacao() as con:
            return gravar_cancelamento(con, d.get("matricula"), d.get("cancelamento"))

    @app.post("/api/status")
    async def post_status(req: Request, _tk: str = Depends(exige_aparelho)):
        d = await corpo(req)
        with conectar() as con:
            return status(con, d.get("ids"), d.get("chaves"))

    @app.post("/api/inspetores")
    async def post_inspetor(req: Request, _tk: str = Depends(exige_aparelho)):
        d = await corpo(req)
        with transacao() as con:
            return gravar_inspetor(con, d.get("matricula"), d.get("inspetor"))

    @app.get("/api/inspecoes")
    def get_inspecoes(matricula: str, _tk: str = Depends(exige_aparelho)):
        with conectar() as con:
            return listar_admin(con, matricula)

    @app.get("/api/exportar")
    def get_exportar(_tk: str = Depends(exige_agente)):
        with conectar() as con:
            return exportar(con)

    @app.post("/api/marcar")
    async def post_marcar(req: Request, _tk: str = Depends(exige_agente)):
        d = await corpo(req)
        with transacao() as con:
            return marcar(con, d.get("processados"), d.get("cancelamentos_ok"))

    @app.post("/api/frotas")
    async def post_frotas(req: Request, _tk: str = Depends(exige_agente)):
        d = await corpo(req)
        if not isinstance(d.get("frotas"), list):
            raise HTTPException(400, "frotas ausentes")
        with transacao() as con:
            return publicar_frotas(con, d["frotas"])

    app_dir = os.environ.get("RODANTES_APP_DIR")
    if app_dir:
        from fastapi.staticfiles import StaticFiles
        app.mount("/app", StaticFiles(directory=app_dir, html=True), name="app")
    return app


# ---------------------------------------------------------------- linha de comando
def cmd_criar_admin(a):
    iniciar_db()
    pin = a.pin or getpass.getpass("PIN (4 a 6 dígitos): ")
    if not re.fullmatch(r"\d{4,6}", pin):
        sys.exit("PIN inválido")
    sal = secrets.token_hex(16)
    with transacao() as con:
        con.execute(
            "INSERT OR REPLACE INTO inspetores (matricula, nome, perfil, sal, pin_hash, ativo, atualizado_em, atualizado_por) VALUES (?,?,?,?,?,1,?,?)",
            (a.matricula, a.nome, a.perfil, sal, hash_pin(sal, pin), agora(), "cli"),
        )
        con.execute("INSERT OR REPLACE INTO meta (chave, valor) VALUES ('cadastro_atualizado_em', ?)", (agora(),))
    print(f"{a.perfil} {a.matricula} gravado em {caminho_db()}")


def cmd_importar_frotas(a):
    iniciar_db()
    dados = json.loads(Path(a.arquivo).read_text(encoding="utf-8"))
    frotas = dados.get("frotas", dados) if isinstance(dados, dict) else dados
    with transacao() as con:
        print(publicar_frotas(con, frotas))


def main():
    ap = argparse.ArgumentParser(description="API de sincronização das inspeções de rodantes")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("servir")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    c = sub.add_parser("criar-admin", help="cria/atualiza um inspetor direto no banco (primeiro ADMIN)")
    c.add_argument("--matricula", required=True)
    c.add_argument("--nome", required=True)
    c.add_argument("--perfil", default="ADMIN", choices=["ADMIN", "INSPETOR"])
    c.add_argument("--pin", help="(evite: fica no histórico do terminal) se omitido, é pedido")
    f = sub.add_parser("importar-frotas")
    f.add_argument("arquivo")
    a = ap.parse_args()
    if a.cmd == "servir":
        import uvicorn
        if not _tokens("RODANTES_TOKENS_APARELHO") or not _tokens("RODANTES_TOKEN_AGENTE"):
            print("ATENÇÃO: defina RODANTES_TOKENS_APARELHO e RODANTES_TOKEN_AGENTE.", file=sys.stderr)
        uvicorn.run(criar_app(), host=a.host, port=a.port)
    elif a.cmd == "criar-admin":
        cmd_criar_admin(a)
    else:
        cmd_importar_frotas(a)


if __name__ == "__main__":
    main()
