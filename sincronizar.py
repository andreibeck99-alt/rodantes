#!/usr/bin/env python3
"""
sincronizar.py — leva as inspeções do PWA para o dashboard.

Passos:
  1. baixa do backend inspeções, cancelamentos e autorizados e grava leitura.json;
  2. rodantes_agente.py mesclar-base   (só acrescenta: confere que nada da base sumiu);
  3. rodantes_agente.py atualizar;
  4. exportar_dashboard.py              (confere os datasets gerados);
  5. marca no backend: PROCESSADO nas inspeções usadas e sync OK nos cancelamentos aplicados;
  6. publica o cadastro de frotas a partir de saida/Base_Rodantes.xlsx (aba Planejamento);
  7. grava dash/LEIAME_ATUALIZACAO.txt com o que mudou.

Uso:
  python sincronizar.py --config config.ini
  python sincronizar.py --config config.ini --laudo "C:/laudos/LAUDO.xlsm" --entradas "C:/entradas"
  python sincronizar.py --config config.ini --seco      (não grava nada no backend)

O token do agente NUNCA vai no código: use a variável de ambiente indicada em
[backend] token_env (padrão RODANTES_TOKEN_AGENTE) ou um arquivo em [backend] token_arquivo.
"""
from __future__ import annotations

import argparse
import configparser
import json
import logging
import os
import re
import ssl
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG = logging.getLogger("sincronizar")
DATASETS = ["frotas", "ultimo_rodante", "padroes", "ciclos", "auditoria_resumo", "auditoria_achados", "resumo",
            "safra_frotas", "safra_trocas", "safra_padroes", "safra_resumo", "gerencial", "gerencial_grupos",
            "prioridade_unidade", "agenda", "buchas", "intervencoes"]
COLUNAS_PLANEJAMENTO = {
    "frota": ["frota", "equipamento", "colhedora", "frota_n"],
    "modelo": ["modelo"],
    "unidade": ["unidade", "usina"],
    "frente": ["frente", "frente_atual"],
    # horimetro_painel = o que o inspetor lê no equipamento (o agente guarda em horimetro_atual o acumulado
    # corrigido após zeramento). O PWA compara com o valor digitado, por isso o painel vem primeiro.
    "ult_horimetro": ["horimetro_painel", "ultimo_horimetro", "ult_horimetro", "horimetro_ultima_inspecao", "horimetro_atual", "horimetro"],
    "ult_data": ["data_ultima_inspecao", "ultima_data", "ult_data", "ultima_inspecao", "data"],
    "fase": ["fase", "vida", "fase_atual"],
    "prioridade": ["prioridade", "prior", "ordem_prioridade"],
}


class ErroSync(Exception):
    pass


# ======================================================================= backend
class Backend:
    """Interface única: exportar, marcar, baixar_cadastro, publicar_cadastro."""

    def __init__(self, endpoint: str, token: str, tempo: int = 120):
        self.endpoint = endpoint.rstrip("/") if endpoint else endpoint
        self.token = token
        self.tempo = tempo
        self.ctx = ssl.create_default_context()

    def _req(self, url, metodo="GET", corpo=None, cab=None):
        dados = None if corpo is None else json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=dados, method=metodo, headers=cab or {})
        try:
            with urllib.request.urlopen(req, timeout=self.tempo, context=self.ctx if url.startswith("https") else None) as r:
                txt = r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", "replace")
            try:
                msg = json.loads(txt).get("erro") or txt
            except ValueError:
                msg = txt[:300]
            raise ErroSync(f"backend respondeu HTTP {e.code}: {msg}") from None
        except urllib.error.URLError as e:
            raise ErroSync(f"sem conexão com o backend: {e.reason}") from None
        try:
            resp = json.loads(txt)
        except ValueError:
            raise ErroSync(f"resposta inválida do backend: {txt[:200]}") from None
        if isinstance(resp, dict) and resp.get("ok") is False:
            raise ErroSync(f"backend recusou: {resp.get('erro')}")
        return resp


class BackendApi(Backend):
    def _cab(self):
        return {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}

    def exportar(self):
        return self._req(self.endpoint + "/api/exportar", cab=self._cab())

    def marcar(self, processados, cancelamentos_ok):
        return self._req(self.endpoint + "/api/marcar", "POST", {"processados": processados, "cancelamentos_ok": cancelamentos_ok}, self._cab())

    def baixar_cadastro(self):
        return self._req(self.endpoint + "/api/cadastro", cab=self._cab())

    def publicar_cadastro(self, frotas):
        return self._req(self.endpoint + "/api/frotas", "POST", {"frotas": frotas}, self._cab())


