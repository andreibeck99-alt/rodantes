"""Teste do sincronizar.py com um backend falso (em memória) e um agente falso."""
import copy
import json
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
import sincronizar  # noqa: E402

TOKEN = "token-de-teste-agente"


def ficha(id_, frota, data, h, autor, indice, status="PENDENTE"):
    return {"id": id_, "autor": autor, "data": {"id": id_, "frota": frota, "data": data, "horimetro": h, "modelo": "CH570",
            "unidade": "Clementina", "frente": "F1", "inspetor": "Teste", "girada": "NÃO", "elo_le": 38.0,
            "indice_previa": indice, "avisos": 0, "status": status, "criado_por": autor, "origem": "PWA"}}


class Falso:
    def __init__(self):
        self.docs = [ficha("9001_2026-11-20_1", "9001", "2026-11-20", 1000.0, "111", 40),
                     ficha("9002_2026-11-21_2", "9002", "2026-11-21", 2000.5, "111", 80),
                     ficha("9003_2026-11-22_3", "9003", "2026-11-22", 300.0, "222", 10)]
        self.canc = {"222__9003_2026-11-22_3": {"autor": "222", "id": "9003_2026-11-22_3", "frota": "9003", "data": "2026-11-22",
                     "horimetro": 300.0, "status_anterior": "PENDENTE", "estava_no_dashboard": False,
                     "cancelado_em": "2026-11-23T10:00:00Z", "cancelado_por": "999", "motivo_cancelamento": "medida errada", "sync": "PENDENTE"}}
        self.frotas = [{"frota": "9001", "modelo": "CH570", "unidade": "Clementina", "frente": "F1", "fase": "1", "prioridade": "2"},
                       {"frota": "7777", "modelo": "CH950", "unidade": "Queiroz", "frente": "F9", "fase": "1", "prioridade": None}]
        self.chamadas = []

    def tratar(self, op, corpo):
        self.chamadas.append(op)
        if op == "exportar":
            return {"autorizados": ["111", "222", "999"], "docs": copy.deepcopy(self.docs), "cancelamentos": copy.deepcopy(self.canc)}
        if op == "marcar":
            ids = {p["id"]: p["processado_em"] for p in corpo["processados"]}
            for d in self.docs:
                if d["id"] in ids:
                    d["data"]["status"], d["data"]["processado_em"] = "PROCESSADO", ids[d["id"]]
            for k in corpo["cancelamentos_ok"]:
                self.canc[k]["sync"] = "OK"
            return {"ok": True}
        if op == "cadastro":
            return {"ok": True, "frotas": copy.deepcopy(self.frotas), "inspetores": []}
        if op == "publicar_cadastro":
            self.frotas = corpo["frotas"]
            return {"ok": True}
        return {"ok": False, "erro": "op desconhecida"}


@pytest.fixture
def servidor():
    falso = Falso()
    rotas = {"/api/exportar": "exportar", "/api/marcar": "marcar", "/api/cadastro": "cadastro", "/api/frotas": "publicar_cadastro"}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, code=200):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def _corpo(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self):
            if self.path.startswith("/echo"):       # destino do redirect (como o Apps Script)
                return self._json(H.pendente)
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                return self._json({"ok": False, "erro": "token"}, 401)
            self._json(falso.tratar(rotas[self.path], {}))

        def do_POST(self):
            c = self._corpo()
            if self.path == "/exec":                # Apps Script: responde com 302 para /echo
                if c.get("token") != TOKEN:
                    H.pendente = {"ok": False, "erro": "Token inválido.", "codigo": "acesso"}
                else:
                    H.pendente = falso.tratar(c["op"], c)
                self.send_response(302)
                self.send_header("Location", "/echo?u=1")
                self.end_headers()
                return
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                return self._json({"ok": False, "erro": "token"}, 401)
            self._json(falso.tratar(rotas[self.path], c))

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield falso, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def preparar(tmp_path):
    ag = tmp_path / "agente"
    shutil.copytree(RAIZ / "tests" / "fixtures" / "agente_falso", ag)
    (tmp_path / "LAUDO.xlsm").write_bytes(b"")
    (tmp_path / "entradas").mkdir()
    return ag


def args(ag, tmp_path, backend, url):
    return ["--agente-dir", str(ag), "--laudo", str(tmp_path / "LAUDO.xlsm"), "--entradas", str(tmp_path / "entradas"),
            "--backend", backend, "--endpoint", url + ("/exec" if backend == "apps_script" else ""),
            "--log", str(tmp_path / "logs" / "sync.log")]


