import json, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "integracao"))
from importar_eventos import linhas_para_eventos, main

CAB = ["id", "autor", "frota", "tipo", "data", "horimetro", "obs", "status", "recebido_em", "processado_em", "aparelho", "json"]

def test_converte_linhas(tmp_path):
    js = json.dumps({"frota": "31058", "tipo": "DESTRUICAO", "data": "2026-12-10", "horimetro": 10710, "criado_em": "x"})
    linhas = [CAB, ["EV_1", "68106", "31058", "DESTRUICAO", "2026-12-10", "10710", "", "RECEBIDO", "t", "", "cel", js],
              ["EV_2", "68083.0", "60039", "GIRO", "2026-12-09", "900", "", "PROCESSADO", "t", "2026-12-10", "cel", "{quebrado"],
              ["", "", "", "", "", "", "", "", "", "", "", ""]]
    ev, erros = linhas_para_eventos({"values": linhas})
    assert [e["id"] for e in ev] == ["EV_1", "EV_2"]
    assert ev[0]["data"]["tipo"] == "DESTRUICAO" and ev[0]["data"]["status"] == "RECEBIDO"
    assert ev[1]["autor"] == "68083" and ev[1]["data"]["frota"] == "60039" and ev[1]["data"]["processado_em"] == "2026-12-10"
    assert len(erros) == 1
    aba, leit = tmp_path / "aba.json", tmp_path / "leitura.json"
    aba.write_text(json.dumps(linhas)); leit.write_text(json.dumps({"docs": [], "cancelamentos": {}, "autorizados": ["68106"]}))
    main([str(aba), str(leit)])
    out = json.loads(leit.read_text())
    assert len(out["eventos"]) == 2 and out["autorizados"] == ["68106"]

def test_aba_inexistente(tmp_path):
    leit = tmp_path / "leitura.json"; leit.write_text("{}")
    main([str(tmp_path / "nao_existe.json"), str(leit)])
    assert json.loads(leit.read_text())["eventos"] == []
