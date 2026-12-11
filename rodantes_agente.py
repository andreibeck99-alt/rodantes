#!/usr/bin/env python3
"""AGENTE RODANTES - Clealco (CH570 / CH950, material rodante ITM)

Fluxo (comando `atualizar`):
  1. Le o laudo de medicoes (aba "Alimentacao de Info. mediçõ (2)") e as entradas opcionais:
     cadastro de materiais, ordens de servico (consumo) e solicitados x atendidos.
  2. Normaliza as inspecoes e calcula o % de desgaste de cada componente (tabelas ITM).
  3. Detecta eventos de GIRO e DESTRUICAO pelas inspecoes e aplica a regra de ZERAR pelas OS
     (material cadastrado com REGRA_ZERAR = DESTRUICAO/GIRO e consumido -> evento).
  4. Monta os ciclos de vida por frota (inicio -> giro -> destruicao) e calcula os padroes
     de horas (media) por modelo, unidade, frente e frota.
  5. Monta o cenario atual (ultima inspecao por frota), a visao do ultimo rodante trocado
     com comparativos e o planejamento por tendencia de desgaste + horimetro.
  6. Roda o AGENTE AUDITOR em cada processo e grava tudo em Base_Rodantes.xlsx + JSON.

Uso:
  python rodantes_agente.py atualizar --laudo LAUDO.xlsm [--entradas PASTA] [--saida PASTA]
  python rodantes_agente.py auditar   --laudo LAUDO.xlsm [--entradas PASTA]
"""
import argparse, json, math, os, sys, datetime as dt
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tabelas_itm import (TABELAS, MODELO_MAP, LIMITE_GIRO, LIMITE_DESTRUICAO, pct_desgaste)

# ---------------------------------------------------------------- parametros
PARAM = {
    "aba_laudo": "Alimentação de Info. mediçõ (2)",
    "salto_elo_troca_mm": 2.5,        # aumento de altura de elo que caracteriza corrente nova
    "elo_novo_min_frac": 0.975,       # elo >= 97,5% da medida nova -> corrente nova
    "max_horas_dia": 24.0,            # acima disso o horimetro e suspeito
    "janela_precisao_h": 600.0,       # janela entre inspecoes acima disso -> evento com baixa precisao
    "dias_sem_inspecao": 45,          # frota sem inspecao ha mais que isso -> alerta
    "horas_dia_fallback": 16.0,
    "dias_taxa_recente": 90,
    "faixa_prioridade_h": [(0, "VENCIDO"), (150, "CRÍTICO"), (400, "ALTO"), (800, "MÉDIO")],
    "vida_min_h": 300, "vida_max_h": 9000,  # filtros de sanidade para medias
    # SAFRA ATUAL: None = 01/01 a 31/12 do ano da ultima inspecao (ano atual). Ex.: "2026-04-01"
    "inicio_safra": None, "fim_safra": None,
    "min_ciclos_padrao_safra": 5,     # abaixo disso o modelo usa o padrao historico na safra
    # METAS (padrao de planejamento): horas do inicio ao giro e do giro a destruicao (2a vida)
    "meta_h_giro": 1500.0, "meta_h_2a_vida": 1000.0, "planejar_pela_meta": False,
    # o planejamento NAO usa horas de vida (padrao/meta): so a tendencia de desgaste + horimetro.
    # a meta e apenas referencia (horimetro da meta e desvio da previsao em relacao a ela).
    "usar_padrao_horas_no_planejamento": False,
    # bucha danificada em corrente nova (1a vida): pior lado >= este % antes da meta de giro, com elo < 50%
    "bucha_dano_pct": 70.0,
    # roda motriz: queda do % de desgaste entre inspecoes que indica roda nova (inicio da fase de tendencia)
    "motriz_queda_troca_pct": 25.0,
}

COLS = {  # coluna do laudo -> nome padronizado
    "FROTA": "frota", "MODELO": "modelo_raw", "FRENTE": "frente", "UNIDADE": "unidade",
    "STATUS VISTORIA": "status_vistoria", "DATA INSPEÇÃO": "data", "HORIMETRO": "horimetro",
    "ROLETE \nSUPERIOR \nL/E": "rol_sup_le", "ROLETE \nSUPERIOR \nL/D": "rol_sup_ld",
    "RODA GUIA L/E": "guia_le", "RODA GUIA L/D": "guia_ld", "GIRADA S/N": "girada",
    "CORRENTE L/E BUCHA  =  mede ultrassom": "bucha_le",
    "CORRENTE L/D BUCHA       =  mede ultrassom": "bucha_ld",
    "CORRENTE L/E (LINK)   =  mede ultrassom": "elo_le",
    "CORRENTE L/D (LINK)   =  mede ultrassom": "elo_ld",
    "Observação corrente esteira": "obs_corrente",
    "PASSO L/E = trena": "passo_le", "PASSO L/D =   =  mede trena": "passo_ld",
    "RODA MOTRIZ L/E": "motriz_le", "RODA MOTRIZ L/D": "motriz_ld",
    "INSPETORES": "inspetor",
    # elevador (colunas AR/AS/AT do laudo; mesmos nomes do app). Só registro: não entra no cálculo.
    "CORRENTE L/E": "elevador_le", "CORRENTE L/D": "elevador_ld", "Observação elevador": "obs_elevador",
}
for i in range(1, 9):
    COLS[f"{i}º L/E"] = f"rol_inf_le{i}"
    COLS[f"{i}º L/D"] = f"rol_inf_ld{i}"


def num(x):
    try:
        if x is None or (isinstance(x, str) and not x.strip()):
            return np.nan
        return float(str(x).replace(",", "."))
    except ValueError:
        return np.nan


def media_lados(r, a, b):
    vals = [v for v in (r[a], r[b]) if not pd.isna(v)]
    return float(np.mean(vals)) if vals else np.nan


# ---------------------------------------------------------------- 1. leitura
def ler_laudo(caminho):
    if str(caminho).lower().endswith(".csv"):
        # copia do laudo guardada no Projeto (rodantes/laudo_inspecoes.csv), colunas ja padronizadas
        df = pd.read_csv(caminho, dtype=str, encoding="utf-8-sig", keep_default_na=False).replace({"": None})
        df["linha_laudo"] = pd.to_numeric(df["linha_laudo"], errors="coerce")
        return df
    import openpyxl, warnings
    warnings.filterwarnings("ignore")
    wb = openpyxl.load_workbook(caminho, data_only=True, read_only=True)
    ws = wb[PARAM["aba_laudo"]]
    rows = list(ws.iter_rows(values_only=True))
    hi = next(i for i, r in enumerate(rows) if r and str(r[0]).strip() == "FROTA")
    hdr = [str(h).strip() if h is not None else f"c{i}" for i, h in enumerate(rows[hi])]
    hdr_norm = {h: COLS.get(h) or COLS.get(h.strip()) for h in hdr}
    # casamento tolerante a espacos
    keymap = {}
    for h in hdr:
        for k, v in COLS.items():
            if " ".join(h.split()) == " ".join(k.split()):
                keymap[h] = v
    df = pd.DataFrame([r for r in rows[hi + 1:] if r and r[0] not in (None, "")], columns=hdr)
    df = df[[h for h in hdr if h in keymap]].rename(columns=keymap)
    df["linha_laudo"] = df.index + hi + 2
    return df


def ler_tabela_opcional(pasta, nome):
    if not pasta:
        return None
    for ext in (".xlsx", ".csv"):
        p = os.path.join(pasta, nome + ext)
        if os.path.exists(p):
            d = pd.read_excel(p, dtype=str) if ext == ".xlsx" else pd.read_csv(p, dtype=str, sep=None, engine="python", encoding="utf-8-sig")
            d.columns = [c.strip().upper() for c in d.columns]
            return d
    return None