class BackendAppsScript(Backend):
    def _post(self, op, corpo=None):
        c = {"op": op, "token": self.token, **(corpo or {})}
        return self._req(self.endpoint, "POST", c, {"Content-Type": "text/plain;charset=utf-8"})

    def exportar(self):
        return self._post("exportar")

    def marcar(self, processados, cancelamentos_ok):
        return self._post("marcar", {"processados": processados, "cancelamentos_ok": cancelamentos_ok})

    def baixar_cadastro(self):
        return self._post("cadastro")

    def publicar_cadastro(self, frotas):
        return self._post("publicar_cadastro", {"frotas": frotas})


def criar_backend(tipo, endpoint, token):
    if not endpoint:
        raise ErroSync("endpoint do backend não configurado ([backend] endpoint)")
    if not token:
        raise ErroSync("token do agente não encontrado (variável de ambiente ou token_arquivo)")
    return (BackendApi if tipo == "api" else BackendAppsScript)(endpoint, token)


# ======================================================================= utilidades
def agora_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def norm(txt) -> str:
    s = unicodedata.normalize("NFKD", str(txt or "")).encode("ascii", "ignore").decode().lower().strip()
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def ids_em(obj, chave="id") -> set:
    """Todos os valores de campos `id` em qualquer profundidade (independe do formato da base)."""
    achados, pilha = set(), [obj]
    while pilha:
        o = pilha.pop()
        if isinstance(o, dict):
            for k, v in o.items():
                if k == chave and isinstance(v, (str, int)):
                    achados.add(str(v))
                elif isinstance(v, (dict, list)):
                    pilha.append(v)
        elif isinstance(o, list):
            pilha.extend(o)
    return achados


def ler_json(p: Path, padrao=None):
    if not p.exists():
        return padrao
    return json.loads(p.read_text(encoding="utf-8"))


