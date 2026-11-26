"""AGENTE FALSO para testar o sincronizar.py (não é o rodantes_agente.py real)."""
import argparse
import json
import sys
from pathlib import Path


def mesclar(a):
    base_p, app = Path(a.base), json.loads(Path(a.app).read_text(encoding="utf-8"))
    base = json.loads(base_p.read_text(encoding="utf-8")) if base_p.exists() else {"docs": [], "cancelamentos": {}}
    ids = {d["id"] for d in base["docs"]}
    novos = 0
    for d in app["docs"]:
        if d["id"] not in ids:           # só acrescenta
            base["docs"].append(d)
            novos += 1
    for k, v in app["cancelamentos"].items():
        base["cancelamentos"].setdefault(k, v)
    base_p.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
    print(f"mescla: {novos} novas")


def atualizar(a):
    import openpyxl
    base = json.loads(Path(a.app).read_text(encoding="utf-8"))
    canc = {v["id"] for v in base["cancelamentos"].values()}
    ult = {}
    for d in base["docs"]:
        if d["id"] in canc:
            continue
        x = d["data"]
        if x["frota"] not in ult or (x["data"], x["horimetro"]) > (ult[x["frota"]]["data"], ult[x["frota"]]["horimetro"]):
            ult[x["frota"]] = x
    saida = Path(a.saida)
    saida.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Planejamento"
    # mesmos cabeçalhos da aba Planejamento do rodantes_agente.py real (horímetro acumulado != painel)
    ws.append(["frota", "modelo", "unidade", "frente", "fase", "proximo_evento", "horimetro_atual", "horimetro_painel",
               "h_planejado_painel", "data_ultima_inspecao", "prioridade"])
    ordem = ["CRÍTICO", "ALTO", "MÉDIO", "BAIXO"]
    for i, (f, x) in enumerate(sorted(ult.items(), key=lambda t: -(t[1].get("indice_previa") or 0))):
        ws.append([f, x["modelo"], x["unidade"].upper(), x["frente"], "2ª VIDA (GIRADA)" if x.get("girada") == "SIM" else "1ª VIDA",
                   "GIRO P&B", x["horimetro"] + 5000, x["horimetro"], x["horimetro"] + 300, x["data"], ordem[min(i, 3)]])
    wb.save(saida / "Base_Rodantes.xlsx")
    print("planejamento ok")


ap = argparse.ArgumentParser()
sub = ap.add_subparsers(dest="cmd", required=True)
m = sub.add_parser("mesclar-base"); m.add_argument("--base"); m.add_argument("--app")
u = sub.add_parser("atualizar")
for k in ("--laudo", "--entradas", "--saida", "--app"):
    u.add_argument(k)
a = ap.parse_args()
mesclar(a) if a.cmd == "mesclar-base" else atualizar(a)
sys.exit(0)