# ---------------------------------------------------------------- 2. normalizacao + % desgaste
def normalizar(df):
    d = df.copy()
    d["frota"] = d["frota"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    d["modelo"] = d["modelo_raw"].map(lambda m: MODELO_MAP.get(str(m).strip(), None))
    # modelo inferido pelas medidas (elo CH950 ~132 mm x CH570 ~98 mm; passo ~812 x ~684)
    elo_ref = pd.concat([d["elo_le"].map(num), d["elo_ld"].map(num)], axis=1).max(axis=1)
    passo_ref = pd.concat([d["passo_le"].map(num), d["passo_ld"].map(num)], axis=1).max(axis=1)
    inf = np.where((elo_ref > 112) | (passo_ref > 760), "CH950", np.where((elo_ref.notna() & (elo_ref < 105)) | (passo_ref.notna() & (passo_ref < 730)), "CH570", None))
    d["modelo_inferido"] = inf
    fm = pd.DataFrame({"frota": d["frota"].astype(str).str.replace(r"\.0$", "", regex=True), "m": inf}).dropna()
    moda = fm.groupby("frota")["m"].agg(lambda x: x.value_counts().index[0])
    d["modelo_cadastro"] = d["modelo"]
    d["modelo"] = d["frota"].astype(str).str.replace(r"\.0$", "", regex=True).map(moda).fillna(d["modelo"])
    d["data"] = pd.to_datetime(d["data"], errors="coerce")
    # laudo novo: frente numérica por inspeção (21) e unidade abreviada (QUEI/CLEM/CORP) -> mesmo padrão do app
    d["frente"] = d["frente"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    d["frente"] = d["frente"].where(~d["frente"].str.fullmatch(r"\d+"), "FRENTE " + d["frente"].str.zfill(2))
    d["frente_curta"] = d["frente"].str.extract(r"(FRENTE\s*\d+)", expand=False).fillna(d["frente"])
    d["unidade"] = d["unidade"].astype(str).str.strip().str.upper().replace({"QUEI": "QUEIROZ", "CLEM": "CLEMENTINA"})
    # CORP (frente MUDA): mantém a frente MUDA e usa a unidade de origem da frota (a mais frequente fora do CORP)
    _fr = d["frota"].astype(str).str.replace(r"\.0$", "", regex=True)
    _casa = d[~d["unidade"].isin(["CORP", "NAN", ""])].assign(_f=_fr).groupby("_f")["unidade"].agg(lambda x: x.value_counts().index[0])
    _corp = d["unidade"].eq("CORP")
    d.loc[_corp, "unidade"] = _fr[_corp].map(_casa).fillna("CORPORATIVO")
    d["girada"] = d["girada"].astype(str).str.strip().str.upper().map({"SIM": "SIM", "NÃO": "NÃO", "NAO": "NÃO"})
    numcols = [c for c in d.columns if c.startswith(("rol_", "guia_", "bucha_", "elo_", "passo_", "motriz_", "elevador_"))] + ["horimetro"]
    for c in numcols:
        d[c] = d[c].map(num)
    d["elo"] = d.apply(lambda r: media_lados(r, "elo_le", "elo_ld"), axis=1)
    d["bucha"] = d.apply(lambda r: media_lados(r, "bucha_le", "bucha_ld"), axis=1)
    d["passo"] = d.apply(lambda r: media_lados(r, "passo_le", "passo_ld"), axis=1)
    inf = [c for c in d.columns if c.startswith("rol_inf_")]
    d["rol_inf_min"] = d[inf].min(axis=1)
    d["rol_sup_min"] = d[["rol_sup_le", "rol_sup_ld"]].min(axis=1)
    d["motriz_min"] = d[["motriz_le", "motriz_ld"]].min(axis=1)

    def pcts(r):
        m = r["modelo"]
        return pd.Series({
            "pct_elo": pct_desgaste(m, "ELO", r["elo"]),
            "pct_bucha": pct_desgaste(m, "BUCHA", r["bucha"]),
            "pct_passo": pct_desgaste(m, "PASSO", r["passo"]),
            "pct_rol_inf": pct_desgaste(m, "ROLETE_INF", r["rol_inf_min"]),
            "pct_rol_sup": pct_desgaste(m, "ROLETE_SUP", r["rol_sup_min"]),
            "pct_motriz": pct_desgaste(m, "MOTRIZ", r["motriz_min"]),
        })
    d = pd.concat([d, d.apply(pcts, axis=1).astype(float)], axis=1)
    d = d.sort_values(["frota", "data", "horimetro"]).reset_index(drop=True)
    d["id_insp"] = d["frota"] + "_" + d["data"].dt.strftime("%Y%m%d") + "_" + d.groupby(["frota", "data"]).cumcount().astype(str)
    return d


def validar_horimetro(d, achados):
    """Horimetro: (A) detecta zeramento do horimetro (troca de painel/motor) e cria horimetro
    acumulado corrigido; (B) descarta pontos isolados fora da sequencia; (C) descarta pontos com
    taxa impossivel (> max_horas_dia). 'horimetro' passa a ser o acumulado corrigido e
    'horimetro_painel' guarda o valor lido no equipamento."""
    d["horimetro_painel"] = d["horimetro"]
    d["offset_h"] = 0.0
    d["h_valido"] = d["horimetro"].notna() & d["data"].notna()
    for i, r in d[~d["h_valido"]].iterrows():
        achados.append(("1-Inspeções", "ERRO", r["frota"], r["id_insp"], f"Horímetro ou data em branco (linha {r['linha_laudo']} do laudo)"))
    maxhd = PARAM["max_horas_dia"]
    for frota, g in d[d["h_valido"]].groupby("frota"):
        idx = list(g.sort_values(["data", "horimetro"]).index)
        # taxa tipica da frota (pares plausiveis)
        hs, ds = d.loc[idx, "horimetro"].values, d.loc[idx, "data"].values
        tx = [(hs[k] - hs[k - 1]) / max((ds[k] - ds[k - 1]) / np.timedelta64(1, "D"), 1) for k in range(1, len(idx))]
        tx = [t for t in tx if 0 < t <= maxhd]
        taxa = float(np.median(tx)) if tx else PARAM["horas_dia_fallback"]
        # (A0) digitacao alta isolada (ate 3 pontos seguidos acima da sequencia)
        prev = None
        for k, i in enumerate(idx):
            h = d.at[i, "horimetro"]
            if prev is not None and h > d.at[prev, "horimetro"]:
                for j in idx[k + 1:k + 4]:
                    hj = d.at[j, "horimetro"]
                    dias = max((d.at[j, "data"] - d.at[prev, "data"]).days, 1)
                    if d.at[prev, "horimetro"] <= hj < h and (hj - d.at[prev, "horimetro"]) / dias <= maxhd:
                        d.at[i, "h_valido"] = False
                        achados.append(("1-Inspeções", "ERRO", frota, d.at[i, "id_insp"],
                                        f"Horímetro digitado acima da sequência: {h:.0f} h em {d.at[i, 'data']:%d/%m/%Y} "
                                        f"(linha {d.at[i, 'linha_laudo']} do laudo) – ponto descartado"))
                        break
            if d.at[i, "h_valido"]:
                prev = i
        idx = [i for i in idx if d.at[i, "h_valido"]]
        # (A) zeramento
        offset, prev_corr, prev_data = 0.0, None, None
        for k, i in enumerate(idx):
            h = d.at[i, "horimetro"] + offset
            if prev_corr is not None and h < 0.2 * prev_corr and prev_corr > 2000:
                nxt = d.at[idx[k + 1], "horimetro"] + offset if k + 1 < len(idx) else None
                if nxt is None or (nxt >= h and nxt < prev_corr):
                    dias = max((d.at[i, "data"] - prev_data).days, 1)
                    novo = prev_corr + max(dias * taxa, d.at[i, "horimetro"])
                    offset = novo - d.at[i, "horimetro"]
                    achados.append(("1-Inspeções", "ALERTA", frota, d.at[i, "id_insp"],
                                    f"Horímetro zerado em {d.at[i, 'data']:%d/%m/%Y} (painel {d.at[idx[k - 1], 'horimetro_painel']:.0f} → "
                                    f"{d.at[i, 'horimetro']:.0f} h): aplicado horímetro acumulado (+{offset:,.0f} h). Confirmar troca de painel/motor".replace(",", ".")))
                    h = d.at[i, "horimetro"] + offset
            d.at[i, "offset_h"] = offset
            d.at[i, "horimetro"] = h
            prev_corr, prev_data = h, d.at[i, "data"]
        # (B) pontos isolados fora da sequencia
        hs = d.loc[idx, "horimetro"].values
        for k in range(len(idx)):
            i = idx[k]
            ant = hs[k - 1] if k > 0 else None
            prox = hs[k + 1] if k + 1 < len(idx) else None
            ruim = False
            if ant is not None and prox is not None:
                ruim = (hs[k] < ant and prox >= ant) or (hs[k] > prox and prox >= ant)
            elif ant is not None and prox is None:
                ruim = hs[k] < ant
            if ruim:
                d.at[i, "h_valido"] = False
                achados.append(("1-Inspeções", "ERRO", frota, d.at[i, "id_insp"],
                                f"Horímetro fora da sequência: {d.at[i, 'horimetro_painel']:.0f} h em {d.at[i, 'data']:%d/%m/%Y} "
                                f"(linha {d.at[i, 'linha_laudo']} do laudo) – ponto descartado"))
        # (C) taxa impossivel entre pontos validos consecutivos
        mudou = True
        while mudou:
            mudou = False
            v = [i for i in idx if d.at[i, "h_valido"]]
            for k in range(1, len(v)):
                a, b = v[k - 1], v[k]
                dias = max((d.at[b, "data"] - d.at[a, "data"]).days, 1)
                if (d.at[b, "horimetro"] - d.at[a, "horimetro"]) / dias > maxhd or d.at[b, "horimetro"] < d.at[a, "horimetro"]:
                    alvo = a
                    if k >= 2:
                        z = v[k - 2]
                        dz = max((d.at[b, "data"] - d.at[z, "data"]).days, 1)
                        if not (0 <= (d.at[b, "horimetro"] - d.at[z, "horimetro"]) / dz <= maxhd):
                            alvo = b
                    d.at[alvo, "h_valido"] = False
                    achados.append(("1-Inspeções", "ERRO", frota, d.at[alvo, "id_insp"],
                                    f"Horímetro incompatível ({d.at[b, 'horimetro'] - d.at[a, 'horimetro']:.0f} h em {dias} dia(s)): "
                                    f"descartado {d.at[alvo, 'horimetro_painel']:.0f} h de {d.at[alvo, 'data']:%d/%m/%Y} (linha {d.at[alvo, 'linha_laudo']})"))
                    mudou = True
                    break
    return d


def auditar_inspecoes(d, achados):
    hoje = pd.Timestamp(dt.date.today())
    for frota, g in d.groupby("frota"):
        m = g["modelo_raw"].iloc[-1]
        if str(m).strip() not in ("JD CH570", "CH 950", "CH950", "CH570"):
            achados.append(("1-Inspeções", "ALERTA", frota, "", f"Modelo '{m}' fora do escopo CH570/CH950 – usando tabela CH570"))
        mc, mi = g["modelo_cadastro"].iloc[-1], g["modelo"].iloc[-1]
        if mc and mi and mc != mi:
            achados.append(("1-Inspeções", "ALERTA", frota, "", f"Cadastrada como {m} mas as medidas (elo/passo) são de {mi} – % calculado com a tabela {mi}. Corrigir o modelo no laudo"))
        ult = g["data"].max()
        if pd.notna(ult) and (hoje - ult).days > PARAM["dias_sem_inspecao"]:
            achados.append(("1-Inspeções", "ALERTA", frota, "", f"Sem inspeção há {(hoje - ult).days} dias (última {ult:%d/%m/%Y})"))
        dup = g[g.duplicated(["data"], keep=False)]
        if len(dup):
            achados.append(("1-Inspeções", "ALERTA", frota, "", f"{len(dup)} inspeções na mesma data ({', '.join(sorted(set(dup['data'].dt.strftime('%d/%m/%Y'))))})"))
        sig = g[["elo_le", "elo_ld", "bucha_le", "bucha_ld", "passo_le", "passo_ld", "motriz_le"]].round(2).apply(lambda row: "|".join(map(str, row)), axis=1)
        rep = g[sig.duplicated(keep=False) & g["data"].notna() & ~g.duplicated(["data"], keep=False)]
        if len(rep) >= 2 and not rep[["elo_le", "bucha_le"]].isna().all().all():
            achados.append(("1-Inspeções", "ALERTA", frota, "", "Medidas idênticas em datas diferentes (possível cópia de linha): "
                            + ", ".join(rep["data"].dt.strftime("%d/%m/%Y"))))
        for i, r in g.iterrows():
            falt = [n for n, c in (("elo", "elo"), ("bucha", "bucha"), ("passo", "passo")) if pd.isna(r[c])]
            if r["modelo"] == "CH950" and "passo" in falt:
                falt.remove("passo")
            if falt:
                achados.append(("1-Inspeções", "INFO", frota, r["id_insp"], "Sem medida de " + ", ".join(falt) + f" ({r['data']:%d/%m/%Y})" if pd.notna(r["data"]) else ""))
            if pd.notna(r["pct_rol_inf"]) and pd.notna(r["rol_inf_min"]) and r["rol_inf_min"] < 100:
                achados.append(("1-Inspeções", "ERRO", frota, r["id_insp"], f"Rolete inferior {r['rol_inf_min']} mm – valor fora de escala"))
    gmax = pd.concat([d["guia_le"], d["guia_ld"]]).max()
    if pd.notna(gmax) and gmax < 5:
        achados.append(("1-Inspeções", "ALERTA", "TODAS", "", f"Roda guia registrada entre 0 e {gmax:g} – escala incompatível com a tabela ITM "
                        "(22–32 mm, medidor de profundidade). Componente fora do % de desgaste até padronizar a medição."))
    if (d["modelo"] == "CH950").any():
        achados.append(("1-Inspeções", "INFO", "CH950", "", "Tabela ITM CH950 não tem alongamento de passo – giro/destruição do CH950 usa elo e bucha"))
    return achados


# ---------------------------------------------------------------- 3. eventos (inspecao + OS)
def detectar_eventos_inspecao(d, achados):
    """Maquina de estados por frota: 1a VIDA -> (GIRO) -> 2a VIDA -> (DESTRUICAO) -> 1a VIDA.
    GIRO: campo GIRADA passa a SIM estando na 1a vida.
    DESTRUICAO: corrente nova (salto de altura de elo >= limite e elo ~ novo), com GIRADA != SIM;
                ou GIRADA volta a NAO na 2a vida sem medida de elo para confirmar (sinalizado).
    GIRADA SIM->NAO sem corrente nova e ignorado e sinalizado ao auditor."""
    ev = []
    for frota, g in d[d["h_valido"]].groupby("frota"):
        g = g.sort_values(["data", "horimetro"])
        prev, estado = None, None
        for _, r in g.iterrows():
            if prev is None:
                estado = "2a" if r["girada"] == "SIM" else "1a"
                prev = r
                continue
            novo_ref = TABELAS[r["modelo"]]["ELO"][2][0] if r["modelo"] else 98
            tem_elo = pd.notna(r["elo"]) and pd.notna(prev["elo"])
            salto = (r["elo"] - prev["elo"]) if tem_elo else np.nan
            # altura de elo so aumenta com corrente nova: salto >= limite caracteriza troca
            corrente_nova = tem_elo and salto >= PARAM["salto_elo_troca_mm"]
            tipo = None
            if corrente_nova and r["girada"] != "SIM":
                tipo = "DESTRUICAO"
            elif estado == "1a" and r["girada"] == "SIM":
                tipo = "GIRO"
            elif estado == "2a" and corrente_nova and r["girada"] == "SIM":
                tipo = "DESTRUICAO"
                achados.append(("2-Zerar/OS", "ALERTA", frota, r["id_insp"], f"Corrente nova em {r['data']:%d/%m/%Y} com GIRADA = SIM – revisar apontamento"))
            elif estado == "2a" and r["girada"] == "NÃO":
                if pd.isna(r["elo"]):
                    tipo = "DESTRUICAO"
                    achados.append(("2-Zerar/OS", "ALERTA", frota, r["id_insp"], f"GIRADA voltou a NÃO em {r['data']:%d/%m/%Y} sem medida de elo – destruição assumida, confirmar por OS"))
                else:
                    achados.append(("2-Zerar/OS", "ALERTA", frota, r["id_insp"],
                                    f"GIRADA = NÃO em {r['data']:%d/%m/%Y} mas o elo não indica corrente nova ({prev['elo']:.1f} → {r['elo']:.1f} mm) – ignorado, revisar apontamento"))
            if tipo:
                ev.append(dict(frota=frota, tipo=tipo, fonte="INSPECAO",
                               data_ant=prev["data"], h_ant=prev["horimetro"],
                               data_det=r["data"], h_det=r["horimetro"],
                               data=prev["data"] + (r["data"] - prev["data"]) / 2,
                               horimetro=(prev["horimetro"] + r["horimetro"]) / 2,
                               janela_h=r["horimetro"] - prev["horimetro"], os="",
                               salto_elo=round(salto, 2) if pd.notna(salto) else np.nan,
                               estado_ant=estado, girada_ant=prev["girada"], girada_atual=r["girada"],
                               frente=r["frente_curta"], unidade=r["unidade"], modelo=r["modelo"]))
                estado = "2a" if tipo == "GIRO" else "1a"
            prev = r
    return pd.DataFrame(ev)


def interpolar_horimetro(d, frota, data):
    g = d[(d["frota"] == frota) & d["h_valido"]].sort_values("data")
    if g.empty:
        return np.nan
    x = g["data"].map(pd.Timestamp.toordinal).values
    y = g["horimetro"].values
    return float(np.interp(pd.Timestamp(data).toordinal(), x, y))


def eventos_os(d, materiais, os_df, sol, achados):
    """Regra de ZERAR: material cadastrado com REGRA_ZERAR DESTRUICAO/GIRO consumido em OS."""
    if os_df is None or os_df.empty:
        achados.append(("2-Zerar/OS", "INFO", "TODAS", "", "Nenhuma OS carregada – eventos vindos só das inspeções"))
        return pd.DataFrame()
    if materiais is None or materiais.empty:
        achados.append(("2-Zerar/OS", "ERRO", "TODAS", "", "OS carregadas sem cadastro de materiais – regra de zerar não aplicada"))
        return pd.DataFrame()
    mat = materiais.copy()
    mat["REGRA_ZERAR"] = mat["REGRA_ZERAR"].fillna("NAO").str.upper().str.strip()
    regra = dict(zip(mat["CODIGO_MATERIAL"].str.strip(), mat["REGRA_ZERAR"]))
    o = os_df.copy()
    o["CODIGO_MATERIAL"] = o["CODIGO_MATERIAL"].str.strip()
    o["FROTA"] = o["FROTA"].str.strip().str.replace(r"\.0$", "", regex=True)
    o["DATA"] = pd.to_datetime(o["DATA"], dayfirst=True, errors="coerce")
    o["QTD"] = o.get("QTD", pd.Series(["1"] * len(o))).map(num).fillna(1)
    nao_cad = sorted(set(o["CODIGO_MATERIAL"]) - set(regra))
    if nao_cad:
        achados.append(("2-Zerar/OS", "ALERTA", "TODAS", "", f"{len(nao_cad)} material(is) consumido(s) sem cadastro: {', '.join(nao_cad[:15])}"))
    o["REGRA"] = o["CODIGO_MATERIAL"].map(regra).fillna("NAO")
    o = o[o["REGRA"].isin(["DESTRUICAO", "GIRO"])]
    if sol is not None and not sol.empty:
        s = sol.copy()
        s["QA"] = s["QTD_ATENDIDA"].map(num).fillna(0)
        atend = s.groupby([s["OS"].str.strip(), s["CODIGO_MATERIAL"].str.strip()])["QA"].sum()
        o["ATENDIDO"] = [atend.get((a.strip(), b), np.nan) for a, b in zip(o["OS"], o["CODIGO_MATERIAL"])]
        sem = o[o["ATENDIDO"].fillna(0) <= 0]
        for _, r in sem.iterrows():
            achados.append(("2-Zerar/OS", "ALERTA", r["FROTA"], r["OS"], f"Material {r['CODIGO_MATERIAL']} (zera {r['REGRA']}) na OS sem atendimento – evento NÃO aplicado"))
        o = o[o["ATENDIDO"].fillna(0) > 0]
    ev = []
    for (frota, os_n, tipo), g in o.groupby(["FROTA", "OS", "REGRA"]):
        data = g["DATA"].min()
        h = num(g["HORIMETRO"].dropna().iloc[0]) if "HORIMETRO" in g and g["HORIMETRO"].notna().any() else np.nan
        fonte_h = "OS"
        if pd.isna(h):
            h, fonte_h = interpolar_horimetro(d, frota, data), "INTERPOLADO"
        ult = d[d["frota"] == frota].tail(1)
        ev.append(dict(frota=frota, tipo=tipo, fonte="OS", data=data, horimetro=h, h_fonte=fonte_h, os=os_n,
                       materiais=", ".join(sorted(set(g["CODIGO_MATERIAL"]))),
                       frente=ult["frente_curta"].iloc[0] if len(ult) else "", unidade=ult["unidade"].iloc[0] if len(ult) else "",
                       modelo=ult["modelo"].iloc[0] if len(ult) else None))
    return pd.DataFrame(ev)


def consolidar_eventos(ev_i, ev_o, achados, tem_os, inicio_os=None):
    ev_i = ev_i.copy() if ev_i is not None and len(ev_i) else pd.DataFrame(columns=["frota", "tipo", "data", "horimetro"])
    ev_i["os"] = ""
    usados = set()
    if ev_o is not None and len(ev_o):
        for j, o in ev_o.iterrows():
            fonte_o = o.get("fonte") or "OS"
            if "data_ant" in ev_i.columns and len(ev_i):
                cand = ev_i[(ev_i["frota"] == o["frota"]) & (ev_i["tipo"] == o["tipo"]) &
                            (ev_i["data_ant"] - pd.Timedelta(days=7) <= o["data"]) & (o["data"] <= ev_i["data_det"] + pd.Timedelta(days=7))]
            else:
                cand = ev_i.iloc[0:0]
            if len(cand):
                k = cand.index[0]
                ev_i.at[k, "fonte"] = f"{fonte_o}+INSPECAO"
                ev_i.at[k, "os"] = o["os"]
                ev_i.at[k, "data"] = o["data"]
                ev_i.at[k, "horimetro"] = o["horimetro"]
                ev_i.at[k, "janela_h"] = 0
                usados.add(j)
            else:
                origem = "Lançamento no app" if fonte_o == "APP" else "OS"
                achados.append(("2-Zerar/OS", "ALERTA", o["frota"], o["os"],
                                f"{origem} zera {o['tipo']} em {o['data']:%d/%m/%Y} sem confirmação nas inspeções (aguardar próxima inspeção ou revisar)"))
        novos = ev_o.drop(index=list(usados))
        if len(novos):
            ev_i = pd.concat([ev_i, novos], ignore_index=True)
    for _, e in ev_i.iterrows():
        if e["fonte"] == "INSPECAO":
            if tem_os and (inicio_os is None or e["data_det"] >= inicio_os):
                achados.append(("2-Zerar/OS", "ALERTA", e["frota"], "", f"{e['tipo']} detectado na inspeção de {e['data_det']:%d/%m/%Y} sem OS de consumo correspondente"))
            if e.get("janela_h", 0) and e["janela_h"] > PARAM["janela_precisao_h"]:
                achados.append(("2-Zerar/OS", "INFO", e["frota"], "", f"{e['tipo']} com janela de {e['janela_h']:.0f} h entre inspeções – horímetro estimado com baixa precisão"))
            if e["tipo"] == "DESTRUICAO" and e.get("estado_ant") == "1a":
                achados.append(("2-Zerar/OS", "ALERTA", e["frota"], "", f"Corrente nova em {e['data_det']:%d/%m/%Y} sem giro registrado antes (destruída na 1ª vida ou campo GIRADA mal apontado)"))
    return ev_i.sort_values(["frota", "horimetro"]).reset_index(drop=True)


# ---------------------------------------------------------------- 4. ciclos e padroes
def montar_ciclos(d, ev):
    ciclos = []
    for frota, g in d[d["h_valido"]].groupby("frota"):
        g = g.sort_values("data")
        e = ev[ev["frota"] == frota].sort_values("horimetro") if len(ev) else pd.DataFrame()
        cur = dict(frota=frota, n=1, inicio_h=np.nan, inicio_data=pd.NaT, inicio_obs=False,
                   giro_h=np.nan, giro_data=pd.NaT, destr_h=np.nan, destr_data=pd.NaT, fonte_destr="", fonte_giro="",
                   os_destr="")
        primeira = g.iloc[0]
        cur["inicio_h_min"] = primeira["horimetro"]
        for _, x in e.iterrows():
            if x["tipo"] == "GIRO":
                if pd.isna(cur["giro_h"]):
                    cur["giro_h"], cur["giro_data"], cur["fonte_giro"] = x["horimetro"], x["data"], x["fonte"]
            else:
                cur["destr_h"], cur["destr_data"], cur["fonte_destr"], cur["os_destr"] = x["horimetro"], x["data"], x["fonte"], x.get("os", "")
                ciclos.append(cur)
                cur = dict(frota=frota, n=cur["n"] + 1, inicio_h=x["horimetro"], inicio_data=x["data"], inicio_obs=True,
                           giro_h=np.nan, giro_data=pd.NaT, destr_h=np.nan, destr_data=pd.NaT, fonte_destr="", fonte_giro="",
                           os_destr="", inicio_h_min=x["horimetro"])
        ciclos.append(cur)
    c = pd.DataFrame(ciclos)
    last = d.sort_values("data").groupby("frota").tail(1).set_index("frota")
    # frente/unidade/modelo do ciclo = da ultima inspecao antes do fim do ciclo
    def ctx(r):
        g = d[(d["frota"] == r["frota"])]
        if pd.notna(r["destr_data"]):
            g = g[g["data"] <= r["destr_data"] + pd.Timedelta(days=10)]
        g = g.sort_values("data")
        x = g.iloc[-1] if len(g) else last.loc[r["frota"]]
        return pd.Series({"modelo": x["modelo"], "unidade": x["unidade"], "frente": x["frente_curta"]})
    c = pd.concat([c, c.apply(ctx, axis=1)], axis=1)
    c["status"] = np.where(c["destr_h"].notna(), "ENCERRADO", "ATIVO")
    c["horas_1a_vida"] = c["giro_h"] - c["inicio_h"]
    c["horas_2a_vida"] = c["destr_h"] - c["giro_h"]
    c["vida_total"] = c["destr_h"] - c["inicio_h"]
    c["completo"] = c["inicio_obs"] & (c["status"] == "ENCERRADO")
    # ciclo que atravessa zeramento de horimetro nao entra na media (horas do intervalo sao estimadas)
    def cruza_reset(r):
        if pd.isna(r["inicio_h"]) or pd.isna(r["destr_h"]):
            return False
        g = d[(d["frota"] == r["frota"]) & d["h_valido"] & d["horimetro"].between(r["inicio_h"] - 1, r["destr_h"] + 1)]
        return g["offset_h"].nunique() > 1
    c["cruza_reset_horimetro"] = c.apply(cruza_reset, axis=1)
    c.loc[c["cruza_reset_horimetro"], "completo"] = False
    c["ciclo_id"] = c["frota"] + "-C" + c["n"].astype(str).str.zfill(2)
    return c


def filtrar_validos(c, achados):
    """Ciclos completos entram na media, exceto vida fora da faixa de sanidade ou outlier (IQR 1,5x por modelo)."""
    c["usa_media"] = c["completo"].copy()
    lim = {}
    for m, g in c[c["completo"]].groupby("modelo"):
        q1, q3 = g["vida_total"].quantile([0.25, 0.75])
        lim[m] = (q1 - 1.5 * (q3 - q1), q3 + 1.5 * (q3 - q1)) if len(g) >= 8 else (-np.inf, np.inf)
    for i, r in c[c["completo"]].iterrows():
        vt = r["vida_total"]
        lo, hi = lim.get(r["modelo"], (-np.inf, np.inf))
        if pd.notna(vt) and PARAM["vida_min_h"] <= vt <= PARAM["vida_max_h"] and not (lo <= vt <= hi):
            c.at[i, "usa_media"] = False
            achados.append(("3-Ciclos/Padrões", "ALERTA", r["frota"], r["ciclo_id"], f"Vida total {vt:.0f} h é outlier do {r['modelo']} (faixa {max(lo,0):.0f}–{hi:.0f} h) – excluída das médias, revisar apontamentos"))
            continue
        if pd.isna(vt) or vt < PARAM["vida_min_h"] or vt > PARAM["vida_max_h"]:
            c.at[i, "usa_media"] = False
            achados.append(("3-Ciclos/Padrões", "ALERTA", r["frota"], r["ciclo_id"], f"Vida total {vt:.0f} h fora da faixa {PARAM['vida_min_h']}–{PARAM['vida_max_h']} h – excluída das médias"))
    return c


def padroes(c, achados):
    v = c[c["usa_media"]]
    linhas = []
    def add(nivel, chave, g):
        linhas.append(dict(nivel=nivel, chave=chave, modelo=g["modelo"].iloc[0] if g["modelo"].nunique() == 1 else "TODOS",
                           n_ciclos=len(g), n_com_giro=int(g["horas_1a_vida"].notna().sum()),
                           media_h_giro=g["horas_1a_vida"].mean(), media_h_2a_vida=g["horas_2a_vida"].mean(),
                           media_vida_total=g["vida_total"].mean(), min_vida=g["vida_total"].min(), max_vida=g["vida_total"].max()))
    for m, g in v.groupby("modelo"):
        add("MODELO", m, g)
    if len(v):
        add("EMPRESA", "CLEALCO", v)
    for (m, u), g in v.groupby(["modelo", "unidade"]):
        add("UNIDADE", f"{u} | {m}", g)
    for (m, f), g in v.groupby(["modelo", "frente"]):
        add("FRENTE", f"{f} | {m}", g)
    for (m, f), g in v.groupby(["modelo", "frota"]):
        add("FROTA", f"{f} | {m}", g)
    p = pd.DataFrame(linhas)
    for _, r in p[p["nivel"] == "MODELO"].iterrows():
        if r["n_ciclos"] < 5:
            achados.append(("3-Ciclos/Padrões", "ALERTA", r["chave"], "", f"Padrão do modelo com apenas {r['n_ciclos']} ciclo(s) completo(s) – média pouco confiável"))
    return p


# ---------------------------------------------------------------- 5. cenario, visao ultimo rodante, planejamento
def taxa_horas_dia(g):
    g = g[g["h_valido"]].sort_values("data")
    if len(g) < 2:
        return np.nan
    lim = g["data"].max() - pd.Timedelta(days=PARAM["dias_taxa_recente"])
    r = g[g["data"] >= lim]
    if len(r) < 2:
        r = g.tail(2)
    dias = (r["data"].iloc[-1] - r["data"].iloc[0]).days
    return (r["horimetro"].iloc[-1] - r["horimetro"].iloc[0]) / dias if dias >= 7 else np.nan


def tendencia(pts, comp, limite):
    """Regressao linear % desgaste x horimetro -> horimetro em que atinge o limite."""
    s = pts[["horimetro", comp]].dropna()
    if len(s) < 2 or s["horimetro"].nunique() < 2:
        return np.nan, np.nan, len(s)
    a, b = np.polyfit(s["horimetro"], s[comp], 1)
    if a <= 0:
        return np.nan, a, len(s)
    return (limite - b) / a, a, len(s)


def prioridade(h_rest):
    if pd.isna(h_rest):
        return "SEM PREVISÃO"
    for lim, nome in PARAM["faixa_prioridade_h"]:
        if h_rest <= lim:
            return nome
    return "BAIXO"


def cenario_e_planejamento(d, c, pad, achados, pad_fallback=None, auditar=True, modo="meta"):
    """pad = padroes usados como parametro; pad_fallback = padroes usados quando o modelo
    nao tem ciclos suficientes em `pad` (ex.: safra atual -> historico).
    modo="meta": previsao = o que vier primeiro entre tendencia e meta de horas (aba geral).
    modo="tendencia": previsao pela tendencia de desgaste; so sem tendencia valida usa o
    realizado medio (safra/historico) - a meta NAO entra (aba safra)."""
    usa_meta = PARAM["planejar_pela_meta"] and modo == "meta"
    achados = achados if auditar else []
    pm = pad[(pad["nivel"] == "MODELO") & (pad["n_ciclos"] >= (PARAM["min_ciclos_padrao_safra"] if pad_fallback is not None else 1))].set_index("chave") if len(pad) else pd.DataFrame()
    pmf = pad_fallback[pad_fallback["nivel"] == "MODELO"].set_index("chave") if pad_fallback is not None else None
    taxa_modelo = {}
    cen, plan = [], []
    for frota, g in d[d["h_valido"]].groupby("frota"):
        g = g.sort_values("data")
        u = g.iloc[-1]
        ca = c[(c["frota"] == frota) & (c["status"] == "ATIVO")].iloc[-1]
        zerado_os = pd.notna(ca["inicio_h"]) and ca["inicio_h"] > u["horimetro"]
        if zerado_os:
            fase = "1ª VIDA (ZERADO POR OS)"
        else:
            fase = "2ª VIDA (GIRADA)" if pd.notna(ca["giro_h"]) or u["girada"] == "SIM" else "1ª VIDA"
        ini_fase = ca["giro_h"] if fase.startswith("2") and pd.notna(ca["giro_h"]) else ca["inicio_h"]
        pts = g[g["horimetro"] >= ini_fase] if pd.notna(ini_fase) else g.tail(4)
        if len(pts) < 2 and pd.isna(ini_fase):
            pts = g.tail(4)
        lim = LIMITE_DESTRUICAO if fase.startswith("2") else LIMITE_GIRO
        comps = {"ELO": "pct_elo", "BUCHA": "pct_bucha", "PASSO": "pct_passo"}
        if u["modelo"] == "CH950":
            comps.pop("PASSO")
        idx = {k: (u[v] / lim[k] * 100 if pd.notna(u[v]) and not zerado_os else np.nan) for k, v in comps.items()}
        if zerado_os:
            pts = g.iloc[0:0]
        # corrente nova com 1 so inspecao: usa a origem do ciclo (0% de desgaste no horimetro da troca)
        if fase.startswith("1") and not zerado_os and pd.notna(ca["inicio_h"]) and ca.get("inicio_obs", False) and len(pts) < 2 \
                and u["horimetro"] - ca["inicio_h"] >= 50:
            origem = {c: 0.0 for c in ("pct_elo", "pct_bucha", "pct_passo")}
            origem["horimetro"] = ca["inicio_h"]
            pts = pd.concat([pd.DataFrame([origem]), pts[["horimetro", "pct_elo", "pct_bucha", "pct_passo"]]], ignore_index=True)
        idx_validos = {k: v for k, v in idx.items() if pd.notna(v)}
        comp_gov = max(idx_validos, key=idx_validos.get) if idx_validos else None
        idx_gov = idx_validos.get(comp_gov, np.nan) if comp_gov else np.nan
        # tendencia por componente
        prev_h, det = [], []
        for k, v in comps.items():
            h, a, n = tendencia(pts, v, lim[k])
            if pd.notna(h):
                # sem trava: se a tendencia cruzou o limite antes da ultima inspecao, o valor fica negativo
                prev_h.append(min(h, u["horimetro"]) if idx.get(k, 0) >= 100 else h)
                det.append(f"{k}: {a*1000:.2f}%/1000h → {h:,.0f} h".replace(",", "."))
        h_tend = min(prev_h) if prev_h else np.nan
        if idx_validos and max(idx_validos.values()) >= 100 and pd.isna(h_tend):
            h_tend = u["horimetro"]
        m = u["modelo"]
        fonte_pad = "HISTÓRICO" if pad_fallback is not None else ""
        pmx = pm
        if m in pm.index:
            fonte_pad = "SAFRA" if pad_fallback is not None else ""
        elif pmf is not None and m in pmf.index:
            pmx = pmf
        if usa_meta:
            fonte_pad = "META"
        if fase.startswith("1"):
            ref = PARAM["meta_h_giro"] if usa_meta else (pmx["media_h_giro"].get(m, np.nan) if m in pmx.index else np.nan)
            h_pad = ca["inicio_h"] + ref if pd.notna(ca["inicio_h"]) and pd.notna(ref) else np.nan
            evento = "GIRO P&B"
        else:
            ref = PARAM["meta_h_2a_vida"] if usa_meta else (pmx["media_h_2a_vida"].get(m, np.nan) if m in pmx.index else np.nan)
            h_pad = ca["giro_h"] + ref if pd.notna(ca["giro_h"]) and pd.notna(ref) else np.nan
            evento = "DESTRUIÇÃO / TROCA"
        # meta apenas como referencia
        h_meta = (ca["inicio_h"] + PARAM["meta_h_giro"]) if fase.startswith("1") else (ca["giro_h"] + PARAM["meta_h_2a_vida"] if pd.notna(ca["giro_h"]) else np.nan)
        if not PARAM["usar_padrao_horas_no_planejamento"]:
            h_pad = np.nan
            if pd.isna(h_tend):
                # sem tendencia na fase: usa a taxa de desgaste do elo no ciclo inteiro da frota
                pc = g[g["horimetro"] >= ca["inicio_h"]] if pd.notna(ca["inicio_h"]) else g.tail(6)
                hh, aa, nn = tendencia(pc, "pct_elo", lim["ELO"])
                if pd.notna(hh) and not zerado_os:
                    h_tend = min(hh, u["horimetro"]) if idx.get("ELO", 0) >= 100 else hh
                    det.append(f"ELO (ciclo): {aa*1000:.2f}%/1000h")
        if modo == "tendencia" and pd.notna(h_tend):
            h_pad_info, h_pad = h_pad, np.nan  # padrao so como referencia
        else:
            h_pad_info = h_pad
        cand = [x for x in (h_tend, h_pad) if pd.notna(x)]
        h_plan = min(cand) if cand else np.nan
        base = ("TENDÊNCIA" if pd.notna(h_tend) and (pd.isna(h_pad) or h_tend <= h_pad) else "PADRÃO HORAS") if cand else "—"
        if not PARAM["usar_padrao_horas_no_planejamento"]:
            base = "TENDÊNCIA DE DESGASTE" if cand else "SEM TENDÊNCIA"
        if base == "PADRÃO HORAS" and fonte_pad:
            base = f"PADRÃO HORAS ({fonte_pad})"
        tx = taxa_horas_dia(g)
        if pd.isna(tx):
            tx = PARAM["horas_dia_fallback"]
        h_rest = h_plan - u["horimetro"] if pd.notna(h_plan) else np.nan
        data_prev = u["data"] + pd.Timedelta(days=h_rest / tx) if pd.notna(h_rest) and tx > 0 else pd.NaT
        horas_ciclo = max(u["horimetro"] - ca["inicio_h"], 0) if pd.notna(ca["inicio_h"]) else np.nan
        if zerado_os:
            h_rest = h_plan - ca["inicio_h"] if pd.notna(h_plan) else np.nan
            data_prev = (ca["inicio_data"] + pd.Timedelta(days=h_rest / tx)) if pd.notna(h_rest) and tx > 0 else pd.NaT
        outros = []
        for nome, col in (("Rolete inferior", "pct_rol_inf"), ("Rolete superior", "pct_rol_sup"), ("Roda motriz", "pct_motriz")):
            if pd.notna(u[col]) and u[col] >= 80:
                outros.append(f"{nome} {u[col]:.0f}%")
        prio = prioridade(h_rest)
        if prio == "SEM PREVISÃO" and pd.notna(idx_gov) and idx_gov >= 100:
            prio = "VENCIDO"
        cen.append(dict(frota=frota, modelo=m, unidade=u["unidade"], frente=u["frente_curta"], data_inspecao=u["data"],
                        horimetro=u["horimetro"], inspetor=u.get("inspetor"), fase=fase, girada=u["girada"],
                        ciclo=ca["ciclo_id"], inicio_ciclo_h=ca["inicio_h"], horas_no_ciclo=horas_ciclo,
                        giro_h=ca["giro_h"], elo_mm=u["elo"], bucha_mm=u["bucha"], passo_mm=u["passo"],
                        pct_elo=u["pct_elo"], pct_bucha=u["pct_bucha"], pct_passo=u["pct_passo"],
                        pct_rol_inf=u["pct_rol_inf"], pct_rol_sup=u["pct_rol_sup"], pct_motriz=u["pct_motriz"],
                        componente_governa=comp_gov, indice_evento=idx_gov, obs=u["obs_corrente"]))
        plan.append(dict(frota=frota, modelo=m, unidade=u["unidade"], frente=u["frente_curta"], fase=fase, proximo_evento=evento,
                         horimetro_atual=u["horimetro"], horimetro_painel=u["horimetro_painel"],
                         h_planejado_painel=(h_plan - u["offset_h"]) if pd.notna(h_plan) else np.nan,
                         data_ultima_inspecao=u["data"], indice_evento=idx_gov, componente_governa=comp_gov,
                         h_prev_tendencia=h_tend, h_prev_padrao=h_pad_info, h_planejado=h_plan, base_planejamento=base,
                         horas_restantes=h_rest, horas_dia=tx, data_prevista=data_prev, prioridade=prio,
                         n_pontos_tendencia=len(pts), detalhe_tendencia="; ".join(det),
                         padrao_usado_h=ref, fonte_padrao=fonte_pad or "HISTÓRICO",
                         meta_h=PARAM["meta_h_giro"] if fase.startswith("1") else PARAM["meta_h_2a_vida"],
                         h_meta_painel=(h_meta - u["offset_h"]) if pd.notna(h_meta) else np.nan,
                         desvio_vs_meta_h=(h_plan - h_meta) if pd.notna(h_plan) and pd.notna(h_meta) else np.nan,
                         kit_sugerido=("Corrente (giro P&B) + roda motriz nova" if evento.startswith("GIRO")
                                       else "Corrente nova + roda motriz nova") + (" + avaliar " + ", ".join(outros) if outros else "")))
        if pd.isna(h_tend):
            achados.append(("4-Planejamento", "ALERTA", frota, "", f"Sem tendência válida na fase atual ({len(pts)} ponto(s)) – previsão pela taxa de desgaste do elo no ciclo ou sem previsão"))
        if pd.notna(h_tend) and pd.notna(h_pad) and abs(h_tend - h_pad) > 0.5 * max(ref, 1):
            achados.append(("4-Planejamento", "INFO", frota, "", f"Tendência ({h_tend:,.0f} h) difere do padrão ({h_pad:,.0f} h) em mais de 50% da vida média".replace(",", ".")))
        if pd.isna(h_plan):
            achados.append(("4-Planejamento", "ALERTA", frota, "", "Frota sem previsão: menos de 2 inspeções no ciclo para medir a tendência de desgaste"))
    return pd.DataFrame(cen), pd.DataFrame(plan)


def visao_ultimo_rodante(c, v=None, ini=None, fim=None):
    """Ultimo ciclo encerrado por frota. v = ciclos de referencia para as medias
    (padrao: todos os validos); ini/fim restringem a troca a um periodo (safra)."""
    enc = c[c["status"] == "ENCERRADO"].sort_values(["frota", "n"])
    v = c[c["usa_media"]] if v is None else v
    out = []
    for frota, g in enc.groupby("frota"):
        ult = g.iloc[-1]
        ant = g.iloc[-2] if len(g) >= 2 else None
        if ini is not None and not (ini <= ult["destr_data"] <= fim):
            continue
        m = ult["modelo"]
        vf = v[(v["modelo"] == m) & (v["frente"] == ult["frente"])]
        vu = v[(v["modelo"] == m) & (v["unidade"] == ult["unidade"])]
        ve = v[v["modelo"] == m]
        out.append(dict(frota=frota, modelo=m, unidade=ult["unidade"], frente=ult["frente"], ciclo=ult["ciclo_id"],
                        situacao="OK" if ult["usa_media"] else ("REVISAR – fora do padrão" if ult["completo"] else "INCOMPLETO – início não observado"),
                        data_troca=ult["destr_data"], fonte=ult["fonte_destr"], completo=ult["completo"],
                        inicio_h=ult["inicio_h"], giro_h=ult["giro_h"], destr_h=ult["destr_h"],
                        horas_giro=ult["horas_1a_vida"], horas_2a_vida=ult["horas_2a_vida"], vida_total=ult["vida_total"],
                        ant_horas_giro=ant["horas_1a_vida"] if ant is not None else np.nan,
                        ant_vida_total=ant["vida_total"] if ant is not None and ant["completo"] else np.nan,
                        frente_horas_giro=vf["horas_1a_vida"].mean(), frente_vida=vf["vida_total"].mean(),
                        unidade_horas_giro=vu["horas_1a_vida"].mean(), unidade_vida=vu["vida_total"].mean(),
                        empresa_horas_giro=ve["horas_1a_vida"].mean(), empresa_vida=ve["vida_total"].mean()))
    o = pd.DataFrame(out)
    if len(o):
        o["var_vs_ciclo_ant_%"] = (o["vida_total"] / o["ant_vida_total"] - 1) * 100
        o["var_vs_frente_%"] = (o["vida_total"] / o["frente_vida"] - 1) * 100
        o["var_vs_unidade_%"] = (o["vida_total"] / o["unidade_vida"] - 1) * 100
        o["var_vs_empresa_%"] = (o["vida_total"] / o["empresa_vida"] - 1) * 100
        o = o.sort_values("data_troca", ascending=False)
    return o


def buchas_danificadas(d, c, ev, achados):
    """Bucha danificada em corrente NOVA na 1a vida: ciclo com inicio observado (troca registrada),
    inspecao antes do giro com o pior lado da bucha >= bucha_dano_pct de desgaste antes de atingir a
    meta de horas de giro e com elo < 50% (a bucha se foi antes do elo), ou observacao de bucha
    furada/trincada/quebrada/danificada."""
    linhas = []
    dv = d[d["h_valido"]]
    for _, cy in c[c["inicio_obs"]].iterrows():
        g = dv[dv["frota"] == cy["frota"]]
        fim = cy["giro_h"] if pd.notna(cy["giro_h"]) else (cy["destr_h"] if pd.notna(cy["destr_h"]) else np.inf)
        g = g[(g["horimetro"] > cy["inicio_h"]) & (g["horimetro"] < fim)].sort_values("horimetro")
        for _, x in g.iterrows():
            lados = {l: pct_desgaste(x["modelo"], "BUCHA", x[f"bucha_{l}"]) for l in ("le", "ld")}
            lados = {l: v for l, v in lados.items() if v is not None}
            pior = max(lados.values()) if lados else None
            h_ciclo = x["horimetro"] - cy["inicio_h"]
            obs = str(x["obs_corrente"] or "").upper()
            por_obs = "BUCHA" in obs.replace("BURCHA", "BUCHA") and any(t in obs for t in ("FURAD", "TRINC", "QUEBR", "DANIF", "SOLT"))
            por_med = pior is not None and pior >= PARAM["bucha_dano_pct"] and h_ciclo < PARAM["meta_h_giro"] and (pd.isna(x["pct_elo"]) or x["pct_elo"] < 50)
            if por_med or por_obs:
                lado = "/".join(l.upper() for l, v in lados.items() if v >= PARAM["bucha_dano_pct"]) or "—"
                linhas.append(dict(frota=cy["frota"], modelo=x["modelo"], unidade=x["unidade"], frente=x["frente_curta"], ciclo=cy["ciclo_id"],
                                   inicio_ciclo_h=cy["inicio_h"], data=x["data"], horimetro=x["horimetro_painel"], horas_no_ciclo=h_ciclo,
                                   bucha_le=x["bucha_le"], bucha_ld=x["bucha_ld"], pct_bucha_pior=pior, pct_elo=x["pct_elo"], lado=lado,
                                   criterio=("OBSERVAÇÃO" if por_obs and not por_med else "MEDIÇÃO" if por_med and not por_obs else "MEDIÇÃO + OBSERVAÇÃO"),
                                   obs="" if obs in ("NAN", "NONE", "S/INFO") else obs[:160]))
                break  # primeira ocorrencia do ciclo
    b = pd.DataFrame(linhas)
    for _, r in b.iterrows():
        achados.append(("7-Buchas 1ª vida", "ALERTA", r["frota"], r["ciclo"],
                        f"Bucha danificada em corrente nova: {r['pct_bucha_pior']:.0f}% de desgaste ({r['lado']}) com {r['horas_no_ciclo']:.0f} h de ciclo e elo {r['pct_elo']:.0f}% em {r['data']:%d/%m/%Y}"
                        if pd.notna(r["pct_bucha_pior"]) and pd.notna(r["pct_elo"]) else f"Bucha danificada em corrente nova (observação) em {r['data']:%d/%m/%Y}"))
    return b


def roda_motriz(d, plan, achados):
    """Roda motriz por frota: desgaste atual (pior lado, tabela ITM) e tendencia de desgaste.
    A fase atual da motriz comeca na ultima troca detectada (queda >= motriz_queda_troca_pct pontos de %
    entre inspecoes, ou seja, roda nova). Regressao linear % x horimetro na fase -> horimetro em que
    chega a 100%. Medida fora da faixa plausivel do modelo (ex.: digitacao do passo no campo) e ignorada.
    Situacao: TROCAR (>= 100% ou tendencia ja passou de 100%), TENDÊNCIA <= 400 H, TENDÊNCIA, SEM TENDÊNCIA."""
    faixa = {"CH570": (160.0, 192.0), "CH950": (190.0, 228.0)}
    pl = plan.set_index("frota") if len(plan) else pd.DataFrame()
    linhas = []
    for frota, g in d[d["h_valido"]].groupby("frota"):
        g = g.sort_values(["data", "horimetro"])
        u = g.iloc[-1]
        lo, hi = faixa.get(u["modelo"], (0, 1e9))
        ok = g["motriz_min"].between(lo, hi)
        for _, x in g[~ok & g["motriz_min"].notna()].iterrows():
            achados.append(("1-Inspeções", "ALERTA", frota, x["id_insp"], f"Roda motriz {x['motriz_min']:g} mm em {x['data']:%d/%m/%Y} fora da faixa do {u['modelo']} ({lo:g}–{hi:g} mm) – medida ignorada"))
        gm = g[ok & g["pct_motriz"].notna()]
        if gm.empty:
            continue
        # inicio da fase: ultima queda grande do % (roda nova)
        ini = 0
        vals = gm["pct_motriz"].values
        for k in range(1, len(vals)):
            if vals[k] <= vals[k - 1] - PARAM["motriz_queda_troca_pct"]:
                ini = k
        fase = gm.iloc[ini:]
        ult = gm.iloc[-1]
        h_atual = u["horimetro"]
        a = h100 = np.nan
        if len(fase) >= 2 and fase["horimetro"].max() - fase["horimetro"].min() >= 100:
            a, b = np.polyfit(fase["horimetro"], fase["pct_motriz"], 1)
            # inclinacao quase zero (medidas repetidas) projeta bilhoes de horas e estoura a data prevista:
            # abaixo de 0,1% a cada 1000 h conta como sem tendencia
            if a > 1e-4:
                h100 = (100 - b) / a
            else:
                a = np.nan
        pct = ult["pct_motriz"]
        h_rest = h100 - h_atual if pd.notna(h100) else np.nan
        if pct >= 100:
            h_rest = min(h_rest, 0) if pd.notna(h_rest) else 0.0
        if pd.notna(h_rest) and h_rest <= 0:
            sit = "TROCAR"
        elif pd.notna(h_rest) and h_rest <= 400:
            sit = "TENDÊNCIA ≤ 400 H"
        elif pd.notna(a) and a > 0:
            sit = "TENDÊNCIA"
        else:
            sit = "SEM TENDÊNCIA"
        p = pl.loc[frota] if frota in pl.index else None
        tx = p["horas_dia"] if p is not None and pd.notna(p["horas_dia"]) and p["horas_dia"] > 0 else PARAM["horas_dia_fallback"]
        data_prev = u["data"] + pd.Timedelta(days=max(h_rest, 0) / tx) if pd.notna(h_rest) else pd.NaT
        rod_h = p["horas_restantes"] if p is not None else np.nan
        rod_ev = p["proximo_evento"] if p is not None else ""
        if sit == "SEM TENDÊNCIA":
            rec = "Acompanhar nas próximas inspeções"
        elif pd.notna(rod_h) and pd.notna(h_rest) and h_rest < rod_h - 100:
            rec = ("Trocar a roda motriz já" if sit == "TROCAR" else "Antecipar a troca da roda motriz") + \
                  f" – chega a 100% antes {('do giro' if str(rod_ev).startswith('GIRO') else 'da troca do rodante')} ({max(rod_h, 0):,.0f} h)".replace(",", ".")
        else:
            rec = "Trocar a roda motriz junto " + ("do giro P&B" if str(rod_ev).startswith("GIRO") else "da troca do rodante") + " (kit)"
        if sit == "TROCAR":
            achados.append(("4-Planejamento", "ALERTA", frota, "", f"Roda motriz com {pct:.0f}% de desgaste ({u['data']:%d/%m/%Y}) – trocar"))
        linhas.append(dict(frota=frota, modelo=u["modelo"], unidade=u["unidade"], frente=u["frente_curta"],
                           data_inspecao_motriz=ult["data"], motriz_le=ult["motriz_le"], motriz_ld=ult["motriz_ld"],
                           pct_motriz=pct, motriz_inicio_fase_h=fase["horimetro"].iloc[0] - u["offset_h"],
                           motriz_n_pontos=len(fase), motriz_taxa=a * 1000 if pd.notna(a) else np.nan,
                           motriz_h_prev_painel=h100 - u["offset_h"] if pd.notna(h100) else np.nan,
                           motriz_horas_restantes=h_rest, motriz_data_prevista=data_prev, motriz_situacao=sit,
                           rodante_evento=rod_ev, rodante_horas_restantes=rod_h, motriz_recomendacao=rec))
    return pd.DataFrame(linhas)


def periodo_safra(d):
    ref = d["data"].max()
    ini = pd.Timestamp(PARAM["inicio_safra"]) if PARAM["inicio_safra"] else pd.Timestamp(ref.year, 1, 1)
    fim = pd.Timestamp(PARAM["fim_safra"]) if PARAM["fim_safra"] else pd.Timestamp(ini.year, 12, 31, 23, 59)
    return ini, fim


def safra_atual(d, c, ev, pad_hist, achados):
    """Visao da SAFRA ATUAL: usa somente dados do periodo como dados e parametros.
    - padroes de horas calculados so com ciclos encerrados na safra;
    - planejamento recalculado com esses padroes (modelo com poucos ciclos usa o historico);
    - trocas da safra comparadas com a frota (ciclo anterior), frente, unidade e empresa na safra;
    - horas trabalhadas, giros e trocas por frota na safra."""
    ini, fim = periodo_safra(d)
    nome = f"Safra {ini.year}" if (ini.month, ini.day) == (1, 1) else f"Safra {ini.year}/{str(ini.year + 1)[2:]}"
    cs = c[(c["destr_data"] >= ini) & (c["destr_data"] <= fim)].copy()
    tmp = []
    pad_s = padroes(cs, tmp) if cs["usa_media"].any() else pd.DataFrame(columns=pad_hist.columns)
    # comparacao safra x historico
    if len(pad_s):
        h = pad_hist.set_index(["nivel", "chave"])
        for col in ("media_h_giro", "media_h_2a_vida", "media_vida_total", "n_ciclos"):
            pad_s["hist_" + col] = [h[col].get((a, b), np.nan) for a, b in zip(pad_s["nivel"], pad_s["chave"])]
        pad_s["var_vida_vs_hist"] = (pad_s["media_vida_total"] / pad_s["hist_media_vida_total"] - 1) * 100
        pad_s["var_giro_vs_hist"] = (pad_s["media_h_giro"] / pad_s["hist_media_h_giro"] - 1) * 100
    for _, r in pad_s[pad_s["nivel"] == "MODELO"].iterrows() if len(pad_s) else []:
        if r["n_ciclos"] < PARAM["min_ciclos_padrao_safra"]:
            achados.append(("6-Safra atual", "ALERTA", r["chave"], "", f"{nome}: só {int(r['n_ciclos'])} ciclo(s) do {r['chave']} – planejamento usa o padrão histórico"))
        elif pd.notna(r.get("var_vida_vs_hist")) and abs(r["var_vida_vs_hist"]) > 10:
            achados.append(("6-Safra atual", "INFO", r["chave"], "", f"{nome}: vida média {r['media_vida_total']:,.0f} h, {r['var_vida_vs_hist']:+.0f}% vs histórico".replace(",", ".")))
    for m in sorted(set(d["modelo"].dropna()) - set(pad_s.loc[pad_s["nivel"] == "MODELO", "chave"] if len(pad_s) else [])):
        achados.append(("6-Safra atual", "ALERTA", m, "", f"{nome}: nenhum ciclo completo do {m} – planejamento usa o padrão histórico"))
    cen_s, plan_s = cenario_e_planejamento(d, c, pad_s, achados, pad_fallback=pad_hist, auditar=False, modo="tendencia")
    vis_s = visao_ultimo_rodante(c, v=cs[cs["usa_media"]], ini=ini, fim=fim)
    # por frota na safra
    ds = d[(d["data"] >= ini) & (d["data"] <= fim)]
    evs = ev[(ev["data"] >= ini) & (ev["data"] <= fim)] if len(ev) else ev
    linhas = []
    for frota, g in d.groupby("frota"):
        gs = ds[(ds["frota"] == frota) & ds["h_valido"]].sort_values("data")
        e = evs[evs["frota"] == frota] if len(evs) else evs
        u = g.sort_values("data").iloc[-1]
        horas = gs["horimetro"].max() - gs["horimetro"].min() if len(gs) >= 2 else np.nan
        dias = (gs["data"].max() - gs["data"].min()).days if len(gs) >= 2 else 0
        linhas.append(dict(frota=frota, modelo=u["modelo"], unidade=u["unidade"], frente=u["frente_curta"],
                           inspecoes_safra=int(((ds["frota"] == frota)).sum()), horas_safra=horas,
                           horas_dia_safra=horas / dias if dias >= 7 else np.nan,
                           giros_safra=int((e["tipo"] == "GIRO").sum()) if len(e) else 0,
                           trocas_safra=int((e["tipo"] == "DESTRUICAO").sum()) if len(e) else 0,
                           vida_media_safra=cs[(cs["frota"] == frota) & cs["usa_media"]]["vida_total"].mean()))
        if not len(gs):
            achados.append(("6-Safra atual", "ALERTA", frota, "", f"{nome}: frota sem inspeção válida no período"))
    fr_s = pd.DataFrame(linhas)
    resumo = dict(safra=nome, inicio=ini, fim=fim, inspecoes=len(ds), frotas_inspecionadas=int(ds["frota"].nunique()),
                  giros=int((evs["tipo"] == "GIRO").sum()) if len(evs) else 0, trocas=int((evs["tipo"] == "DESTRUICAO").sum()) if len(evs) else 0,
                  ciclos_completos=int(cs["usa_media"].sum()), horas_totais=fr_s["horas_safra"].sum())
    return dict(resumo=resumo, padroes=pad_s, planejamento=plan_s, cenario=cen_s, trocas=vis_s, frotas=fr_s, ciclos=cs)


def auditar_sol_atend(sol, os_df, achados):
    if sol is None or sol.empty:
        achados.append(("5-Solicitado x Atendido", "INFO", "TODAS", "", "Planilha solicitados x atendidos não carregada"))
        return
    s = sol.copy()
    s["QS"], s["QA"] = s["QTD_SOLICITADA"].map(num).fillna(0), s["QTD_ATENDIDA"].map(num).fillna(0)
    for _, r in s.iterrows():
        if r["QA"] > r["QS"]:
            achados.append(("5-Solicitado x Atendido", "ERRO", r.get("FROTA", ""), r.get("OS", ""), f"{r['CODIGO_MATERIAL']}: atendido {r['QA']:g} > solicitado {r['QS']:g}"))
        elif r["QA"] < r["QS"]:
            achados.append(("5-Solicitado x Atendido", "ALERTA", r.get("FROTA", ""), r.get("OS", ""), f"{r['CODIGO_MATERIAL']}: atendido {r['QA']:g} de {r['QS']:g} solicitado"))
    if os_df is not None and not os_df.empty:
        sem_os = set(s["OS"].str.strip()) - set(os_df["OS"].str.strip())
        if sem_os:
            achados.append(("5-Solicitado x Atendido", "ALERTA", "TODAS", "", f"{len(sem_os)} OS no solicitado x atendido sem registro na base de OS"))


# ---------------------------------------------------------------- 6. execucao + saida
ACHADOS_APP = []


def ler_inspecoes_app(caminho):
    """Inspecoes lancadas no app "Inspecao de Rodantes" (colecao `inspecoes` do banco do app),
    exportadas como JSON: lista de documentos {id, data:{...}} ou de registros planos.
    Convertidas para as mesmas colunas do laudo."""
    if not caminho or not os.path.exists(caminho):
        return None
    bruto = json.load(open(caminho, encoding="utf-8"))
    autorizados, canc = None, {}
    if isinstance(bruto, dict):
        autorizados = bruto.get("autorizados")
        canc = bruto.get("cancelamentos") or {}
        bruto = bruto.get("rows") or bruto.get("docs") or []
    regs, ignorados, cancel = [], 0, []
    for d in bruto:
        r = dict(d.get("data", d)) if isinstance(d, dict) else {}
        r["app_id"] = d.get("id", r.get("app_id", "")) if isinstance(d, dict) else ""
        autor = d.get("autor") if isinstance(d, dict) else None
        # so entram lancamentos de inspetores autorizados pelo dono do app (cadastro/inspetores)
        if autorizados is not None and autor not in autorizados:
            ignorados += 1
            continue
        r["autor"] = autor
        c = canc.get(f"{autor}__{r['app_id']}")
        if c:  # cancelamento gravado pelo dono (area cancelamentos/, so o dono grava)
            r.update(status="CANCELADA", estava_no_dashboard=c.get("estava_no_dashboard"), motivo_cancelamento=c.get("motivo_cancelamento"))
        # inspecao cancelada no app nao entra: se ja estava no dashboard, sai na proxima atualizacao
        if str(r.get("status", "")).upper() == "CANCELADA":
            cancel.append(r)
            continue
        regs.append(r)
    for r in cancel:
        txt = f"Inspeção cancelada no app – frota {r.get('frota')}, {str(r.get('data', ''))[:10]}, {r.get('horimetro')} h"
        if r.get("estava_no_dashboard"):
            txt += " (estava no dashboard – removida)"
        if r.get("motivo_cancelamento"):
            txt += f" – motivo: {r['motivo_cancelamento']}"
        ACHADOS_APP.append(("1-Inspeções", "INFO", str(r.get("frota", "")), "", txt))
    if ignorados:
        ACHADOS_APP.append(("1-Inspeções", "ALERTA", "APP", "", f"{ignorados} inspeção(ões) do app lançada(s) por usuário não autorizado – ignorada(s)"))
    if not regs:
        return None
    df = pd.DataFrame(regs)
    ren = {"modelo": "modelo_raw", "obs": "obs_corrente"}
    df = df.rename(columns=ren)
    for c in set(COLS.values()) | {"modelo_raw", "obs_corrente"}:
        if c not in df.columns:
            df[c] = None
    df["linha_laudo"] = "APP:" + df["app_id"].astype(str)
    df["status_vistoria"] = "APP"
    # inspeções lançadas antes do campo do elevador existir no app: a medida veio escrita na observação
    # ("Elevador LD 2.0", "Elevador LE 2.30", "Elevador 3.25" = os dois lados). Preenche só o que estiver vazio.
    for i, r in df.iterrows():
        le, ld = elevador_da_obs(r.get("obs_corrente"))
        if (r.get("elevador_le") in (None, "") or pd.isna(r.get("elevador_le"))) and le is not None:
            df.at[i, "elevador_le"] = le
        if (r.get("elevador_ld") in (None, "") or pd.isna(r.get("elevador_ld"))) and ld is not None:
            df.at[i, "elevador_ld"] = ld
    return df


def elevador_da_obs(obs):
    import re
    if not isinstance(obs, str) or "ELEVADOR" not in obs.upper():
        return None, None
    t = obs.upper().replace(",", ".")
    le = re.search(r"ELEVADOR\s*(?:L/?E|LE)\s*[:=]?\s*(\d+(?:\.\d+)?)", t)
    ld = re.search(r"ELEVADOR\s*(?:L/?D|LD)\s*[:=]?\s*(\d+(?:\.\d+)?)", t)
    ambos = re.search(r"ELEVADOR\s*[:=]?\s*(\d+(?:\.\d+)?)", t)
    f = lambda m: float(m.group(1)) if m else None
    vle, vld = f(le), f(ld)
    if vle is None and vld is None and ambos:
        vle = vld = f(ambos)
    return vle, vld


def mesclar_base_app(base, novo):
    """Base de inspecoes do app guardada no Projeto (rodantes/base_inspecoes_app.json).
    Une a base anterior com a leitura atual do banco do app (chave autor+id): nada que ja foi
    gravado na base some, mesmo que o registro deixe de existir no app. Cancelamentos so vem da
    area `cancelamentos/` (so o dono grava) e ficam registrados na base."""
    base = base or {}
    docs = {f"{d.get('autor')}__{d.get('id')}": d for d in base.get("docs", [])}
    for d in novo.get("docs", []):
        k = f"{d.get('autor')}__{d.get('id')}"
        if k in docs:
            docs[k]["data"] = {**docs[k].get("data", {}), **d.get("data", {})}
        else:
            docs[k] = d
    canc = {**base.get("cancelamentos", {}), **novo.get("cancelamentos", {})}
    # eventos de giro/destruicao lancados no app: mesma regra (chave autor+id, nada some)
    evs = {f"{e.get('autor')}__{e.get('id')}": e for e in base.get("eventos", [])}
    for e in novo.get("eventos", []):
        k = f"{e.get('autor')}__{e.get('id')}"
        if k in evs:
            evs[k]["data"] = {**evs[k].get("data", {}), **e.get("data", {})}
        else:
            evs[k] = e
    return {"atualizado_em": dt.datetime.now().isoformat(timespec="seconds"),
            "autorizados": novo.get("autorizados", base.get("autorizados")),
            "docs": sorted(docs.values(), key=lambda d: str(d.get("data", {}).get("criado_em", ""))),
            "cancelamentos": canc,
            "eventos": sorted(evs.values(), key=lambda e: str(e.get("data", {}).get("criado_em", "")))}


def intervencoes_app(d, caminho, achados):
    """Intervencoes (giro/destruicao) registradas pela equipe de rodantes no app (lista `eventos` da base).
    Servem para dizer QUANDO a intervencao foi feita (data e horimetro). Nao criam evento: o tipo e a
    existencia do giro/troca vem das inspecoes (ver aplicar_intervencoes_app).
    Cancelados (cancelamentos/, chave autor__id) e de autor fora de `autorizados` nao entram."""
    if not caminho or not os.path.exists(caminho):
        return pd.DataFrame()
    bruto = json.load(open(caminho, encoding="utf-8"))
    if not isinstance(bruto, dict) or not bruto.get("eventos"):
        return pd.DataFrame()
    autorizados, canc = bruto.get("autorizados"), bruto.get("cancelamentos") or {}
    out, n_canc = [], 0
    for e in bruto["eventos"]:
        x, autor, eid = e.get("data", {}), e.get("autor"), e.get("id")
        if autorizados is not None and autor not in autorizados:
            continue
        if canc.get(f"{autor}__{eid}") or str(x.get("status", "")).upper() == "CANCELADA":
            n_canc += 1
            continue
        tipo = str(x.get("tipo") or "").upper().replace("Ç", "C").replace("Ã", "A")
        frota = str(x.get("frota", "")).strip()
        frota = frota[:-2] if frota.endswith(".0") else frota
        data, h = pd.to_datetime(x.get("data"), errors="coerce"), num(x.get("horimetro"))
        if pd.isna(data) or pd.isna(h):
            achados.append(("2-Zerar/OS", "ALERTA", frota, eid, "Intervenção do app sem data ou horímetro – ignorada"))
            continue
        g = d[(d["frota"] == frota) & d["h_valido"]].sort_values("data")
        if g.empty:
            achados.append(("2-Zerar/OS", "ALERTA", frota, eid, "Intervenção do app para frota sem inspeções – ignorada"))
            continue
        antes = g[g["data"] <= data]
        ref = antes.iloc[-1] if len(antes) else g.iloc[0]
        # o app recebe o horimetro do PAINEL; aplica o mesmo ajuste de zeramento das inspecoes da frota
        h_corr = h + (ref["offset_h"] if pd.notna(ref.get("offset_h")) else 0.0)
        out.append(dict(id=eid, frota=frota, tipo=tipo if tipo in ("GIRO", "DESTRUICAO") else "", data=data,
                        horimetro=h_corr, horimetro_painel=h, obs=x.get("obs", ""), autor=autor,
                        lancado_por=x.get("criado_por_nome") or autor, lancado_em=x.get("criado_em", "")))
    if n_canc:
        achados.append(("2-Zerar/OS", "INFO", "APP", "", f"{n_canc} intervenção(ões) do app cancelada(s) – ignorada(s)"))
    return pd.DataFrame(out)


def tipo_pela_fase(d, frota, data, ev):
    """Tipo provavel de uma intervencao sem tipo: GIRO se a frota estava na 1a vida, DESTRUICAO se ja girada
    (ultimo evento antes da data, senao o campo GIRADA da ultima inspecao antes da data)."""
    if ev is not None and len(ev):
        e = ev[(ev["frota"] == frota) & (ev["data"] <= data)].sort_values("data")
        if len(e):
            return "DESTRUICAO" if e.iloc[-1]["tipo"] == "GIRO" else "GIRO"
    g = d[(d["frota"] == frota) & (d["data"] <= data)].sort_values(["data", "horimetro"])
    return "DESTRUICAO" if len(g) and g.iloc[-1]["girada"] == "SIM" else "GIRO"


def aplicar_intervencoes_app(ev, iv, achados, d=None):
    """Intervencoes do app (quando o giro/troca foi feito):
    1. com giro/troca DETECTADO NA INSPECAO da mesma frota na janela (inspecao anterior - 7 dias ate a inspecao
       que detectou + 7 dias): a data e o horimetro lancados passam a valer para o evento; o TIPO e o da inspecao;
    1b. deteccao mais tarde: o PRIMEIRO giro/troca detectado pela inspecao depois da intervencao, se for do mesmo
       tipo, confirma a intervencao mesmo fora da janela (a inspecao demorou a marcar) - vale a data lancada;
    2. sem deteccao: a intervencao CRIA o evento com o tipo lancado (sem tipo, deduzido pela fase da frota), como
       uma OS sem confirmacao. Quando a inspecao seguinte detectar o giro/troca, ele casa com a intervencao (regra 1/1b)
       e nao duplica.
    Nos casos 1b e 2, inspecoes feitas depois da intervencao que ainda contradizem o lancamento (GIRADA = NAO depois
    de um giro, GIRADA = SIM depois de uma destruicao) geram alerta no auditor."""
    if iv is None or not len(iv):
        return ev
    ev = ev.copy() if ev is not None and len(ev) else pd.DataFrame(columns=["frota", "tipo", "data", "horimetro", "fonte", "os"])
    if "app_id" not in ev.columns:
        ev["app_id"] = ""
    ev["app_id"] = ev["app_id"].fillna("")
    aplicadas, criadas, novos = 0, 0, []
    sete = pd.Timedelta(days=7)

    def contradicoes(x, tipo, ate=None):
        """Inspecoes da frota depois da intervencao (e antes da deteccao que a confirmou) que contradizem o tipo."""
        if d is None or "girada" not in d.columns:
            return
        g = d[(d["frota"] == x["frota"]) & d["h_valido"] & (d["data"] > x["data"])]
        if ate is not None:
            g = g[g["data"] < ate]
        # so ate o proximo giro/troca da frota (depois dele a GIRADA muda de sentido)
        prox = ev[(ev["frota"] == x["frota"]) & (ev["data"] > x["data"]) & (ev["app_id"] != x["id"])]
        if len(prox):
            g = g[g["data"] < prox["data"].min()]
        errado = "NÃO" if tipo == "GIRO" else "SIM"
        g = g[g["girada"] == errado].sort_values("data")
        if len(g):
            datas = ", ".join(f"{t:%d/%m/%Y}" for t in g["data"].head(5)) + (" …" if len(g) > 5 else "")
            achados.append(("2-Zerar/OS", "ALERTA", x["frota"], x["id"],
                            f"{tipo} lançado no app em {x['data']:%d/%m/%Y}, mas {len(g)} inspeção(ões) depois dele ainda marcam "
                            f"GIRADA = {errado} ({datas}) – conferir o lançamento ou o apontamento da inspeção"))

    for _, x in iv.sort_values("data").iterrows():
        cand = ev[(ev["frota"] == x["frota"]) & ev["fonte"].astype(str).str.contains("INSPECAO") & (ev["app_id"] == "")]
        tardia = None
        if "data_ant" in ev.columns and len(cand):
            janela = cand[(cand["data_ant"] - sete <= x["data"]) & (x["data"] <= cand["data_det"] + sete)]
            if not len(janela):
                # 1b: primeiro giro/troca detectado depois da intervencao, do mesmo tipo
                depois = cand[cand["data_det"] + sete >= x["data"]].sort_values("data_det")
                if len(depois) and (not x["tipo"] or depois.iloc[0]["tipo"] == x["tipo"]):
                    tardia = depois.iloc[0]
                    janela = depois.iloc[[0]]
            cand = janela
        else:
            cand = cand.iloc[0:0]
        if len(cand):
            mesmo = cand[cand["tipo"] == x["tipo"]] if x["tipo"] else cand
            k = (mesmo if len(mesmo) else cand).index[0]
            if tardia is not None:
                achados.append(("2-Zerar/OS", "INFO", x["frota"], x["id"],
                                f"{ev.at[k, 'tipo']} lançado no app em {x['data']:%d/%m/%Y} confirmado pela inspeção de "
                                f"{ev.at[k, 'data_det']:%d/%m/%Y} ({(ev.at[k, 'data_det'] - x['data']).days} dias depois) – vale a data lançada"))
            if x["tipo"] and x["tipo"] != ev.at[k, "tipo"]:
                achados.append(("2-Zerar/OS", "ALERTA", x["frota"], x["id"],
                                f"Intervenção de {x['data']:%d/%m/%Y} lançada no app como {x['tipo']}, mas a inspeção detectou "
                                f"{ev.at[k, 'tipo']} – vale a inspeção; revisar o lançamento"))
            ev.at[k, "data"] = x["data"]
            ev.at[k, "horimetro"] = x["horimetro"]
            ev.at[k, "janela_h"] = 0
            ev.at[k, "fonte"] = f"{ev.at[k, 'fonte']}+APP"
            ev.at[k, "app_id"] = x["id"]
            ev.at[k, "os"] = f"{ev.at[k, 'os']} | APP:{x['id']}" if str(ev.at[k, "os"] or "") else f"APP:{x['id']}"
            if tardia is not None:
                contradicoes(x, ev.at[k, "tipo"], ate=ev.at[k, "data_det"])
            aplicadas += 1
            continue
        # sem deteccao na inspecao: vale o lancamento
        tipo = x["tipo"]
        if not tipo:
            tipo = tipo_pela_fase(d, x["frota"], x["data"], ev) if d is not None else "GIRO"
            achados.append(("2-Zerar/OS", "ALERTA", x["frota"], x["id"],
                            f"Intervenção de {x['data']:%d/%m/%Y} lançada sem tipo – considerado {tipo} pela fase da frota; revisar o lançamento"))
        g = d[d["frota"] == x["frota"]].sort_values("data") if d is not None else pd.DataFrame()
        u = g.iloc[-1] if len(g) else {}
        novos.append(dict(frota=x["frota"], tipo=tipo, fonte="APP", data=x["data"], horimetro=x["horimetro"], h_fonte="APP",
                          janela_h=0, os=f"APP:{x['id']}", app_id=x["id"], materiais="",
                          frente=u.get("frente_curta", "") if len(g) else "", unidade=u.get("unidade", "") if len(g) else "",
                          modelo=u.get("modelo") if len(g) else None))
        achados.append(("2-Zerar/OS", "ALERTA", x["frota"], x["id"],
                        f"{tipo} lançado no app em {x['data']:%d/%m/%Y} ({x['horimetro_painel']:,.0f} h) aplicado sem confirmação nas inspeções "
                        f"– conferir na próxima inspeção".replace(",", ".")))
        contradicoes(x, tipo)
        criadas += 1
    if novos:
        ev = pd.concat([ev, pd.DataFrame(novos)], ignore_index=True)
    if aplicadas or criadas:
        achados.append(("2-Zerar/OS", "INFO", "APP", "", f"Intervenções do app: {aplicadas} confirmada(s) pela inspeção (data e horímetro do giro/troca "
                        f"detectado) e {criadas} aplicada(s) sem confirmação da inspeção"))
    return ev.sort_values(["frota", "horimetro"]).reset_index(drop=True)


def tabela_intervencoes(iv, ev):
    """Intervencoes do app com a situacao: CONFIRMADA PELA INSPEÇÃO (data/horimetro usados no giro/troca detectado
    na inspecao; o tipo e o da inspecao) ou SEM CONFIRMAÇÃO DA INSPEÇÃO (o evento foi criado pelo lancamento)."""
    cols = ["frota", "data", "horimetro_painel", "situacao", "tipo_detectado", "tipo_informado", "obs", "lancado_por", "lancado_em", "id"]
    if iv is None or not len(iv):
        return pd.DataFrame(columns=cols)
    det, conf = {}, set()
    if ev is not None and len(ev) and "app_id" in ev.columns:
        for _, r in ev.iterrows():
            if r.get("app_id"):
                det[r["app_id"]] = r["tipo"]
                if "INSPECAO" in str(r.get("fonte", "")):
                    conf.add(r["app_id"])
    t = iv.copy()
    t["situacao"] = ["CONFIRMADA PELA INSPEÇÃO" if i in conf else ("SEM CONFIRMAÇÃO DA INSPEÇÃO" if i in det else "NÃO APLICADA")
                     for i in t["id"]]
    t["tipo_detectado"] = [det.get(i, "") for i in t["id"]]
    t["tipo_informado"] = t["tipo"]
    return t[cols].sort_values(["data", "frota"], ascending=[False, True]).reset_index(drop=True)


def ultimas_informacoes(d, interv):
    """Por frota: ultima inspecao lancada (laudo ou app) e ultima intervencao registrada no app."""
    g = d.sort_values(["frota", "data", "horimetro_painel"]).groupby("frota").tail(1)
    ui = pd.DataFrame({
        "frota": g["frota"].values,
        "ultima_inspecao_data": g["data"].values,
        "ultima_inspecao_horimetro": g["horimetro_painel"].values,
        "ultima_inspecao_inspetor": g["inspetor"].values if "inspetor" in g else None,
        "ultima_inspecao_origem": g["origem"].values if "origem" in g else None,
    })
    cols_iv = ["ultima_intervencao_data", "ultima_intervencao_horimetro", "ultima_intervencao_tipo",
               "ultima_intervencao_situacao", "ultima_intervencao_obs", "ultima_intervencao_por"]
    if interv is not None and len(interv):
        h = interv.sort_values(["frota", "data"]).groupby("frota").tail(1)
        iv = pd.DataFrame({
            "frota": h["frota"].values, "ultima_intervencao_data": h["data"].values,
            "ultima_intervencao_horimetro": h["horimetro_painel"].values,
            "ultima_intervencao_tipo": [a or b or "NÃO INFORMADO" for a, b in zip(h["tipo_detectado"], h["tipo_informado"])],
            "ultima_intervencao_situacao": h["situacao"].values, "ultima_intervencao_obs": h["obs"].values,
            "ultima_intervencao_por": h["lancado_por"].values})
        ui = ui.merge(iv, on="frota", how="left")
    else:
        for c in cols_iv:
            ui[c] = None
    return ui


def com_ultimas(df, ui):
    """Acrescenta as colunas de ultima inspecao/intervencao (sem mexer nas que ja existem)."""
    if df is None or not len(df) or "frota" not in df.columns:
        return df
    return df.merge(ui, on="frota", how="left")


def executar(laudo, entradas=None, saida="saida", app=None):
    achados = []
    raw = ler_laudo(laudo)
    raw["origem"] = "LAUDO"
    ACHADOS_APP.clear()
    ap_df = ler_inspecoes_app(app)
    achados.extend(ACHADOS_APP)
    if ap_df is not None:
        ap_df["origem"] = "APP"
        chave = lambda x: x["frota"].astype(str).str.replace(r"\.0$", "", regex=True) + "|" + pd.to_datetime(x["data"], errors="coerce").dt.strftime("%Y-%m-%d") + "|" + pd.to_numeric(x["horimetro"], errors="coerce").round(0).astype(str)
        dup = chave(ap_df).isin(set(chave(raw)))
        if dup.any():
            achados.append(("1-Inspeções", "INFO", "APP", "", f"{int(dup.sum())} inspeção(ões) do app já constavam no laudo (mesma frota, data e horímetro) – ignoradas"))
        ap_df = ap_df[~dup]
        raw = pd.concat([raw, ap_df[[c for c in raw.columns if c in ap_df.columns] + ["app_id"]]], ignore_index=True)
        achados.append(("1-Inspeções", "INFO", "APP", "", f"{len(ap_df)} inspeção(ões) lançada(s) pelo app incorporada(s)"))
    d = normalizar(raw)
    d = validar_horimetro(d, achados)
    auditar_inspecoes(d, achados)
    materiais = ler_tabela_opcional(entradas, "materiais")
    os_df = ler_tabela_opcional(entradas, "ordens_servico")
    sol = ler_tabela_opcional(entradas, "solicitado_atendido")
    ev_i = detectar_eventos_inspecao(d, achados)
    ev_o = eventos_os(d, materiais, os_df, sol, achados)
    tem_os = os_df is not None and not os_df.empty
    inicio_os = pd.to_datetime(os_df["DATA"], dayfirst=True, errors="coerce").min() if tem_os else None
    ev = consolidar_eventos(ev_i, ev_o, achados, tem_os=tem_os, inicio_os=inicio_os)
    # intervencoes lancadas no app: so data/horimetro do giro/troca que a inspecao detectou (o tipo vem da inspecao)
    iv = intervencoes_app(d, app, achados)
    ev = aplicar_intervencoes_app(ev, iv, achados, d)
    interv = tabela_intervencoes(iv, ev)
    c = montar_ciclos(d, ev)
    c = filtrar_validos(c, achados)
    pad = padroes(c, achados)
    cen, plan = cenario_e_planejamento(d, c, pad, achados)
    vis = visao_ultimo_rodante(c)
    saf = safra_atual(d, c, ev, pad, achados)
    buchas = buchas_danificadas(d, c, ev, achados)
    motriz = roda_motriz(d, plan, achados)
    auditar_sol_atend(sol, os_df, achados)
    aud = pd.DataFrame(achados, columns=["processo", "severidade", "frota", "referencia", "achado"])
    resumo = (aud.groupby(["processo", "severidade"]).size().unstack(fill_value=0).reset_index())
    for col in ("ERRO", "ALERTA", "INFO"):
        if col not in resumo:
            resumo[col] = 0
    resumo["status"] = np.where(resumo["ERRO"] > 0, "REPROVADO", np.where(resumo["ALERTA"] > 0, "APROVADO COM RESSALVAS", "APROVADO"))
    os.makedirs(saida, exist_ok=True)
    # ultima inspecao lancada e ultima intervencao da equipe de rodantes, para o responsavel decidir
    ui = ultimas_informacoes(d, interv)
    plan, vis = com_ultimas(plan, ui), com_ultimas(vis, ui)
    saf["planejamento"] = com_ultimas(saf["planejamento"], ui)
    out = dict(inspecoes=d, eventos=ev, ciclos=c, padroes=pad, cenario=cen, planejamento=plan,
               ultimo_rodante=vis, auditoria=aud, auditoria_resumo=resumo, safra=saf, buchas=buchas, motriz=motriz,
               intervencoes=interv, ultimas=ui)
    return out


def tabela_desgaste_df():
    rows = []
    for m, comps in TABELAS.items():
        for k, (desc, inst, vals) in comps.items():
            row = dict(modelo=m, componente=k, medida=desc, instrumento=inst)
            row.update({f"{p}%": v for p, v in zip(range(0, 101, 10), vals)})
            rows.append(row)
    return pd.DataFrame(rows)


def gravar_excel(out, caminho):
    abas = [("Planejamento", out["planejamento"]), ("Cenario_Atual", out["cenario"]),
            ("Ultimo_Rodante", out["ultimo_rodante"]), ("Padroes_Horas", out["padroes"]),
            ("Safra_Planejamento", out["safra"]["planejamento"]), ("Safra_Padroes", out["safra"]["padroes"]),
            ("Safra_Trocas", out["safra"]["trocas"]), ("Safra_Frotas", out["safra"]["frotas"]),
            ("Safra_Resumo", pd.DataFrame([out["safra"]["resumo"]])), ("Buchas_Danificadas", out["buchas"]), ("Roda_Motriz", out["motriz"]),
            ("Intervencoes_App", out["intervencoes"]),
            ("BD_Ciclos", out["ciclos"]), ("BD_Eventos", out["eventos"]),
            ("Auditoria_Resumo", out["auditoria_resumo"]), ("Auditoria", out["auditoria"]),
            ("BD_Inspecoes", out["inspecoes"]), ("Tabela_Desgaste_ITM", tabela_desgaste_df())]
    with pd.ExcelWriter(caminho, engine="openpyxl") as w:
        for nome, df in abas:
            df.to_excel(w, sheet_name=nome, index=False)
    return caminho


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("comando", choices=["atualizar", "auditar", "mesclar-base", "laudo-csv"])
    ap.add_argument("--laudo")
    ap.add_argument("--base", help="mesclar-base: base_inspecoes_app.json (Projeto); --app = leitura atual do banco do app")
    ap.add_argument("--entradas", default=None)
    ap.add_argument("--saida", default="saida")
    ap.add_argument("--app", default=None, help="JSON com as inspeções do app Inspeção de Rodantes")
    a = ap.parse_args()
    if a.comando == "laudo-csv":
        # gera a copia texto do laudo para o Projeto (usada pela atualizacao diaria agendada)
        df = ler_laudo(a.laudo)
        destino = os.path.join(a.saida, "laudo_inspecoes.csv")
        os.makedirs(a.saida, exist_ok=True)
        df.to_csv(destino, index=False, encoding="utf-8")
        print(f"{len(df)} linhas -> {destino}")
        return
    if a.comando == "mesclar-base":
        base = json.load(open(a.base, encoding="utf-8")) if a.base and os.path.exists(a.base) else {}
        m = mesclar_base_app(base, json.load(open(a.app, encoding="utf-8")))
        json.dump(m, open(a.base, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"Base: {len(m['docs'])} inspeção(ões), {len(m['cancelamentos'])} cancelamento(s) -> {a.base}")
        return
    out = executar(a.laudo, a.entradas, a.saida, a.app)
    if a.comando == "auditar":
        print(out["auditoria_resumo"].to_string(index=False))
        return
    x = gravar_excel(out, os.path.join(a.saida, "Base_Rodantes.xlsx"))
    print("Gerado:", x)
    print(out["auditoria_resumo"].to_string(index=False))


if __name__ == "__main__":
    main()