@pytest.mark.parametrize("backend", ["api", "apps_script"])
def test_sincronizar_ponta_a_ponta(servidor, tmp_path, monkeypatch, backend):
    falso, url = servidor
    monkeypatch.setenv("RODANTES_TOKEN_AGENTE", TOKEN)
    ag = preparar(tmp_path)
    assert sincronizar.main(args(ag, tmp_path, backend, url)) == 0

    # 1. leitura.json no contrato
    leitura = json.loads((ag / "leitura.json").read_text(encoding="utf-8"))
    assert set(leitura) == {"autorizados", "docs", "cancelamentos", "eventos"}   # eventos: giro/destruição do app
    assert leitura["docs"][0].keys() == {"id", "autor", "data"}
    # 2. base gerada com as 3 inspeções
    base = json.loads((ag / "base_inspecoes_app.json").read_text(encoding="utf-8"))
    assert {d["id"] for d in base["docs"]} == {d["id"] for d in falso.docs}
    # 4. todos os datasets do dashboard
    for ds in sincronizar.DATASETS:
        assert (ag / "dash" / f"{ds}.json").exists(), ds
    # 5. marcadas: 2 processadas (a cancelada não), cancelamento OK
    st = {d["id"]: d["data"]["status"] for d in falso.docs}
    assert st == {"9001_2026-11-20_1": "PROCESSADO", "9002_2026-11-21_2": "PROCESSADO", "9003_2026-11-22_3": "PENDENTE"}
    assert falso.canc["222__9003_2026-11-22_3"]["sync"] == "OK"
    # 6. cadastro publicado: fase/prioridade do planejamento, frente preservada, frota fora do plano mantida
    fr = {f["frota"]: f for f in falso.frotas}
    assert fr["9001"]["frente"] == "F1" and fr["9001"]["ult_horimetro"] == 1000.0 and fr["9001"]["ult_data"] == "2026-11-20"
    assert fr["9002"]["prioridade"] == "CRÍTICO" and fr["9001"]["prioridade"] == "ALTO" and fr["9002"]["fase"] == "1"
    assert fr["9001"]["unidade"] == "CLEMENTINA"
    assert "7777" in fr and "9003" not in fr
    # 7. LEIAME
    leia = (ag / "dash" / "LEIAME_ATUALIZACAO.txt").read_text(encoding="utf-8")
    assert "INSPEÇÕES NOVAS (2)" in leia and "CANCELADAS APLICADAS (1)" in leia and "medida errada" in leia
    assert "Frota 9002: — -> CRÍTICO" in leia and "Frota 9001: 2 -> ALTO" in leia
    assert (tmp_path / "logs" / "sync.log").read_text(encoding="utf-8").count("concluído") == 1

    # segunda rodada: nada novo, base não encolhe
    assert sincronizar.main(args(ag, tmp_path, backend, url)) == 0
    leia2 = (ag / "dash" / "LEIAME_ATUALIZACAO.txt").read_text(encoding="utf-8")
    assert "INSPEÇÕES NOVAS (0)" in leia2 and "CANCELADAS APLICADAS (0)" in leia2
    base2 = json.loads((ag / "base_inspecoes_app.json").read_text(encoding="utf-8"))
    assert len(base2["docs"]) == 3


def test_token_errado_falha_sem_tocar_na_base(servidor, tmp_path, monkeypatch):
    _, url = servidor
    monkeypatch.setenv("RODANTES_TOKEN_AGENTE", "errado")
    ag = preparar(tmp_path)
    assert sincronizar.main(args(ag, tmp_path, "api", url)) == 1
    assert not (ag / "base_inspecoes_app.json").exists()


def test_mescla_que_apaga_e_bloqueada(servidor, tmp_path, monkeypatch):
    falso, url = servidor
    monkeypatch.setenv("RODANTES_TOKEN_AGENTE", TOKEN)
    ag = preparar(tmp_path)
    (ag / "base_inspecoes_app.json").write_text(json.dumps({"docs": [{"id": "antigo_1", "data": {}}], "cancelamentos": {}}))
    # agente "quebrado": a mescla reescreve a base sem o registro antigo
    (ag / "rodantes_agente.py").write_text(
        "import json,sys\nfrom pathlib import Path\n"
        "a=sys.argv\nPath(a[a.index('--base')+1]).write_text(json.dumps({'docs':[],'cancelamentos':{}}))\n", encoding="utf-8")
    assert sincronizar.main(args(ag, tmp_path, "api", url)) == 1
    assert "marcar" not in falso.chamadas


def test_planejamento_cabecalhos_variados(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "PLANEJAMENTO"
    ws.append(["Frota", "Unidade", "Horímetro", "Data última inspeção", "Vida", "Prioridade"])
    ws.append([1234, "Queiroz", "1.234,5", "05/11/2026", "GIRADA", 3])
    wb.save(tmp_path / "b.xlsx")
    r = sincronizar.ler_planejamento(tmp_path / "b.xlsx", "Planejamento", {})
    assert r == [{"frota": "1234", "modelo": None, "unidade": "Queiroz", "frente": None, "ult_horimetro": 1234.5,
                  "ult_data": "2026-11-05", "fase": "2", "prioridade": "3"}]


def test_token_em_arquivo_do_bloco_de_notas(tmp_path, monkeypatch):
    """Token salvo pelo Bloco de Notas (com BOM e quebra de linha) é lido limpo."""
    monkeypatch.delenv("RODANTES_TOKEN_AGENTE", raising=False)
    (tmp_path / "token_agente.txt").write_bytes("﻿abc123token\r\n".encode("utf-8"))
    (tmp_path / "config.ini").write_text(
        "[backend]\ntipo = apps_script\nendpoint = https://x/exec\ntoken_env = RODANTES_TOKEN_AGENTE\n"
        f"token_arquivo = {tmp_path / 'token_agente.txt'}\n[entradas]\nlaudo = L.xlsm\nentradas = E\n", encoding="utf-8")
    a = sincronizar.argparse.Namespace(config=str(tmp_path / "config.ini"), **{k: None for k in (
        "agente_dir", "python", "base", "leitura", "laudo", "entradas", "saida", "dash", "log", "backend", "endpoint")}, seco=False)
    assert sincronizar.carregar_config(a)["token"] == "abc123token"
