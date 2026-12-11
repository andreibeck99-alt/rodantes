"""Integração com o agente REAL: API FastAPI -> sincronizar.py -> rodantes_agente.py -> exportar_dashboard.py.

O laudo é sintético (dados fictícios gerados aqui, no formato CSV que `ler_laudo` aceita), com ciclos
completos de CH570 e CH950 para o agente conseguir calcular padrões. As inspeções do app entram pela API,
como viriam do PWA.
"""
import csv
import importlib.util
import json
import shutil
import socket
import sys
import threading
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import pytest

pytest.importorskip("pandas")
pytest.importorskip("numpy")
RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
import sincronizar  # noqa: E402
import tabelas_itm as T  # noqa: E402

TK_AP, TK_AG = "tk-ap-integracao", "tk-ag-integracao"
ROL = [f"rol_inf_{l}{i}" for l in ("le", "ld") for i in range(1, 9)]
CAMPOS_LAUDO = (["linha_laudo", "frota", "modelo_raw", "frente", "unidade", "status_vistoria", "data", "horimetro", "girada",
                 "elo_le", "elo_ld", "bucha_le", "bucha_ld", "passo_le", "passo_ld", "rol_sup_le", "rol_sup_ld",
                 "motriz_le", "motriz_ld", "guia_le", "guia_ld", "obs_corrente", "inspetor",
                 "elevador_le", "elevador_ld", "obs_elevador"] + ROL)


