#!/usr/bin/env python3
"""Acrescenta as intervenções (aba `eventos` da planilha do app) à leitura gerada pelo importar_planilha.py.

Não precisa mexer no importar_planilha.py do Projeto: ele continua lendo inspecoes, cancelamentos e
inspetores; este script só junta a lista `eventos` no mesmo JSON, no formato que o agente espera:

    "eventos": [{"id": "...", "autor": "<matricula>", "data": {...coluna json..., "status": "..."}}]

Uso:
    python3 importar_eventos.py <eventos_aba.json> <leitura.json> [--saida leitura.json]

<eventos_aba.json> é o que o conector Google Sheets devolve para a faixa eventos!A1:L
(lista de linhas, a primeira é o cabeçalho; também aceita {"values": [...]}).
Se a aba não existir ou estiver vazia, grava "eventos": [] e não falha.
"""
import argparse
import json
import sys


def texto(v):
    return "" if v is None else str(v).strip()


def linhas_para_eventos(linhas):
    if isinstance(linhas, dict):
        linhas = linhas.get("values") or []
    if not linhas:
        return [], []
    cab = [texto(c).lower() for c in linhas[0]]
    eventos, erros = [], []
    for n, linha in enumerate(linhas[1:], start=2):
        r = {c: (linha[i] if i < len(linha) else "") for i, c in enumerate(cab)}
        eid, autor = texto(r.get("id")), texto(r.get("autor"))
        if not eid:
            continue
        try:
            d = json.loads(texto(r.get("json")) or "{}")
        except ValueError:
            # sem o json completo, usa as colunas soltas
            d = {k: r.get(k) for k in ("frota", "tipo", "data", "horimetro", "obs")}
            erros.append(f"linha {n} ({eid}): coluna json ilegível – usadas as colunas da aba")
        if autor.endswith(".0"):
            autor = autor[:-2]
        d["status"] = texto(r.get("status"))
        if texto(r.get("processado_em")):
            d["processado_em"] = texto(r.get("processado_em"))
        eventos.append({"id": eid, "autor": autor, "data": d})
    return eventos, erros


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("eventos_aba")
    ap.add_argument("leitura")
    ap.add_argument("--saida")
    a = ap.parse_args(argv)
    try:
        bruto = json.load(open(a.eventos_aba, encoding="utf-8"))
    except FileNotFoundError:
        bruto = []
    leitura = json.load(open(a.leitura, encoding="utf-8"))
    eventos, erros = linhas_para_eventos(bruto)
    leitura["eventos"] = eventos
    with open(a.saida or a.leitura, "w", encoding="utf-8") as f:
        json.dump(leitura, f, ensure_ascii=False, indent=1)
    for e in erros:
        print("AVISO:", e, file=sys.stderr)
    print(f"{len(eventos)} intervenção(ões) da aba eventos acrescentadas")


if __name__ == "__main__":
    main()
