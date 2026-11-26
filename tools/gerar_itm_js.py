#!/usr/bin/env python3
"""
Copia as tabelas ITM de tabelas_itm.py para app/itm.js (bloco ITM-INICIO/ITM-FIM).

Uso:
    python tools/gerar_itm_js.py                      # usa ./tabelas_itm.py
    python tools/gerar_itm_js.py --origem C:\\agente   # pasta onde está tabelas_itm.py

O script procura no módulo um dicionário {modelo: {componente: [11 medidas]}}
(nomes aceitos: TABELAS, TABELAS_ITM, ITM, TABELA_ITM). Cada componente pode vir como
lista de 11 valores (0%..100%) ou como dicionário {0: v, 10: v, ..., 100: v}.
Se o seu arquivo usa outro formato, ajuste a função `extrair()`.
"""
import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DESTINO = RAIZ / "app" / "itm.js"
NOMES_DICT = ("TABELAS", "TABELAS_ITM", "ITM", "TABELA_ITM")
MODELOS = ("CH570", "CH950")
# apelidos de componentes -> nome usado no PWA
APELIDOS = {
    "elo": "elo", "altura_elo": "elo", "elos": "elo",
    "bucha": "bucha", "buchas": "bucha",
    "passo": "passo",
    "rol_inf": "rol_inf", "rolete_inferior": "rol_inf", "roletes_inferiores": "rol_inf", "rolete_inf": "rol_inf",
    "rol_sup": "rol_sup", "rolete_superior": "rol_sup", "rolete_sup": "rol_sup",
    "motriz": "motriz", "roda_motriz": "motriz",
    "guia": "guia", "roda_guia": "guia",
}
COMP_LIMITE = {"ELO": "elo", "PASSO": "passo", "BUCHA": "bucha"}


def carregar(origem: Path):
    arq = origem / "tabelas_itm.py" if origem.is_dir() else origem
    if not arq.exists():
        sys.exit(f"ERRO: não achei {arq}")
    spec = importlib.util.spec_from_file_location("tabelas_itm", arq)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, arq


def normalizar_lista(v):
    # formato do tabelas_itm.py da Clealco: (descricao, instrumento, [11 valores])
    if isinstance(v, (tuple, list)) and len(v) == 3 and isinstance(v[2], (list, tuple)):
        v = v[2]
    if isinstance(v, dict):
        chaves = sorted(v, key=lambda k: float(str(k).rstrip("%")))
        v = [v[k] for k in chaves]
    v = [float(x) for x in v]
    if len(v) != 11:
        raise ValueError(f"esperava 11 valores (0..100% de 10 em 10), recebi {len(v)}")
    return v


def extrair(mod):
    for nome in NOMES_DICT:
        d = getattr(mod, nome, None)
        if isinstance(d, dict) and d:
            break
    else:
        sys.exit("ERRO: não achei o dicionário de tabelas em tabelas_itm.py (ajuste extrair()).")
    saida = {}
    for modelo, comps in d.items():
        m = re.sub(r"[^A-Z0-9]", "", str(modelo).upper())
        if m not in MODELOS:
            continue
        saida[m] = {}
        for comp, valores in comps.items():
            c = APELIDOS.get(str(comp).strip().lower())
            if not c:
                print(f"aviso: componente ignorado {modelo}/{comp}")
                continue
            saida[m][c] = normalizar_lista(valores)
    faltam = [m for m in MODELOS if m not in saida]
    if faltam:
        sys.exit(f"ERRO: modelos sem tabela: {faltam}")
    return saida


def extrair_limites(mod):
    """LIMITE_GIRO / LIMITE_DESTRUICAO do agente -> {1: {...}, 2: {...}} (None se ausentes)."""
    g, d = getattr(mod, "LIMITE_GIRO", None), getattr(mod, "LIMITE_DESTRUICAO", None)
    if not isinstance(g, dict) or not isinstance(d, dict):
        return None
    conv = lambda x: {COMP_LIMITE[k.upper()]: float(v) for k, v in x.items() if k.upper() in COMP_LIMITE}
    return {"1": conv(g), "2": conv(d)}


def gerar_bloco(tabelas, origem_rel, ficticio, limites=None):
    linhas = [
        "  /* ITM-INICIO */",
        f"  var ITM_FICTICIO = {'true' if ficticio else 'false'};",
        f"  var ITM_ORIGEM = {json.dumps(origem_rel)};",
        f"  var LIMITES_ITM = {json.dumps(limites)};",
        "  var TABELAS = {",
    ]
    ms = list(tabelas.items())
    for i, (modelo, comps) in enumerate(ms):
        linhas.append(f"    {json.dumps(modelo)}: {{")
        cs = list(comps.items())
        for j, (c, v) in enumerate(cs):
            fim = "," if j < len(cs) - 1 else ""
            linhas.append(f"      {json.dumps(c)}: [{', '.join(repr(x) for x in v)}]{fim}")
        linhas.append("    }" + ("," if i < len(ms) - 1 else ""))
    linhas += ["  };", "  /* ITM-FIM */"]
    return "\n".join(linhas)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--origem", default=str(RAIZ), help="pasta ou arquivo tabelas_itm.py")
    ap.add_argument("--ficticio", action="store_true", help="marca as tabelas como fictícias (testes)")
    a = ap.parse_args()
    mod, arq = carregar(Path(a.origem))
    tabelas = extrair(mod)
    try:
        rel = str(arq.resolve().relative_to(RAIZ))
    except ValueError:
        rel = arq.name
    bloco = gerar_bloco(tabelas, rel.replace("\\", "/"), a.ficticio, extrair_limites(mod))
    js = DESTINO.read_text(encoding="utf-8")
    novo, n = re.subn(r"  /\* ITM-INICIO \*/.*?/\* ITM-FIM \*/", lambda _m: bloco, js, flags=re.S)
    if n != 1:
        sys.exit("ERRO: marcadores ITM-INICIO/ITM-FIM não encontrados em app/itm.js")
    DESTINO.write_text(novo, encoding="utf-8")
    print(f"app/itm.js atualizado a partir de {arq} ({', '.join(tabelas)})")
    print("Lembre de subir a versão do cache em app/sw.js (VERSAO) para os aparelhos baixarem.")


if __name__ == "__main__":
    main()