def gravar_json(p: Path, dados):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def rodar(cmd, cwd, nome):
    LOG.info("executando %s: %s", nome, " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd))
    r = subprocess.run([str(c) for c in cmd], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace")
    for linha in (r.stdout or "").splitlines()[-40:]:
        LOG.info("  [%s] %s", nome, linha)
    for linha in (r.stderr or "").splitlines()[-40:]:
        LOG.warning("  [%s] %s", nome, linha)
    if r.returncode != 0:
        raise ErroSync(f"{nome} terminou com código {r.returncode}")


def data_iso(v):
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    s = str(v).strip()
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    return m.group(1) if m else s


def numero(v):
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(" ", "")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def fase_norm(v):
    s = norm(v)
    if s.startswith("2") or "girad" in s or "segunda" in s:
        return "2"
    return "1"


def texto(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


# ======================================================================= planejamento
def ler_planejamento(xlsx: Path, aba: str, mapa_cfg: dict) -> list[dict]:
    try:
        import openpyxl
    except ImportError:
        raise ErroSync("instale openpyxl: pip install openpyxl") from None
    if not xlsx.exists():
        raise ErroSync(f"não achei {xlsx}")
    wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    nomes = {norm(n): n for n in wb.sheetnames}
    if norm(aba) not in nomes:
        raise ErroSync(f"aba '{aba}' não existe em {xlsx.name} (abas: {', '.join(wb.sheetnames)})")
    ws = wb[nomes[norm(aba)]]
    linhas = list(ws.iter_rows(values_only=True))
    wb.close()
    cands = {k: [norm(mapa_cfg[k])] if mapa_cfg.get(k) else v for k, v in COLUNAS_PLANEJAMENTO.items()}
    for i, linha in enumerate(linhas[:15]):
        cab = [norm(c) for c in linha]
        if any(c in cab for c in cands["frota"]):
            break
    else:
        raise ErroSync(f"não achei a coluna de frota na aba {aba}")
    idx = {}
    for campo, nomes_col in cands.items():
        for n in nomes_col:
            if n in cab:
                idx[campo] = cab.index(n)
                break
    LOG.info("Planejamento: colunas reconhecidas %s", {k: linha[v] for k, v in idx.items()})
    out = []
    for l in linhas[i + 1:]:
        if not l or idx["frota"] >= len(l) or l[idx["frota"]] in (None, ""):
            continue
        g = lambda c: l[idx[c]] if c in idx and idx[c] < len(l) else None
        out.append({
            "frota": texto(g("frota")), "modelo": texto(g("modelo")) or None, "unidade": texto(g("unidade")) or None,
            "frente": texto(g("frente")) or None, "ult_horimetro": numero(g("ult_horimetro")),
            "ult_data": data_iso(g("ult_data")), "fase": fase_norm(g("fase")) if "fase" in idx else None,
            "prioridade": texto(g("prioridade")) or None,
        })
    return out


def intervencoes_aplicadas(xlsx: Path) -> set:
    """Ids das intervenções do app que o agente aplicou (coluna `os` da aba BD_Eventos traz "APP:<id>")."""
    try:
        import openpyxl
        wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    except Exception:
        return set()
    try:
        if "BD_Eventos" not in wb.sheetnames:
            return set()
        linhas = wb["BD_Eventos"].iter_rows(values_only=True)
        cab = [str(c or "") for c in next(linhas, [])]
        if "os" not in cab:
            return set()
        i, ids = cab.index("os"), set()
        for l in linhas:
            for parte in str(l[i] or "").split("|"):
                parte = parte.strip()
                if parte.startswith("APP:"):
                    ids.add(parte[4:])
        return ids
    finally:
        wb.close()


def mesclar_cadastro(atual: list[dict], plano: list[dict]) -> list[dict]:
    """Planejamento manda; o que ele não tem (ex.: frente) vem do cadastro atual. Frotas fora do plano continuam."""
    por = {str(f["frota"]): dict(f) for f in atual}
    for p in plano:
        f = por.setdefault(p["frota"], {"frota": p["frota"]})
        for k, v in p.items():
            if v not in (None, ""):
                f[k] = v
        f.setdefault("fase", "1")
    return sorted(por.values(), key=lambda f: (str(f.get("unidade") or ""), str(f["frota"])))


# ======================================================================= configuração
def carregar_config(args) -> dict:
    cp = configparser.ConfigParser(interpolation=None)
    base_dir = Path.cwd()
    if args.config:
        p = Path(args.config)
        if not p.exists():
            raise ErroSync(f"config não encontrado: {p}")
        cp.read(p, encoding="utf-8")
        base_dir = p.resolve().parent
    g = lambda s, k, d=None: cp.get(s, k, fallback=d) if cp.has_section(s) else d

    def caminho(v, rel=base_dir):
        if v in (None, ""):
            return None
        p = Path(os.path.expandvars(os.path.expanduser(str(v))))
        return p if p.is_absolute() else (rel / p).resolve()

    agente = caminho(args.agente_dir or g("agente", "pasta", "."))
    c = {
        "backend": args.backend or g("backend", "tipo", "apps_script"),
        "endpoint": args.endpoint or g("backend", "endpoint", ""),
        "token_env": g("backend", "token_env", "RODANTES_TOKEN_AGENTE"),
        "token_arquivo": caminho(g("backend", "token_arquivo")),
        "agente": agente,
        "python": args.python or g("agente", "python", sys.executable),
        "base": caminho(args.base or g("agente", "base", "base_inspecoes_app.json"), agente),
        "leitura": caminho(args.leitura or g("agente", "leitura", "leitura.json"), agente),
        "laudo": caminho(args.laudo or g("entradas", "laudo")),
        "entradas": caminho(args.entradas or g("entradas", "entradas")),
        "saida": caminho(args.saida or g("entradas", "saida", "saida"), agente),
        "dash": caminho(args.dash or g("entradas", "dash", "dash"), agente),
        "aba": g("planejamento", "aba", "Planejamento"),
        "mapa": {k: g("planejamento", f"col_{k}") for k in COLUNAS_PLANEJAMENTO},
        "log": caminho(args.log or g("log", "arquivo", "logs/sincronizar.log")),
        "seco": args.seco,
    }
    tk = os.environ.get(c["token_env"] or "", "")
    if not tk and c["token_arquivo"] and c["token_arquivo"].exists():
        tk = c["token_arquivo"].read_text(encoding="utf-8-sig").strip()   # utf-8-sig: aceita o BOM do Bloco de Notas
    c["token"] = tk
    for k in ("laudo", "entradas"):
        if not c[k]:
            raise ErroSync(f"falta --{k} (ou [entradas] {k} no config.ini)")
    return c


def configurar_log(arquivo: Path | None, verboso: bool):
    LOG.setLevel(logging.DEBUG if verboso else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    LOG.handlers.clear()
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(fmt)
    LOG.addHandler(h)
    if arquivo:
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(arquivo, maxBytes=2_000_000, backupCount=5, encoding="utf-8")
        fh.setFormatter(fmt)
        LOG.addHandler(fh)


# ======================================================================= fluxo
def executar(c: dict) -> dict:
    ag = c["agente"]
    script_agente = ag / "rodantes_agente.py"
    script_dash = ag / "exportar_dashboard.py"
    for s in (script_agente, script_dash):
        if not s.exists():
            raise ErroSync(f"não achei {s}")
    be = criar_backend(c["backend"], c["endpoint"], c["token"])
    resumo = {"inicio": agora_iso()}

    # 1. leitura.json
    LOG.info("1/7 baixando inspeções do backend (%s)", c["backend"])
    leitura = be.exportar()
    for k in ("autorizados", "docs", "cancelamentos"):
        if k not in leitura:
            raise ErroSync(f"exportação do backend sem o campo '{k}'")
    leitura = {"autorizados": leitura["autorizados"], "docs": leitura["docs"], "cancelamentos": leitura["cancelamentos"],
               # lançamentos de giro/destruição feitos no app (backend antigo sem eventos: lista vazia)
               "eventos": leitura.get("eventos") or []}
    gravar_json(c["leitura"], leitura)
    LOG.info("   %d inspeções, %d eventos de giro/destruição, %d cancelamentos, %d autorizados -> %s", len(leitura["docs"]),
             len(leitura["eventos"]), len(leitura["cancelamentos"]), len(leitura["autorizados"]), c["leitura"])

    # 2. mescla (só acrescenta)
    LOG.info("2/7 mesclando na base %s", c["base"])
    ids_antes = ids_em(ler_json(c["base"], {}))
    rodar([c["python"], script_agente, "mesclar-base", "--base", c["base"], "--app", c["leitura"]], ag, "mesclar-base")
    base_depois = ler_json(c["base"], None)
    if base_depois is None:
        raise ErroSync(f"mesclar-base não gerou {c['base']}")
    ids_depois = ids_em(base_depois)
    sumiram = ids_antes - ids_depois
    if sumiram:
        raise ErroSync(f"a mescla removeu {len(sumiram)} registro(s) da base (ex.: {sorted(sumiram)[:3]}); nada foi marcado")

    # 3. atualizar
    LOG.info("3/7 atualizando planejamento")
    rodar([c["python"], script_agente, "atualizar", "--laudo", c["laudo"], "--entradas", c["entradas"],
           "--saida", c["saida"], "--app", c["base"]], ag, "atualizar")

    # 4. dashboard
    LOG.info("4/7 exportando dashboard para %s", c["dash"])
    rodar([c["python"], script_dash, "--laudo", c["laudo"], "--entradas", c["entradas"], "--saida", c["dash"],
           "--app", c["base"]], ag, "exportar_dashboard")
    gerados = {p.stem for p in Path(c["dash"]).glob("*.json")} if Path(c["dash"]).exists() else set()
    faltam = [d for d in DATASETS if d not in gerados]
    if faltam:
        LOG.warning("   datasets não encontrados em %s: %s", c["dash"], ", ".join(faltam))
    resumo["datasets_faltando"] = faltam

    # 5. marcar
    canc = leitura["cancelamentos"]
    ids_cancelados = {str(v.get("id")) for v in canc.values()}
    novas = [d for d in leitura["docs"]
             if str(d["data"].get("status")) != "PROCESSADO" and str(d["id"]) not in ids_cancelados]
    usadas = [d for d in novas if str(d["id"]) in ids_depois]
    nao_mescladas = [d["id"] for d in novas if str(d["id"]) not in ids_depois]
    if nao_mescladas:
        LOG.warning("   %d inspeção(ões) não entraram na base e ficam PENDENTE: %s", len(nao_mescladas), nao_mescladas[:10])
    ev_novos = [e for e in leitura["eventos"]
                if str(e["data"].get("status")) != "PROCESSADO" and str(e["id"]) not in ids_cancelados]
    # intervenção do app conta como processada quando o agente a aplicou (confirmada pela inspeção ou valendo sozinha)
    aplicadas = intervencoes_aplicadas(Path(c["saida"]) / "Base_Rodantes.xlsx")
    ev_usados = [e for e in ev_novos if str(e["id"]) in ids_depois and str(e["id"]) in aplicadas]
    ev_aguardando = [e for e in ev_novos if str(e["id"]) in ids_depois and str(e["id"]) not in aplicadas]
    nao_mescladas += [e["id"] for e in ev_novos if str(e["id"]) not in ids_depois]
    canc_aplicar = [k for k, v in canc.items() if v.get("sync") != "OK"]
    quando = agora_iso()
    LOG.info("5/7 marcando %d inspeção(ões) e %d evento(s) PROCESSADO e %d cancelamento(s) OK",
             len(usadas), len(ev_usados), len(canc_aplicar))
    if not c["seco"] and (usadas or ev_usados or canc_aplicar):
        be.marcar([{"id": d["id"], "processado_em": quando} for d in usadas + ev_usados], canc_aplicar)

    # 6. cadastro de frotas
    LOG.info("6/7 publicando cadastro de frotas a partir de %s (aba %s)", Path(c["saida"]) / "Base_Rodantes.xlsx", c["aba"])
    atual = be.baixar_cadastro().get("frotas") or []
    plano = ler_planejamento(Path(c["saida"]) / "Base_Rodantes.xlsx", c["aba"], c["mapa"])
    novo = mesclar_cadastro(atual, plano)
    if not c["seco"]:
        be.publicar_cadastro(novo)
    ant = {str(f["frota"]): f for f in atual}
    mudou_prior = [(f["frota"], (ant.get(str(f["frota"])) or {}).get("prioridade"), f.get("prioridade"))
                   for f in novo if str((ant.get(str(f["frota"])) or {}).get("prioridade") or "") != str(f.get("prioridade") or "")]
    mudou_fase = [(f["frota"], (ant.get(str(f["frota"])) or {}).get("fase"), f.get("fase"))
                  for f in novo if str(f["frota"]) in ant and str(ant[str(f["frota"])].get("fase") or "") != str(f.get("fase") or "")]

    # 7. LEIAME
    LOG.info("7/7 gravando LEIAME_ATUALIZACAO.txt")
    resumo.update({"novas": usadas, "eventos": ev_usados, "eventos_aguardando": ev_aguardando, "fases": mudou_fase,
                   "canceladas": [canc[k] for k in canc_aplicar], "prioridades": mudou_prior,
                   "frotas": len(novo), "fim": agora_iso(), "nao_mescladas": nao_mescladas})
    gravar_leiame(Path(c["dash"]) / "LEIAME_ATUALIZACAO.txt", resumo, c)
    LOG.info("concluído: %d nova(s), %d evento(s), %d cancelada(s), %d mudança(s) de prioridade, %d de fase",
             len(usadas), len(ev_usados), len(canc_aplicar), len(mudou_prior), len(mudou_fase))
    return resumo


def gravar_leiame(p: Path, r: dict, c: dict):
    def dbr(d):
        return f"{d[8:10]}/{d[5:7]}/{d[0:4]}" if d and len(d) >= 10 else (d or "")

    def hfmt(h):
        return "—" if h is None else f"{h:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")

    L = [
        "ATUALIZAÇÃO DO DASHBOARD – INSPEÇÃO DE RODANTES",
        f"Gerado em: {datetime.now().strftime('%d/%m/%Y %H:%M')}" + ("  (MODO SECO: nada gravado no backend)" if c["seco"] else ""),
        f"Laudo: {c['laudo']}",
        f"Entradas: {c['entradas']}",
        "",
        f"INSPEÇÕES NOVAS ({len(r['novas'])})",
    ]
    L += [f"  - Frota {d['data'].get('frota')} | {dbr(d['data'].get('data'))} | {hfmt(d['data'].get('horimetro'))} h | "
          f"índice prévio {d['data'].get('indice_previa', '—')} | {d['data'].get('inspetor', '')} ({d['autor']}) | id {d['id']}"
          for d in r["novas"]] or ["  (nenhuma)"]
    def linha_iv(e):
        t = {"GIRO": "giro", "DESTRUICAO": "destruição"}.get(e["data"].get("tipo") or "", "tipo não informado")
        return (f"  - Frota {e['data'].get('frota')} | {dbr(e['data'].get('data'))} | {hfmt(e['data'].get('horimetro'))} h | "
                f"informado: {t} | por {e['autor']}" + (f" | obs: {e['data'].get('obs')}" if e["data"].get("obs") else "") + f" | id {e['id']}")
    L += ["", f"INTERVENÇÕES DO APP APLICADAS – confirmadas pela inspeção ou valendo pelo lançamento ({len(r.get('eventos', []))})"]
    L += [linha_iv(e) for e in r.get("eventos", [])] or ["  (nenhuma)"]
    L += ["", f"INTERVENÇÕES DO APP NÃO APLICADAS – sem data/horímetro ou frota sem inspeções ({len(r.get('eventos_aguardando', []))})"]
    L += [linha_iv(e) for e in r.get("eventos_aguardando", [])] or ["  (nenhuma)"]
    L += ["", f"INSPEÇÕES CANCELADAS APLICADAS ({len(r['canceladas'])})"]
    L += [f"  - Frota {x.get('frota')} | {dbr(x.get('data'))} | {hfmt(x.get('horimetro'))} h | "
          f"{'saiu do dashboard' if x.get('estava_no_dashboard') else 'não chegou ao dashboard'} | "
          f"por {x.get('cancelado_por')} em {str(x.get('cancelado_em', ''))[:16]} | motivo: {x.get('motivo_cancelamento')}"
          for x in r["canceladas"]] or ["  (nenhuma)"]
    nome_fase = {"1": "1ª vida", "2": "2ª vida (girada)"}
    L += ["", f"FROTAS COM MUDANÇA DE FASE ({len(r.get('fases', []))})"]
    L += [f"  - Frota {f}: {nome_fase.get(str(a), a or '—')} -> {nome_fase.get(str(n), n or '—')}" for f, a, n in r.get("fases", [])] or ["  (nenhuma)"]
    L += ["", f"FROTAS COM MUDANÇA DE PRIORIDADE ({len(r['prioridades'])})"]
    L += [f"  - Frota {f}: {a or '—'} -> {n or '—'}" for f, a, n in r["prioridades"]] or ["  (nenhuma)"]
    if r.get("nao_mescladas"):
        L += ["", "ATENÇÃO: inspeções que não entraram na base (continuam PENDENTE):"] + [f"  - {i}" for i in r["nao_mescladas"]]
    if r.get("datasets_faltando"):
        L += ["", "ATENÇÃO: datasets não gerados: " + ", ".join(r["datasets_faltando"])]
    L += ["", f"Cadastro publicado para os aparelhos: {r['frotas']} frotas."]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(L) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="arquivo .ini (veja config.ini.exemplo)")
    ap.add_argument("--laudo")
    ap.add_argument("--entradas")
    ap.add_argument("--saida", help="pasta de saída do agente (padrão: saida)")
    ap.add_argument("--dash", help="pasta dos JSON do dashboard (padrão: dash)")
    ap.add_argument("--agente-dir", help="pasta com rodantes_agente.py e exportar_dashboard.py")
    ap.add_argument("--python", help="executável Python do agente")
    ap.add_argument("--base", help="base oficial (padrão: base_inspecoes_app.json)")
    ap.add_argument("--leitura", help="arquivo intermediário (padrão: leitura.json)")
    ap.add_argument("--backend", choices=["apps_script", "api"])
    ap.add_argument("--endpoint")
    ap.add_argument("--log", help="arquivo de log")
    ap.add_argument("--seco", action="store_true", help="roda tudo, mas não grava no backend")
    ap.add_argument("-v", "--verboso", action="store_true")
    a = ap.parse_args(argv)
    try:
        c = carregar_config(a)
    except ErroSync as e:
        configurar_log(None, a.verboso)
        LOG.error("%s", e)
        return 2
    configurar_log(c["log"], a.verboso)
    try:
        executar(c)
        return 0
    except ErroSync as e:
        LOG.error("FALHOU: %s", e)
        return 1
    except Exception:
        LOG.exception("erro inesperado")
        return 3


if __name__ == "__main__":
    sys.exit(main())
