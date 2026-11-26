"""Referência Python para o teste do itm.js: chama tabelas_itm.pct_desgaste.

Lê do stdin uma lista JSON [[modelo, componente, medida], ...] e devolve a lista de %.
A pasta do tabelas_itm.py vem de ITM_DIR.
"""
import importlib.util
import json
import os
import sys
from pathlib import Path

arq = Path(os.environ["ITM_DIR"]) / "tabelas_itm.py"
spec = importlib.util.spec_from_file_location("tabelas_itm", arq)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

# Se o tabelas_itm.py real usa outros nomes de componente, mapeie aqui.
NOMES = json.loads(os.environ.get("ITM_NOMES", "{}"))

out = []
for modelo, comp, medida in json.load(sys.stdin):
    r = mod.pct_desgaste(modelo, NOMES.get(comp, comp), medida)
    out.append(None if r is None else float(r))
print(json.dumps(out))
