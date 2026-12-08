"""EXPORTADOR FALSO para testar o sincronizar.py (não é o exportar_dashboard.py real)."""
import argparse
import json
from pathlib import Path

DATASETS = ["frotas", "ultimo_rodante", "padroes", "ciclos", "auditoria_resumo", "auditoria_achados", "resumo",
            "safra_frotas", "safra_trocas", "safra_padroes", "safra_resumo", "gerencial", "gerencial_grupos",
            "prioridade_unidade", "agenda", "buchas", "intervencoes"]
ap = argparse.ArgumentParser()
for k in ("--laudo", "--entradas", "--saida", "--app"):
    ap.add_argument(k)
a = ap.parse_args()
base = json.loads(Path(a.app).read_text(encoding="utf-8"))
canc = {v["id"] for v in base["cancelamentos"].values()}
validas = [d for d in base["docs"] if d["id"] not in canc]
out = Path(a.saida)
out.mkdir(parents=True, exist_ok=True)
for ds in DATASETS:
    (out / f"{ds}.json").write_text(json.dumps({"dataset": ds, "inspecoes": len(validas)}), encoding="utf-8")
print("dashboard ok")
