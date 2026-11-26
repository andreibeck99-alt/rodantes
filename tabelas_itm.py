"""Tabelas de desgaste ITM (Italtractor / Titan) para material rodante John Deere.

Fonte: "Tabela de desgaste Material Rodante - Colhedora JD CH570/CH670" (ITM, jul/2014)
       "Tabela de desgaste Material Rodante - Colhedora JD CH950" (ITM, Rev.1 19/11/2020)
Valores em mm para 0%,10%,...,100% de desgaste.
"""

PCTS = [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100]

TABELAS = {
    "CH570": {
        # componente: (descricao da medida, instrumento, valores 0..100%)
        "ELO": ("Altura de elo - medida A (elo 98 mm)", "ultrassom/paquimetro",
                [98.0, 97.1, 96.2, 95.0, 93.9, 92.8, 91.7, 90.5, 89.7, 88.6, 86.5]),
        "BUCHA": ("Bucha - medida B (ultrassom)", "ultrassom",
                  [13.0, 12.2, 11.2, 9.6, 8.8, 8.2, 7.4, 6.8, 5.4, 4.9, 4.5]),
        "PASSO": ("Alongamento de passo 4 elos - medida P", "trena",
                  [684.2, 685.5, 687.0, 688.5, 690.1, 691.8, 693.5, 695.5, 697.5, 699.7, 702.0]),
        "ROLETE_INF": ("Rolete inferior duplo rolamentado 200 mm - medida A", "compasso",
                       [200.0, 197.7, 195.3, 192.9, 190.6, 188.2, 185.8, 183.3, 180.9, 178.5, 176.0]),
        "ROLETE_SUP": ("Rolete superior - medida A", "compasso",
                       [150.0, 149.2, 148.2, 147.1, 145.9, 144.7, 143.4, 141.9, 140.4, 138.7, 137.0]),
        "MOTRIZ": ("Roda motriz - medida A", "trena",
                   [187.0, 186.2, 184.9, 183.7, 182.3, 180.5, 179.1, 177.3, 175.9, 174.6, 173.5]),
        "RODA_GUIA": ("Roda guia - medidor de profundidade", "profundidade",
                      [23.0, 23.7, 24.4, 25.2, 26.0, 26.8, 27.7, 28.7, 29.8, 30.8, 32.0]),
    },
    "CH950": {
        "ELO": ("Altura de elo - medida A", "ultrassom/paquimetro",
                [132.0, 131.2, 130.2, 129.2, 128.1, 127.0, 125.8, 124.5, 123.2, 121.8, 120.4]),
        "BUCHA": ("Bucha - medida B (ultrassom)", "ultrassom",
                  [13.7, 13.2, 12.7, 12.2, 11.7, 11.2, 10.6, 9.2, 7.6, 5.8, 4.1]),
        # CH950: a tabela ITM nao traz alongamento de passo -> sem tabela (auditor sinaliza)
        "ROLETE_INF": ("Rolete inferior duplo/simples 227 mm - medida A", "compasso",
                       [227.0, 224.1, 221.1, 218.1, 214.9, 211.8, 208.5, 205.2, 201.7, 198.2, 194.6]),
        "ROLETE_SUP": ("Rolete superior - medida A", "compasso",
                       [187.5, 184.8, 182.1, 179.4, 176.5, 173.6, 170.6, 167.5, 164.3, 160.6, 155.1]),
        "MOTRIZ": ("Roda motriz - medida A", "trena",
                   [222.5, 220.9, 219.2, 217.4, 215.3, 213.2, 211.3, 209.4, 207.3, 205.2, 203.0]),
        "RODA_GUIA": ("Roda guia - medidor de profundidade", "profundidade",
                      [22.0, 22.7, 23.4, 24.1, 24.9, 25.6, 26.4, 27.3, 28.1, 29.1, 30.0]),
    },
}

# Recomendacao ITM para giro de pino e bucha (CH570/CH670, valida para aplicacao cana):
#   elo 50% | passo 70-75% | bucha no maximo 100%
LIMITE_GIRO = {"ELO": 50.0, "PASSO": 70.0, "BUCHA": 100.0}
# Destruicao (fim da 2a vida): componente da corrente atinge 100%
LIMITE_DESTRUICAO = {"ELO": 100.0, "PASSO": 100.0, "BUCHA": 100.0}

MODELO_MAP = {"JD CH570": "CH570", "CH570": "CH570", "CH 570": "CH570", "CH670": "CH570",
              "CH 950": "CH950", "CH950": "CH950", "JD CH950": "CH950",
              "JD 3522": "CH570"}  # 3522 fora do escopo: usa tabela CH570 (auditor sinaliza)


def pct_desgaste(modelo, componente, valor):
    """Converte medida (mm) em % de desgaste por interpolacao linear na tabela ITM.
    Retorna None se nao houver tabela/valor. Permite extrapolar ate 150%."""
    if valor is None:
        return None
    try:
        v = float(valor)
    except (TypeError, ValueError):
        return None
    if v != v:  # NaN (S/INFO, ultrassom com defeito)
        return None
    t = TABELAS.get(modelo, {}).get(componente)
    if not t:
        return None
    vals = t[2]
    crescente = vals[-1] > vals[0]
    xs = vals if crescente else [-x for x in vals]
    x = v if crescente else -v
    if x <= xs[0]:
        return 0.0
    for i in range(1, len(xs)):
        if x <= xs[i]:
            return PCTS[i - 1] + (x - xs[i - 1]) / (xs[i] - xs[i - 1]) * 10.0
    # alem de 100%: extrapola com a ultima inclinacao
    slope = 10.0 / (xs[-1] - xs[-2])
    return min(150.0, 100.0 + (x - xs[-1]) * slope)
