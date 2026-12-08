"""Testes da API FastAPI + SQLite (mesmo contrato do Apps Script)."""
import hashlib
import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

RAIZ = Path(__file__).resolve().parent.parent
TK_AP, TK_AG = "tk-aparelho-teste", "tk-agente-teste"


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("RODANTES_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("RODANTES_TOKENS_APARELHO", TK_AP)
    monkeypatch.setenv("RODANTES_TOKEN_AGENTE", TK_AG)
    spec = importlib.util.spec_from_file_location("api_app", RAIZ / "server" / "api" / "app.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    c = TestClient(m.criar_app())
    with m.transacao() as con:   # ADMIN inicial (dados fictícios)
        con.execute("INSERT INTO inspetores VALUES ('900','Admin Teste','ADMIN','s1',?,1,'','')", (m.hash_pin("s1", "1234"),))
    c.m = m
    return c


AP = {"Authorization": f"Bearer {TK_AP}"}
AG = {"Authorization": f"Bearer {TK_AG}"}


def reg(autor="101", frota="9001", data="2026-11-20", ts=1):
    i = f"{frota}_{data}_{ts}"
    return {"id": i, "autor": autor, "data": {"id": i, "frota": frota, "data": data, "horimetro": 1000.5, "elo_le": 38.2,
            "elo_ld": None, "criado_por": autor, "status": "PENDENTE", "origem": "PWA"}}


def inspetor(m, perfil="INSPETOR", ativo=True):
    sal = "abc"
    return {"matricula": m, "nome": "Insp " + m, "perfil": perfil, "sal": sal,
            "pin_hash": hashlib.sha256(f"{sal}:4321".encode()).hexdigest(), "ativo": ativo}


def test_token_obrigatorio(cli):
    assert cli.get("/api/cadastro").status_code == 401
    assert cli.get("/api/cadastro", headers={"Authorization": "Bearer x"}).json()["codigo"] == "acesso"
    assert cli.get("/api/exportar", headers=AP).status_code == 401      # aparelho não exporta
    assert cli.get("/api/cadastro", headers=AP).json()["inspetores"][0]["matricula"] == "900"


def test_so_admin_cadastra_inspetor(cli):
    r = cli.post("/api/inspetores", headers=AP, json={"matricula": "101", "inspetor": inspetor("102")})
    assert r.status_code == 403
    r = cli.post("/api/inspetores", headers=AP, json={"matricula": "900", "inspetor": inspetor("101")})
    assert r.json()["ok"]
    r = cli.post("/api/inspetores", headers=AP, json={"matricula": "900", "inspetor": inspetor("900", "ADMIN", False)})
    assert r.status_code == 400   # não se desativa


def test_inspecao_idempotente_e_autorizacao(cli):
    cli.post("/api/inspetores", headers=AP, json={"matricula": "900", "inspetor": inspetor("101")})
    corpo = {"matricula": "101", "registros": [reg(), reg("555", ts=2)]}
    r = cli.post("/api/inspecoes", headers=AP, json=corpo).json()
    assert r["aceitos"] == ["9001_2026-11-20_1"]
    assert r["recusados"] == [{"id": "9001_2026-11-20_2", "motivo": "inspetor não autorizado"}]
    for _ in range(3):   # reenvio não duplica
        assert cli.post("/api/inspecoes", headers=AP, json=corpo).json()["aceitos"] == ["9001_2026-11-20_1"]
    e = cli.get("/api/exportar", headers=AG).json()
    assert len(e["docs"]) == 1 and e["autorizados"] == ["101", "900"]
    # mesmo id por outro autor é recusado
    cli.post("/api/inspetores", headers=AP, json={"matricula": "900", "inspetor": inspetor("102")})
    outro = reg("102"); outro["data"]["criado_por"] = "102"
    assert cli.post("/api/inspecoes", headers=AP, json={"registros": [outro]}).json()["recusados"][0]["motivo"] == "id já usado por outro autor"
    # inspetor desativado deixa de poder enviar
    cli.post("/api/inspetores", headers=AP, json={"matricula": "900", "inspetor": inspetor("101", ativo=False)})
    assert cli.post("/api/inspecoes", headers=AP, json={"registros": [reg(ts=9)]}).json()["recusados"]
    # ...mas o que ele já lançou continua indo para o agente (autorizados inclui desativados)
    e = cli.get("/api/exportar", headers=AG).json()
    assert "101" in e["autorizados"] and any(d["autor"] == "101" for d in e["docs"])


def test_validacao_da_ficha(cli):
    cli.post("/api/inspetores", headers=AP, json={"matricula": "900", "inspetor": inspetor("101")})
    ruins = []
    r = reg(ts=3); r["data"]["horimetro"] = "abc"; ruins.append(r)
    r = reg(ts=4); r["data"]["elo_le"] = "38"; ruins.append(r)
    r = reg(ts=5); r["id"] = "x_1"; r["data"]["id"] = "x_1"; ruins.append(r)
    r = reg(ts=6); r["data"]["criado_por"] = "900"; ruins.append(r)
    out = cli.post("/api/inspecoes", headers=AP, json={"registros": ruins}).json()
    assert out["aceitos"] == [] and len(out["recusados"]) == 4


def test_cancelamento_so_admin_marcar_e_status(cli):
    cli.post("/api/inspetores", headers=AP, json={"matricula": "900", "inspetor": inspetor("101")})
    cli.post("/api/inspecoes", headers=AP, json={"registros": [reg()]})
    rid = "9001_2026-11-20_1"
    cancel = {"autor": "101", "id": rid, "cancelado_por": "101", "motivo_cancelamento": "medida errada", "cancelado_em": "2026-11-21T10:00:00Z"}
    assert cli.post("/api/cancelamentos", headers=AP, json={"matricula": "101", "cancelamento": cancel}).status_code == 403
    # processa antes de cancelar -> estava_no_dashboard
    assert cli.post("/api/marcar", headers=AG, json={"processados": [{"id": rid, "processado_em": "2026-11-21T00:00:00Z"}], "cancelamentos_ok": []}).json()["inspecoes"] == 1
    cancel["cancelado_por"] = "900"
    r = cli.post("/api/cancelamentos", headers=AP, json={"matricula": "900", "cancelamento": cancel}).json()
    assert r["cancelamento"]["estava_no_dashboard"] is True and r["cancelamento"]["status_anterior"] == "PROCESSADO"
    assert cli.post("/api/cancelamentos", headers=AP, json={"matricula": "900", "cancelamento": cancel}).json()["chave"] == f"101__{rid}"
    e = cli.get("/api/exportar", headers=AG).json()
    assert list(e["cancelamentos"]) == [f"101__{rid}"] and e["cancelamentos"][f"101__{rid}"]["sync"] == "PENDENTE"
    assert e["docs"][0]["data"]["status"] == "PROCESSADO"
    cli.post("/api/marcar", headers=AG, json={"processados": [], "cancelamentos_ok": [f"101__{rid}"]})
    st = cli.post("/api/status", headers=AP, json={"ids": [rid], "chaves": [f"101__{rid}"]}).json()
    assert st["inspecoes"][rid]["status"] == "PROCESSADO" and st["cancelamentos"][f"101__{rid}"]["sync"] == "OK"
    sem_motivo = dict(cancel, id="outro", motivo_cancelamento="")
    assert cli.post("/api/cancelamentos", headers=AP, json={"matricula": "900", "cancelamento": sem_motivo}).status_code == 400


def test_publicar_frotas_e_cadastro(cli):
    fr = [{"frota": "9001", "modelo": "CH570", "unidade": "Clementina", "frente": "12", "ult_horimetro": 1000.0,
           "ult_data": "2026-11-20", "fase": "2", "prioridade": "1"}]
    assert cli.post("/api/frotas", headers=AP, json={"frotas": fr}).status_code == 401
    assert cli.post("/api/frotas", headers=AG, json={"frotas": fr}).json()["frotas"] == 1
    c = cli.get("/api/cadastro", headers=AP).json()
    assert c["frotas"][0]["fase"] == "2" and c["frentes"] == ["12"] and c["atualizado_em"]


def test_listar_admin(cli):
    assert cli.get("/api/inspecoes?matricula=101", headers=AP).status_code == 403
    assert cli.get("/api/inspecoes?matricula=900", headers=AP).json()["ok"]


def test_eventos_giro_destruicao(cli):
    cli.post("/api/inspetores", headers=AP, json={"matricula": "900", "inspetor": inspetor("101")})

    def ev(autor="101", tipo="DESTRUICAO", ts=1):
        i = f"EV_9001_2026-11-20_{ts}"
        return {"id": i, "autor": autor, "data": {"id": i, "tipo": tipo, "frota": "9001", "data": "2026-11-20",
                                                    "horimetro": 2500.0, "obs": "corrente nova", "criado_por": autor}}
    for _ in range(2):
        r = cli.post("/api/eventos", headers=AP, json={"registros": [ev(), ev(tipo="X", ts=2), ev(autor="555", ts=3)]}).json()
        assert r["aceitos"] == ["EV_9001_2026-11-20_1"] and len(r["recusados"]) == 2
    e = cli.get("/api/exportar", headers=AG).json()
    assert [x["id"] for x in e["eventos"]] == ["EV_9001_2026-11-20_1"] and e["eventos"][0]["data"]["tipo"] == "DESTRUICAO"
    rid = "EV_9001_2026-11-20_1"
    assert cli.post("/api/marcar", headers=AG, json={"processados": [{"id": rid, "processado_em": "2026-11-21T00:00:00Z"}], "cancelamentos_ok": []}).json()["inspecoes"] == 1
    assert cli.post("/api/status", headers=AP, json={"ids": [rid], "chaves": []}).json()["inspecoes"][rid]["status"] == "PROCESSADO"
    c = cli.post("/api/cancelamentos", headers=AP, json={"matricula": "900", "cancelamento": {
        "autor": "101", "id": rid, "cancelado_por": "900", "motivo_cancelamento": "lançado errado"}}).json()
    assert c["cancelamento"]["estava_no_dashboard"] is True and c["cancelamento"]["frota"] == "9001"
    assert cli.get("/api/inspecoes?matricula=900", headers=AP).json()["eventos"][0]["status"] == "PROCESSADO"
