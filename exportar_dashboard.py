#!/usr/bin/env python3
"""Gera os arquivos JSON ({rows, meta}) que alimentam o dashboard de rodantes.
Uso: python exportar_dashboard.py --laudo LAUDO.xlsm [--entradas PASTA] --saida PASTA"""
import argparse, json, os, sys, datetime as dt
import numpy as np
import pandas as pd

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import rodantes_agente as R


def limpo(v):
    if v is None:
        return None
    if isinstance(v, (pd.Timestamp, dt.datetime, dt.date)):
        return None if pd.isna(v) else pd.Timestamp(v).strftime("%Y-%m-%d")
    if isinstance(v, (np.bool_, bool)):
        return bool(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return None if not np.isfinite(v) else float(v)
    return v


def rows(df, arred=None):
    arred = arred or {}
    out = []
    for r in df.to_dict("records"):
        o = {}
        for k, v in r.items():
            v = limpo(v)
            if isinstance(v, float) and k in arred:
                v = round(v, arred[k]) if arred[k] else int(round(v))
            o[k] = v
        out.append(o)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--laudo", required=True)
    ap.add_argument("--entradas", default=None)
    ap.add_argument("--saida", required=True)
    ap.add_argument("--app", default=None)
    a = ap.parse_args()
    out = R.executar(a.laudo, a.entradas, app=a.app)
    ULT = ["ultima_inspecao_data", "ultima_inspecao_horimetro", "ultima_inspecao_inspetor", "ultima_inspecao_origem",
           "ultima_intervencao_data", "ultima_intervencao_horimetro", "ultima_intervencao_tipo",
           "ultima_intervencao_situacao", "ultima_intervencao_obs", "ultima_intervencao_por"]
    os.makedirs(a.saida, exist_ok=True)
    codigo = [{"label": "rodantes_agente.py", "value": open(os.path.join(AQUI, "rodantes_agente.py"), encoding="utf-8").read(), "type": "code", "lang": "python"},
              {"label": "tabelas_itm.py", "value": open(os.path.join(AQUI, "tabelas_itm.py"), encoding="utf-8").read(), "type": "code", "lang": "python"},
              {"label": "exportar_dashboard.py", "value": open(os.path.abspath(__file__), encoding="utf-8").read(), "type": "code", "lang": "python"},
              {"label": "Entrada", "value": os.path.basename(a.laudo) + " – aba 'Alimentação de Info. mediçõ (2)'" + (" + inspeções do app Inspeção de Rodantes" if a.app else "")},
              {"label": "Gerado em", "value": dt.datetime.now().strftime("%d/%m/%Y %H:%M")}]

    def grava(nome, linhas):
        with open(os.path.join(a.saida, nome + ".json"), "w", encoding="utf-8") as f:
            json.dump({"rows": linhas, "meta": codigo}, f, ensure_ascii=False)

    cen, plan = out["cenario"], out["planejamento"]
    fr = plan.merge(cen[["frota", "pct_elo", "pct_bucha", "pct_passo", "pct_rol_inf", "pct_rol_sup", "pct_motriz",
                         "horas_no_ciclo", "ciclo", "obs"]], on="frota", how="left")
    ordem = {"VENCIDO": 0, "CRÍTICO": 1, "ALTO": 2, "MÉDIO": 3, "BAIXO": 4, "SEM PREVISÃO": 5}
    fr["ordem_prioridade"] = fr["prioridade"].map(ordem)
    fr = fr.sort_values(["ordem_prioridade", "horas_restantes"])
    fr["horas_restantes"] = fr["horas_restantes"].clip(lower=None)
    cols = ["frota", "modelo", "unidade", "frente", "fase", "proximo_evento", "prioridade", "ordem_prioridade",
            "horimetro_painel", "data_ultima_inspecao", "horas_no_ciclo", "indice_evento", "componente_governa",
            "pct_elo", "pct_bucha", "pct_passo", "pct_rol_inf", "pct_rol_sup", "pct_motriz",
            "h_planejado_painel", "horas_restantes", "horas_dia", "data_prevista", "base_planejamento", "kit_sugerido", "ciclo",
            "h_meta_painel", "desvio_vs_meta_h"]
    # roda motriz: desgaste atual, tendencia e situacao (aba Planejamento e historico)
    mcols = ["motriz_le", "motriz_ld", "data_inspecao_motriz", "motriz_situacao", "motriz_taxa", "motriz_horas_restantes",
             "motriz_data_prevista", "motriz_h_prev_painel", "motriz_n_pontos", "motriz_recomendacao"]
    mz = out["motriz"]
    fr = fr.merge(mz[["frota"] + mcols], on="frota", how="left") if len(mz) else fr.assign(**{c: None for c in mcols})
    fr["motriz_situacao"] = fr["motriz_situacao"].fillna("SEM MEDIDA")
    cols = cols + mcols + ULT
    fr = fr[cols]
    grava("frotas", rows(fr, {c: 0 for c in cols if c not in ("horas_dia", "motriz_taxa", "motriz_le", "motriz_ld")} | {"horas_dia": 1, "motriz_taxa": 1, "motriz_le": 1, "motriz_ld": 1}))

    vis = out["ultimo_rodante"].copy()
    vcols = ["frota", "modelo", "unidade", "frente", "ciclo", "situacao", "data_troca", "giro_h", "destr_h",
             "horas_giro", "horas_2a_vida", "vida_total", "ant_horas_giro", "ant_vida_total",
             "frente_vida", "unidade_vida", "empresa_vida", "frente_horas_giro", "unidade_horas_giro", "empresa_horas_giro",
             "var_vs_ciclo_ant_%", "var_vs_frente_%", "var_vs_unidade_%", "var_vs_empresa_%"] + ULT
    vis = vis[vcols].rename(columns={"var_vs_ciclo_ant_%": "var_ciclo_ant", "var_vs_frente_%": "var_frente",
                                     "var_vs_unidade_%": "var_unidade", "var_vs_empresa_%": "var_empresa"})
    grava("ultimo_rodante", rows(vis, {c: 0 for c in vis.columns}))

    pad = out["padroes"].copy()
    # media dos ultimos rodantes (ultimo ciclo encerrado de cada frota, validos) por nivel
    u = out["ultimo_rodante"]
    u = u[u["situacao"] == "OK"]
    def ult(nivel, chave, modelo):
        if nivel == "MODELO":
            g = u[u["modelo"] == chave]
        elif nivel == "EMPRESA":
            g = u
        elif nivel == "UNIDADE":
            un, m = chave.split(" | ")
            g = u[(u["unidade"] == un) & (u["modelo"] == m)]
        elif nivel == "FRENTE":
            f, m = chave.split(" | ")
            g = u[(u["frente"] == f) & (u["modelo"] == m)]
        else:
            f, m = chave.split(" | ")
            g = u[(u["frota"] == f) & (u["modelo"] == m)]
        return pd.Series({"ultimos_n": len(g), "ultimos_vida": g["vida_total"].mean(), "ultimos_h_giro": g["horas_giro"].mean()})
    pad = pd.concat([pad, pad.apply(lambda r: ult(r["nivel"], r["chave"], r["modelo"]), axis=1)], axis=1)
    pad["var_ultimos"] = (pad["ultimos_vida"] / pad["media_vida_total"] - 1) * 100
    pad["nivel_ordem"] = pad["nivel"].map({"EMPRESA": 0, "MODELO": 1, "UNIDADE": 2, "FRENTE": 3, "FROTA": 4})
    pad = pad.sort_values(["nivel_ordem", "chave"])
    pad["id"] = pad["nivel"] + ":" + pad["chave"]
    grava("padroes", rows(pad, {c: 0 for c in pad.columns}))

    c = out["ciclos"]
    ce = c[c["completo"]][["ciclo_id", "frota", "modelo", "unidade", "frente", "destr_data", "horas_1a_vida", "horas_2a_vida", "vida_total", "usa_media"]]
    grava("ciclos", rows(ce, {"horas_1a_vida": 0, "horas_2a_vida": 0, "vida_total": 0}))

    aud = out["auditoria"]
    res = out["auditoria_resumo"].copy()
    res.columns.name = None
    grava("auditoria_resumo", rows(res))
    ach = aud[aud["severidade"].isin(["ERRO", "ALERTA"])].copy()
    ach["n"] = range(1, len(ach) + 1)
    grava("auditoria_achados", rows(ach[["n", "processo", "severidade", "frota", "achado"]]))

    d = out["inspecoes"]
    p570 = pad[(pad["nivel"] == "MODELO") & (pad["chave"] == "CH570")].iloc[0]
    p950 = pad[(pad["nivel"] == "MODELO") & (pad["chave"] == "CH950")]
    resumo = dict(
        frotas=int(fr["frota"].nunique()),
        inspecoes=int(len(d)), inspecoes_validas=int(d["h_valido"].sum()),
        ultima_inspecao=d["data"].max().strftime("%Y-%m-%d"), primeira_inspecao=d["data"].min().strftime("%Y-%m-%d"),
        vencidos=int((fr["prioridade"] == "VENCIDO").sum()), criticos=int((fr["prioridade"] == "CRÍTICO").sum()),
        altos=int((fr["prioridade"] == "ALTO").sum()), medios=int((fr["prioridade"] == "MÉDIO").sum()),
        baixos=int((fr["prioridade"] == "BAIXO").sum()),
        eventos_30d=int((fr["horas_restantes"] <= 400).sum()),
        ciclos_encerrados=int((c["status"] == "ENCERRADO").sum()), ciclos_na_media=int(c["usa_media"].sum()),
        ch570_h_giro=int(round(p570["media_h_giro"])), ch570_h_2a_vida=int(round(p570["media_h_2a_vida"])),
        ch570_vida=int(round(p570["media_vida_total"])), ch570_n=int(p570["n_ciclos"]),
        ch950_vida=int(round(p950["media_vida_total"].iloc[0])) if len(p950) else None,
        ch950_n=int(p950["n_ciclos"].iloc[0]) if len(p950) else 0,
        erros_auditoria=int((aud["severidade"] == "ERRO").sum()), alertas_auditoria=int((aud["severidade"] == "ALERTA").sum()),
    )
    grava("resumo", [resumo])

    # ---------------- SAFRA ATUAL (dados e parametros so do periodo da safra)
    sf = out["safra"]
    ps = sf["planejamento"].merge(sf["cenario"][["frota", "pct_elo", "pct_bucha", "pct_passo", "horas_no_ciclo"]], on="frota", how="left")
    ps["ordem_prioridade"] = ps["prioridade"].map(ordem)
    ps = ps.merge(sf["frotas"][["frota", "horas_safra", "horas_dia_safra", "giros_safra", "trocas_safra", "inspecoes_safra"]], on="frota", how="left")
    ps = ps.sort_values(["ordem_prioridade", "horas_restantes"])
    pcols = ["frota", "modelo", "unidade", "frente", "fase", "proximo_evento", "prioridade", "ordem_prioridade", "horimetro_painel",
             "data_ultima_inspecao", "indice_evento", "componente_governa", "pct_elo", "pct_bucha", "pct_passo",
             "h_meta_painel", "desvio_vs_meta_h", "h_planejado_painel", "horas_restantes", "horas_dia", "data_prevista", "base_planejamento",
             "horas_safra", "horas_dia_safra", "inspecoes_safra", "giros_safra", "trocas_safra"] + ULT
    grava("safra_frotas", rows(ps[pcols], {c: 0 for c in pcols if c not in ("horas_dia", "horas_dia_safra")} | {"horas_dia": 1, "horas_dia_safra": 1}))
    tv = sf["trocas"].rename(columns={"var_vs_ciclo_ant_%": "var_ciclo_ant", "var_vs_frente_%": "var_frente",
                                      "var_vs_unidade_%": "var_unidade", "var_vs_empresa_%": "var_empresa"})
    grava("safra_trocas", rows(tv[[c for c in vcols if c in tv.columns] if False else [c for c in vis.columns if c in tv.columns]], {c: 0 for c in vis.columns}))
    pz = sf["padroes"].copy()
    pz["nivel_ordem"] = pz["nivel"].map({"EMPRESA": 0, "MODELO": 1, "UNIDADE": 2, "FRENTE": 3, "FROTA": 4})
    pz = pz.sort_values(["nivel_ordem", "chave"]); pz["id"] = pz["nivel"] + ":" + pz["chave"]
    grava("safra_padroes", rows(pz, {c: 0 for c in pz.columns}))
    rs = sf["resumo"]; pcs = ps["prioridade"].value_counts()
    ms = pz[(pz["nivel"] == "MODELO") & (pz["chave"] == "CH570")]
    sres = dict(safra=rs["safra"], inicio=rs["inicio"].strftime("%Y-%m-%d"), fim=rs["fim"].strftime("%Y-%m-%d"),
                inspecoes=int(rs["inspecoes"]), frotas=int(rs["frotas_inspecionadas"]), giros=int(rs["giros"]), trocas=int(rs["trocas"]),
                ciclos_completos=int(rs["ciclos_completos"]), horas_totais=int(round(rs["horas_totais"])),
                ch570_h_giro=int(round(ms["media_h_giro"].iloc[0])) if len(ms) else None,
                ch570_h_2a_vida=int(round(ms["media_h_2a_vida"].iloc[0])) if len(ms) else None,
                ch570_vida=int(round(ms["media_vida_total"].iloc[0])) if len(ms) else None,
                ch570_n=int(ms["n_ciclos"].iloc[0]) if len(ms) else 0,
                ch570_var_vida=int(round(ms["var_vida_vs_hist"].iloc[0])) if len(ms) else None,
                ch570_hist_vida=int(round(ms["hist_media_vida_total"].iloc[0])) if len(ms) else None,
                vencidos=int(pcs.get("VENCIDO", 0)), criticos=int(pcs.get("CRÍTICO", 0)), altos=int(pcs.get("ALTO", 0)),
                eventos_400h=int((ps["horas_restantes"] <= 400).sum()))
    sres.update(meta_h_giro=int(R.PARAM["meta_h_giro"]), meta_h_2a_vida=int(R.PARAM["meta_h_2a_vida"]))
    grava("safra_resumo", [sres])

    # ---------------- VISAO GERENCIAL
    MG, M2 = R.PARAM["meta_h_giro"], R.PARAM["meta_h_2a_vida"]
    cc = c[c["usa_media"]].copy()
    cc["safra"] = cc["destr_data"].between(rs["inicio"], rs["fim"])
    grp = []
    for escopo, base in (("HISTÓRICO", cc), ("SAFRA", cc[cc["safra"]])):
        for nivel, col in (("EMPRESA", None), ("UNIDADE", "unidade"), ("FRENTE", "frente")):
            gb = [("CLEALCO", base)] if col is None else list(base.groupby(col))
            for chave, g in gb:
                g = g[g["modelo"] == "CH570"] if nivel != "EMPRESA" else g
                if not len(g):
                    continue
                gi = g["horas_1a_vida"].dropna(); g2 = g["horas_2a_vida"].dropna()
                grp.append(dict(id=f"{escopo}:{nivel}:{chave}", escopo=escopo, nivel=nivel, chave=chave, n_ciclos=len(g),
                                media_h_giro=gi.mean(), media_h_2a_vida=g2.mean(), media_vida_total=g["vida_total"].mean(),
                                pct_meta_giro=(gi >= MG).mean() * 100 if len(gi) else None,
                                pct_meta_2a=(g2 >= M2).mean() * 100 if len(g2) else None,
                                gap_giro=gi.mean() - MG, gap_2a=g2.mean() - M2))
    grava("gerencial_grupos", rows(pd.DataFrame(grp), {k: 0 for k in ("media_h_giro", "media_h_2a_vida", "media_vida_total", "pct_meta_giro", "pct_meta_2a", "gap_giro", "gap_2a")}))
    pu = fr.groupby("unidade")["prioridade"].value_counts().unstack(fill_value=0).reset_index()
    for k in ("VENCIDO", "CRÍTICO", "ALTO", "MÉDIO", "BAIXO"):
        if k not in pu: pu[k] = 0
    pu.columns.name = None
    pu = pu.rename(columns={"CRÍTICO": "CRITICO", "MÉDIO": "MEDIO"})
    pu["total"] = pu[["VENCIDO", "CRITICO", "ALTO", "MEDIO", "BAIXO"]].sum(axis=1)
    grava("prioridade_unidade", rows(pu[["unidade", "VENCIDO", "CRITICO", "ALTO", "MEDIO", "BAIXO", "total"]]))
    # agenda: proximas 8 semanas a partir da ultima inspecao
    ref = d["data"].max().normalize(); ini = ref - pd.Timedelta(days=ref.weekday())
    ag = []
    pp = plan.copy()
    for w in range(8):
        w0, w1 = ini + pd.Timedelta(weeks=w), ini + pd.Timedelta(weeks=w + 1)
        x = pp[(pp["data_prevista"] >= w0) & (pp["data_prevista"] < w1) & (pp["horas_restantes"] > 0)]
        ag.append(dict(semana=w0.strftime("%Y-%m-%d"), rotulo=w0.strftime("%d/%m"), giros=int((x["proximo_evento"].str.startswith("GIRO")).sum()),
                       trocas=int((~x["proximo_evento"].str.startswith("GIRO")).sum()), frotas=", ".join(x["frota"])))
    venc = pp[pp["horas_restantes"] <= 0]
    agd = [dict(semana="ATRASADO", rotulo="Vencidos", giros=int(venc["proximo_evento"].str.startswith("GIRO").sum()),
                trocas=int((~venc["proximo_evento"].str.startswith("GIRO")).sum()), frotas=", ".join(venc["frota"]))] + ag
    grava("agenda", rows(pd.DataFrame(agd)))
    # intervencoes registradas pela equipe de rodantes no app (o tipo que vale e o detectado na inspecao)
    grava("intervencoes", rows(out["intervencoes"], {"horimetro_painel": 0}))
    bu = out["buchas"].copy()
    bu["n"] = range(1, len(bu) + 1)
    grava("buchas", rows(bu, {"horas_no_ciclo": 0, "pct_bucha_pior": 0, "pct_elo": 0, "horimetro": 0, "inicio_ciclo_h": 0, "bucha_le": 1, "bucha_ld": 1}))
    emp = [g for g in grp if g["id"] == "HISTÓRICO:EMPRESA:CLEALCO"][0]
    emps = [g for g in grp if g["id"] == "SAFRA:EMPRESA:CLEALCO"]
    ger = dict(meta_h_giro=int(MG), meta_h_2a_vida=int(M2), meta_vida=int(MG + M2),
               frotas=int(fr["frota"].nunique()), vencidos=int((fr["prioridade"] == "VENCIDO").sum()),
               ate_400h=int(((fr["horas_restantes"] > 0) & (fr["horas_restantes"] <= 400)).sum()),
               hist_h_giro=int(round(emp["media_h_giro"])), hist_h_2a=int(round(emp["media_h_2a_vida"])), hist_vida=int(round(emp["media_vida_total"])),
               hist_pct_meta_giro=int(round(emp["pct_meta_giro"])), hist_pct_meta_2a=int(round(emp["pct_meta_2a"])),
               safra=rs["safra"],
               safra_h_giro=int(round(emps[0]["media_h_giro"])) if emps else None, safra_h_2a=int(round(emps[0]["media_h_2a_vida"])) if emps else None,
               safra_pct_meta_giro=int(round(emps[0]["pct_meta_giro"])) if emps else None, safra_pct_meta_2a=int(round(emps[0]["pct_meta_2a"])) if emps else None,
               safra_gap_giro=int(round(emps[0]["gap_giro"])) if emps else None, safra_gap_2a=int(round(emps[0]["gap_2a"])) if emps else None,
               buchas=int(len(bu)), buchas_safra=int((bu["data"] >= rs["inicio"]).sum()) if len(bu) else 0,
               ultima_inspecao=d["data"].max().strftime("%Y-%m-%d"))
    grava("gerencial", [ger])
    # ultimas inspecoes (laudo + app), uma linha por inspecao, para a aba Inspecoes
    di = out["inspecoes"].copy()
    di = di[di["data"].notna()].sort_values(["data", "frota"], ascending=[False, True])
    ins = di["inspetor"].fillna("").astype(str).str.strip().str.upper().str.replace(r"\s+", " ", regex=True)
    ins = ins.where(~ins.isin(["", "NAN", "NONE", "S/INFO", "-"]), "NÃO INFORMADO")
    obs = di["obs_corrente"].fillna("").astype(str).str.strip()
    insp = pd.DataFrame({
        "id": di["id_insp"], "data": di["data"], "frota": di["frota"], "modelo": di["modelo"], "unidade": di["unidade"],
        "frente": di["frente_curta"], "inspetor": ins, "horimetro": di["horimetro_painel"],
        "horimetro_valido": di["h_valido"].map(lambda v: "SIM" if v else "NÃO"), "girada": di["girada"].fillna("—"),
        "elo_mm": di["elo"], "bucha_mm": di["bucha"], "passo_mm": di["passo"],
        "pct_elo": di["pct_elo"], "pct_bucha": di["pct_bucha"], "pct_passo": di["pct_passo"],
        "rol_inf_mm": di["rol_inf_min"], "rol_sup_mm": di["rol_sup_min"], "motriz_mm": di["motriz_min"],
        "pct_rol_inf": di["pct_rol_inf"], "pct_rol_sup": di["pct_rol_sup"], "pct_motriz": di["pct_motriz"],
        "elevador_le": pd.to_numeric(di["elevador_le"], errors="coerce") if "elevador_le" in di else None,
        "elevador_ld": pd.to_numeric(di["elevador_ld"], errors="coerce") if "elevador_ld" in di else None,
        "obs_elevador": (di["obs_elevador"].fillna("").astype(str).str.strip().where(lambda x: ~x.str.upper().isin(["NAN", "NONE", "S/INFO"]), "").str[:160]) if "obs_elevador" in di else "",
        "origem": di["origem"].fillna("LAUDO") if "origem" in di else "LAUDO",
        "obs": obs.where(~obs.str.upper().isin(["NAN", "NONE", "S/INFO"]), "").str[:160]})
    grava("inspecoes", rows(insp, {"horimetro": 0, "elo_mm": 2, "bucha_mm": 2, "passo_mm": 1, "pct_elo": 0, "pct_bucha": 0, "pct_passo": 0, "pct_rol_inf": 0, "pct_rol_sup": 0, "pct_motriz": 0, "rol_inf_mm": 0, "rol_sup_mm": 0, "motriz_mm": 0, "elevador_le": 2, "elevador_ld": 2}))

    # cadastro de frotas do app de inspecao (gravado em cadastro/frotas do banco do app)
    ce = cen.set_index("frota")
    cad = []
    for _, r in plan.iterrows():
        c = ce.loc[r["frota"]]
        cad.append(dict(frota=str(r["frota"]), modelo=r["modelo"], unidade=r["unidade"], frente=r["frente"],
                        fase="2" if str(r["fase"]).startswith("2") else "1",
                        horimetro=int(round(r["horimetro_painel"])) if pd.notna(r["horimetro_painel"]) else None,
                        data=pd.Timestamp(r["data_ultima_inspecao"]).strftime("%Y-%m-%d"), prioridade=r["prioridade"],
                        horas_restantes=int(round(r["horas_restantes"])) if pd.notna(r["horas_restantes"]) else None,
                        girada=c["girada"] if isinstance(c["girada"], str) else None))
    cad.sort(key=lambda x: (x["unidade"], x["frota"]))
    with open(os.path.join(a.saida, "cadastro_app.json"), "w", encoding="utf-8") as f:
        json.dump({"frotas": cad, "frentes": sorted({x["frente"] for x in cad}), "atualizado_em": dt.datetime.now().isoformat(timespec="seconds")}, f, ensure_ascii=False)
    print(json.dumps(ger, ensure_ascii=False))
    print(json.dumps(sres, ensure_ascii=False))
    print(json.dumps(resumo, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
