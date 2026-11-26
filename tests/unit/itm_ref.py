"""Referência Python para o teste do itm.js: chama tabelas_itm.pct_desgaste.

Lê do stdin uma lista JSON [[modelo, componente_do_pwa, medida], ...] e devolve a lista de %.
A pasta do tabelas_itm.py vem de ITM_DIR. O nome do componente no PWA (elo, rol_inf, guia...)
é traduzido para o nome do tabelas_itm.py (ELO, ROLETE_INF, RODA_GUIA...) pelos mesmos
apelidos usados em tools/gerar_itm_js.py.
"""
import importlib.util
import json
import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "tools"))
from gerar_itm_js import APELIDOS  # noqa: E402

arq = Path(os.environ["ITM_DIR"]) / "tabelas_itm.py"
spec = importlib.util.spec_from_file_location("tabelas_itm", arq)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def nome_original(modelo, comp):
    for k in mod.TABELAS.get(modelo, {}):
        if APELIDOS.get(str(k).lower()) == comp:
            return k
    return comp


out = []
for modelo, comp, medida in json.load(sys.stdin):
    r = mod.pct_desgaste(modelo, nome_original(modelo, comp), medida)
    out.append(None if r is None else float(r))
print(json.dumps(out))
