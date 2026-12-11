"""Intervenção com data anterior às últimas inspeções: o zeramento fica na data lançada,
confirmação tardia pela inspeção e alerta quando inspeções posteriores contradizem o lançamento."""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import pandas as pd
import rodantes_agente as A

T = pd.Timestamp


def insp(datas_girada):
    return pd.DataFrame([dict(frota="7001", h_valido=True, data=T(dt), girada=g, horimetro=1000 + 10 * i,
                              frente_curta="F1", unidade="U", modelo="CH570") for i, (dt, g) in enumerate(datas_girada)])


def iv(data, tipo="GIRO", h=1150):
    return pd.DataFrame([dict(id="EV_X", frota="7001", tipo=tipo, data=T(data), horimetro=h, horimetro_painel=h, obs="", lancado_por="1", lancado_em="")])


D = insp([("2026-05-01", "NÃO"), ("2026-06-01", "NÃO"), ("2026-07-01", "NÃO"), ("2026-08-01", "NÃO"), ("2026-09-01", "SIM")])
EV_INSP = pd.DataFrame([dict(frota="7001", tipo="GIRO", fonte="INSPECAO", os="", data=T("2026-08-16"), horimetro=1035,
                             data_ant=T("2026-08-01"), data_det=T("2026-09-01"))])


def test_sem_deteccao_fica_na_data_lancada_e_alerta_contradicao():
    ach = []
    d = D[D["data"] < T("2026-09-01")]                       # inspeção de setembro ainda não existe
    ev = A.aplicar_intervencoes_app(EV_INSP.iloc[0:0], iv("2026-06-15"), ach, d)
    assert len(ev) == 1 and ev.iloc[0]["data"] == T("2026-06-15") and ev.iloc[0]["fonte"] == "APP"
    alerta = [a[4] for a in ach if "ainda marcam GIRADA = NÃO" in a[4]]
    assert alerta and "2 inspeção(ões)" in alerta[0] and "01/07/2026" in alerta[0] and "01/08/2026" in alerta[0]


def test_deteccao_tardia_confirma_e_vale_a_data_lancada():
    ach = []
    ev = A.aplicar_intervencoes_app(EV_INSP, iv("2026-06-15"), ach, D)   # 47 dias antes da inspeção anterior à detecção
    assert len(ev) == 1                                                   # não duplica
    r = ev.iloc[0]
    assert r["data"] == T("2026-06-15") and r["horimetro"] == 1150 and r["fonte"] == "INSPECAO+APP" and r["app_id"] == "EV_X"
    assert any("confirmado pela inspeção de 01/09/2026" in a[4] for a in ach)
    assert any("ainda marcam GIRADA = NÃO" in a[4] for a in ach)
    assert A.tabela_intervencoes(iv("2026-06-15"), ev).iloc[0]["situacao"] == "CONFIRMADA PELA INSPEÇÃO"


def test_deteccao_tardia_de_outro_tipo_nao_confirma():
    ach = []
    ev = A.aplicar_intervencoes_app(EV_INSP, iv("2026-06-15", tipo="DESTRUICAO"), ach, D)
    assert len(ev) == 2 and set(ev["fonte"]) == {"INSPECAO", "APP"}


def test_dentro_da_janela_sem_alerta_de_contradicao():
    ach = []
    ev = A.aplicar_intervencoes_app(EV_INSP, iv("2026-08-20"), ach, D)
    assert len(ev) == 1 and ev.iloc[0]["data"] == T("2026-08-20")
    assert not any("ainda marcam" in a[4] or "dias depois" in a[4] for a in ach)