def medida(modelo, comp, pct):
    """Inverso do pct_desgaste: medida (mm) que dá `pct` na tabela ITM."""
    v = T.TABELAS[modelo][comp][2]
    pct = max(0.0, min(pct, 100.0))
    i = min(int(pct // 10), 9)
    return round(v[i] + (v[i + 1] - v[i]) * (pct - i * 10) / 10, 2)


def historico(frota, modelo, unidade, frente, inicio, h0, n):
    """n inspeções a cada 14 dias / 224 h. Corrente: 1ª vida até elo 50% (~1400 h), gira, 2ª vida até 100%
    (~2500 h no total) e troca por corrente nova. Começa no meio de um ciclo (início não observado)."""
    linhas, h, d, pct, girada = [], h0, inicio, 20.0, "NÃO"
    for k in range(n):
        if pct >= 100:
            pct, girada = 0.0, "NÃO"            # corrente nova: elo volta ao novo (salto > 2,5 mm)
        elif pct >= 50 and girada == "NÃO":
            girada = "SIM"                      # giro de pino e bucha
        r = dict(frota=frota, modelo_raw={"CH570": "JD CH570", "CH950": "CH 950"}[modelo], frente=frente, unidade=unidade,
                 status_vistoria="OK", data=d.isoformat(), horimetro=h, girada=girada,
                 elo_le=medida(modelo, "ELO", pct), elo_ld=medida(modelo, "ELO", pct + 1),
                 bucha_le=medida(modelo, "BUCHA", pct * 0.6), bucha_ld=medida(modelo, "BUCHA", pct * 0.6),
                 rol_sup_le=medida(modelo, "ROLETE_SUP", 30), rol_sup_ld=medida(modelo, "ROLETE_SUP", 30),
                 motriz_le=medida(modelo, "MOTRIZ", 40), motriz_ld=medida(modelo, "MOTRIZ", 40),
                 guia_le=medida(modelo, "RODA_GUIA", 20), guia_ld=medida(modelo, "RODA_GUIA", 20),
                 obs_corrente="", inspetor="Inspetor Fictício", elevador_le=1.0, elevador_ld=1.0, obs_elevador="S/INFO")
        if modelo == "CH570":
            r.update(passo_le=medida(modelo, "PASSO", pct * 0.8), passo_ld=medida(modelo, "PASSO", pct * 0.8))
        for c in ROL:
            r[c] = medida(modelo, "ROLETE_INF", 35)
        linhas.append(r)
        h, d, pct = h + 224, d + timedelta(days=14), pct + 9.0
    return linhas


def gravar_laudo(p: Path):
    fim = date.today() - timedelta(days=20)
    ini = fim - timedelta(days=14 * 33)
    linhas = (historico("9001", "CH570", "CLEMENTINA", "FRENTE 1", ini, 3000, 34)
              + historico("9002", "CH570", "CLEMENTINA", "FRENTE 2", ini, 8000, 34)
              + historico("9003", "CH570", "QUEIROZ", "FRENTE 5", ini, 500, 34)
              + historico("9501", "CH950", "QUEIROZ", "FRENTE 6", ini, 1200, 34))
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS_LAUDO)
        w.writeheader()
        for i, r in enumerate(linhas, 2):
            w.writerow({"linha_laudo": i, **r})
    return linhas


def porta_livre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def api(tmp_path, monkeypatch):
    import uvicorn
    monkeypatch.setenv("RODANTES_DB", str(tmp_path / "api.db"))
    monkeypatch.setenv("RODANTES_TOKENS_APARELHO", TK_AP)
    monkeypatch.setenv("RODANTES_TOKEN_AGENTE", TK_AG)
    spec = importlib.util.spec_from_file_location("api_real", RAIZ / "server" / "api" / "app.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    app = m.criar_app()
    with m.transacao() as con:
        for mat, perfil in (("900", "ADMIN"), ("101", "INSPETOR"), ("102", "INSPETOR")):
            con.execute("INSERT INTO inspetores VALUES (?,?,?,'s',?,1,'','')", (mat, "Fictício " + mat, perfil, m.hash_pin("s", "1234")))
    porta = porta_livre()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=porta, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{porta}"
    srv.should_exit = True
    th.join(5)


def chamar(url, caminho, corpo=None, token=TK_AP):
    req = urllib.request.Request(url + caminho, method="POST" if corpo is not None else "GET",
                                 data=None if corpo is None else json.dumps(corpo).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())


def ficha_pwa(frota, modelo, unidade, frente, data, horimetro, autor, pct, girada="NÃO", ts=1):
    """Ficha no formato que o PWA grava (mesmos nomes de campo do laudo padronizado)."""
    i = f"{frota}_{data}_{ts}"
    d = dict(id=i, frota=frota, data=data, horimetro=float(horimetro), frente=frente, inspetor="Inspetor Fictício",
             girada=girada, obs="lançada no PWA", modelo=modelo, unidade=unidade, indice_previa=0, avisos=0,
             status="PENDENTE", criado_em=f"{data}T10:00:00Z", criado_por=autor, origem="PWA",
             elo_le=medida(modelo, "ELO", pct), elo_ld=medida(modelo, "ELO", pct),
             bucha_le=medida(modelo, "BUCHA", pct * 0.6), bucha_ld=medida(modelo, "BUCHA", pct * 0.6),
             passo_le=medida(modelo, "PASSO", pct * 0.8) if modelo == "CH570" else None,
             passo_ld=medida(modelo, "PASSO", pct * 0.8) if modelo == "CH570" else None,
             rol_sup_le=None, rol_sup_ld=None, motriz_le=None, motriz_ld=None, guia_le=None, guia_ld=None,
             elevador_le=2.5, elevador_ld=3.25, obs_elevador="corrente do elevador soltando")
    for c in ROL:
        d[c] = None
    return {"id": i, "autor": autor, "data": d}


def test_sincronizar_com_agente_real(api, tmp_path, monkeypatch):
    ag = tmp_path / "agente"
    ag.mkdir()
    for f in ("rodantes_agente.py", "exportar_dashboard.py", "tabelas_itm.py"):
        shutil.copy(RAIZ / f, ag / f)
    laudo = tmp_path / "laudo_inspecoes.csv"
    linhas = gravar_laudo(laudo)
    (tmp_path / "entradas").mkdir()

    ult_9001 = [r for r in linhas if r["frota"] == "9001"][-1]
    d1 = (date.fromisoformat(ult_9001["data"]) + timedelta(days=7)).isoformat()
    d2 = (date.fromisoformat(ult_9001["data"]) + timedelta(days=14)).isoformat()
    valida = ficha_pwa("9001", "CH570", "Clementina", "FRENTE 1", d1, ult_9001["horimetro"] + 112, "101", 60, ult_9001["girada"], ts=1)
    cancelada = ficha_pwa("9001", "CH570", "Clementina", "FRENTE 1", d2, ult_9001["horimetro"] + 224, "101", 65, ult_9001["girada"], ts=2)
    ult_9501 = [r for r in linhas if r["frota"] == "9501"][-1]
    duplicada = ficha_pwa("9501", "CH950", "Queiroz", "FRENTE 6", ult_9501["data"], ult_9501["horimetro"], "102", 50, ts=3)
    r = chamar(api, "/api/inspecoes", {"registros": [valida, cancelada, duplicada]})
    assert len(r["aceitos"]) == 3
    chamar(api, "/api/cancelamentos", {"matricula": "900", "cancelamento": {
        "autor": "101", "id": cancelada["id"], "cancelado_por": "900", "motivo_cancelamento": "horímetro digitado errado"}})
    # inspetor 102 desativado depois de lançar: o que já foi aceito continua valendo
    chamar(api, "/api/inspetores", {"matricula": "900", "inspetor": {"matricula": "102", "nome": "Fictício 102", "perfil": "INSPETOR",
                                                                     "sal": "s", "pin_hash": "0" * 64, "ativo": False}})

    # equipe de rodantes informa QUANDO fez a intervenção. 9003: giro que a inspeção detecta entre duas inspeções;
    # 9501: intervenção depois da última inspeção (nada detectado ainda); 9002: lançamento cancelado
    h9003 = [r for r in linhas if r["frota"] == "9003"]
    k = next(n for n in range(1, len(h9003)) if h9003[n]["girada"] == "SIM" and h9003[n - 1]["girada"] == "NÃO")
    ant, det = h9003[k - 1], h9003[k]
    d_giro = (date.fromisoformat(ant["data"]) + timedelta(days=3)).isoformat()
    h_giro = ant["horimetro"] + 40.0

    def evento(frota, tipo, dia, h, ts):
        i = f"EV_{frota}_{dia}_{ts}"
        return {"id": i, "autor": "101", "data": {"id": i, "tipo": tipo, "frota": frota, "data": dia, "horimetro": float(h),
                                                    "obs": "lançado pela equipe de rodantes", "criado_em": f"{dia}T12:00:00Z",
                                                    "criado_por": "101", "origem": "PWA", "status": "PENDENTE"}}
    ev_ok = evento("9003", "GIRO", d_giro, h_giro, 1)
    d_futuro = (date.fromisoformat(ult_9501["data"]) + timedelta(days=20)).isoformat()   # fora da tolerância de 7 dias
    ev_espera = evento("9501", "", d_futuro, ult_9501["horimetro"] + 80, 2)
    ev_errado = evento("9002", "GIRO", d_giro, h_giro, 3)
    assert len(chamar(api, "/api/eventos", {"registros": [ev_ok, ev_espera, ev_errado]})["aceitos"]) == 3
    chamar(api, "/api/cancelamentos", {"matricula": "900", "cancelamento": {
        "autor": "101", "id": ev_errado["id"], "cancelado_por": "900", "motivo_cancelamento": "frota errada"}})

    monkeypatch.setenv("RODANTES_TOKEN_AGENTE", TK_AG)
    rc = sincronizar.main(["--agente-dir", str(ag), "--laudo", str(laudo), "--entradas", str(tmp_path / "entradas"),
                           "--backend", "api", "--endpoint", api, "--log", str(tmp_path / "sync.log")])
    log = (tmp_path / "sync.log").read_text(encoding="utf-8")
    assert rc == 0, log

    # base oficial: as 3 do app, com o cancelamento registrado
    base = json.loads((ag / "base_inspecoes_app.json").read_text(encoding="utf-8"))
    assert {d["id"] for d in base["docs"]} == {valida["id"], cancelada["id"], duplicada["id"]}
    assert f"101__{cancelada['id']}" in base["cancelamentos"]
    assert "102" in base["autorizados"]

    # dashboard: os 16 datasets + cadastro do app
    dash = ag / "dash"
    for ds in sincronizar.DATASETS:
        dados = json.loads((dash / f"{ds}.json").read_text(encoding="utf-8"))
        assert set(dados) == {"rows", "meta"}, ds
    assert (dash / "cadastro_app.json").exists()
    frotas = {r["frota"]: r for r in json.loads((dash / "frotas.json").read_text(encoding="utf-8"))["rows"]}
    assert set(frotas) == {"9001", "9002", "9003", "9501"}
    # a inspeção válida do app é a última da 9001; a cancelada (mais nova) ficou de fora
    assert frotas["9001"]["data_ultima_inspecao"] == d1
    assert frotas["9001"]["horimetro_painel"] == round(valida["data"]["horimetro"])
    assert frotas["9501"]["modelo"] == "CH950"
    achados = json.dumps(json.loads((dash / "auditoria_achados.json").read_text(encoding="utf-8")), ensure_ascii=False)
    resumo = json.loads((dash / "resumo.json").read_text(encoding="utf-8"))["rows"][0]
    assert resumo["ch570_n"] >= 1 and resumo["ciclos_na_media"] >= 1

    # backend: válidas e a duplicada do laudo marcadas PROCESSADO, cancelada não; cancelamento OK
    st = chamar(api, "/api/status", {"ids": [valida["id"], cancelada["id"], duplicada["id"]], "chaves": [f"101__{cancelada['id']}"]})
    assert st["inspecoes"][valida["id"]]["status"] == "PROCESSADO"
    assert st["inspecoes"][duplicada["id"]]["status"] == "PROCESSADO"
    assert st["inspecoes"][cancelada["id"]]["status"] == "PENDENTE"
    assert st["cancelamentos"][f"101__{cancelada['id']}"]["sync"] == "OK"

    # cadastro publicado para os aparelhos: horímetro do PAINEL, fase 1/2, prioridade do agente
    cad = {f["frota"]: f for f in chamar(api, "/api/cadastro")["frotas"]}
    assert set(cad) == {"9001", "9002", "9003", "9501"}
    assert cad["9001"]["ult_horimetro"] == valida["data"]["horimetro"] and cad["9001"]["ult_data"] == d1
    assert cad["9001"]["fase"] == ("2" if ult_9001["girada"] == "SIM" else "1")
    app_json = {f["frota"]: f for f in json.loads((dash / "cadastro_app.json").read_text(encoding="utf-8"))["frotas"]}
    for k, f in cad.items():   # mesmo resultado do cadastro_app.json gerado pelo exportar_dashboard.py
        assert f["prioridade"] == app_json[k]["prioridade"] and f["fase"] == app_json[k]["fase"], k
        assert round(f["ult_horimetro"]) == app_json[k]["horimetro"] and f["ult_data"] == app_json[k]["data"], k

    # elevador lançado no app chega à base do agente (aba BD_Inspecoes), sem entrar no cálculo
    import pandas as pd
    bd = pd.read_excel(ag / "saida" / "Base_Rodantes.xlsx", sheet_name="BD_Inspecoes")
    linha = bd[bd["linha_laudo"].astype(str) == f"APP:{valida['id']}"].iloc[0]
    assert float(linha["elevador_le"]) == 2.5 and float(linha["elevador_ld"]) == 3.25
    assert linha["obs_elevador"] == "corrente do elevador soltando"

    # intervenção do app: data/horímetro do giro que a INSPEÇÃO detectou; tipo e fase continuam os da inspeção
    ev_bd = pd.read_excel(ag / "saida" / "Base_Rodantes.xlsx", sheet_name="BD_Eventos")
    giro = ev_bd[ev_bd["os"].astype(str).str.contains(f"APP:{ev_ok['id']}", regex=False)]
    assert len(giro) == 1 and giro.iloc[0]["tipo"] == "GIRO" and giro.iloc[0]["fonte"] == "INSPECAO+APP"
    assert float(giro.iloc[0]["horimetro"]) == h_giro and str(giro.iloc[0]["data"])[:10] == d_giro
    # 9501: nada detectado na inspeção -> o lançamento vale sozinho; sem tipo, deduzido pela fase da frota
    criado = ev_bd[ev_bd["os"].astype(str).str.contains(f"APP:{ev_espera['id']}", regex=False)]
    tipo_9501 = "DESTRUICAO" if ult_9501["girada"] == "SIM" else "GIRO"
    assert len(criado) == 1 and criado.iloc[0]["fonte"] == "APP" and criado.iloc[0]["tipo"] == tipo_9501
    assert not ev_bd["os"].astype(str).str.contains(ev_errado["id"], regex=False).any()   # cancelado
    assert cad["9501"]["fase"] == ("1" if tipo_9501 == "DESTRUICAO" else "2")            # fase muda pelo lançamento
    st_ev = chamar(api, "/api/status", {"ids": [ev_ok["id"], ev_espera["id"], ev_errado["id"]], "chaves": []})["inspecoes"]
    assert st_ev[ev_ok["id"]]["status"] == "PROCESSADO"
    assert st_ev[ev_espera["id"]]["status"] == "PROCESSADO" and st_ev[ev_errado["id"]]["status"] == "PENDENTE"

    # dashboard: lista de intervenções e, por frota, última inspeção e última intervenção (planejamento e histórico)
    iv = {r["id"]: r for r in json.loads((dash / "intervencoes.json").read_text(encoding="utf-8"))["rows"]}
    assert set(iv) == {ev_ok["id"], ev_espera["id"]}                                     # cancelada não aparece
    assert iv[ev_ok["id"]]["situacao"] == "CONFIRMADA PELA INSPEÇÃO" and iv[ev_ok["id"]]["tipo_detectado"] == "GIRO"
    assert iv[ev_espera["id"]]["situacao"] == "SEM CONFIRMAÇÃO DA INSPEÇÃO" and iv[ev_espera["id"]]["tipo_detectado"] == tipo_9501
    fr = {r["frota"]: r for r in json.loads((dash / "frotas.json").read_text(encoding="utf-8"))["rows"]}
    assert fr["9001"]["ultima_inspecao_data"] == d1 and fr["9001"]["ultima_inspecao_origem"] == "APP"
    assert fr["9501"]["ultima_intervencao_data"] == d_futuro and fr["9501"]["ultima_intervencao_situacao"] == "SEM CONFIRMAÇÃO DA INSPEÇÃO"
    assert fr["9003"]["ultima_intervencao_tipo"] == "GIRO" and fr["9003"]["ultima_intervencao_situacao"] == "CONFIRMADA PELA INSPEÇÃO"
    assert fr["9002"]["ultima_intervencao_data"] is None                                 # só tinha a cancelada
    for ds in ("safra_frotas", "ultimo_rodante"):
        linha = json.loads((dash / f"{ds}.json").read_text(encoding="utf-8"))["rows"][0]
        assert "ultima_inspecao_data" in linha and "ultima_intervencao_situacao" in linha, ds
    plan_x = pd.read_excel(ag / "saida" / "Base_Rodantes.xlsx", sheet_name="Planejamento")
    assert {"ultima_inspecao_data", "ultima_intervencao_data", "ultima_intervencao_situacao"} <= set(plan_x.columns)

    leia = (dash / "LEIAME_ATUALIZACAO.txt").read_text(encoding="utf-8")
    assert "INSPEÇÕES NOVAS (2)" in leia and "CANCELADAS APLICADAS (2)" in leia and "horímetro digitado errado" in leia
    assert "INTERVENÇÕES DO APP APLICADAS – confirmadas pela inspeção ou valendo pelo lançamento (2)" in leia
    assert "Frota 9501" in leia and "Frota 9003" in leia
    assert "Cadastro publicado para os aparelhos: 4 frotas." in leia
    assert isinstance(achados, str)
