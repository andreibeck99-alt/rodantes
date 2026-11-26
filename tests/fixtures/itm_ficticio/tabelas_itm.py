"""
TABELAS ITM FICTÍCIAS — SOMENTE PARA TESTE.

Este arquivo substitui o `tabelas_itm.py` real da Clealco enquanto ele não está
na pasta do projeto. Os valores abaixo NÃO são as tabelas ITM oficiais.

Formato: TABELAS[modelo][componente] = medidas (mm) em 0%, 10%, ..., 100%.
"""

TABELAS = {
    "CH570": {
        "elo":     [40.0, 39.5, 39.0, 38.5, 38.0, 37.4, 36.8, 36.2, 35.5, 34.8, 34.0],
        "bucha":   [47.0, 46.7, 46.4, 46.0, 45.7, 45.3, 44.9, 44.5, 44.0, 43.5, 43.0],
        "passo":   [171.5, 172.0, 172.5, 173.0, 173.5, 174.0, 174.6, 175.2, 175.8, 176.4, 177.0],
        "rol_inf": [160.0, 158.8, 157.6, 156.4, 155.2, 154.0, 152.6, 151.2, 149.8, 148.0, 146.0],
        "rol_sup": [115.0, 114.0, 113.0, 112.0, 111.0, 110.0, 109.0, 108.0, 107.0, 106.0, 105.0],
        "motriz":  [30.0, 29.2, 28.4, 27.6, 26.8, 26.0, 25.2, 24.4, 23.6, 22.8, 22.0],
        "guia":    [25.0, 24.0, 23.0, 22.0, 21.0, 20.0, 19.0, 18.0, 17.0, 16.0, 15.0],
    },
    "CH950": {
        "elo":     [44.0, 43.4, 42.8, 42.2, 41.6, 41.0, 40.3, 39.6, 38.9, 38.2, 37.5],
        "bucha":   [52.0, 51.6, 51.2, 50.8, 50.4, 50.0, 49.5, 49.0, 48.5, 48.0, 47.5],
        "rol_inf": [180.0, 178.6, 177.2, 175.8, 174.4, 173.0, 171.4, 169.8, 168.2, 166.4, 164.5],
        "rol_sup": [125.0, 124.0, 123.0, 122.0, 121.0, 120.0, 119.0, 118.0, 117.0, 116.0, 115.0],
        "motriz":  [34.0, 33.1, 32.2, 31.3, 30.4, 29.5, 28.6, 27.7, 26.8, 25.9, 25.0],
        "guia":    [28.0, 26.9, 25.8, 24.7, 23.6, 22.5, 21.4, 20.3, 19.2, 18.1, 17.0],
    },
}

PCT_MAX = 150.0


def pct_desgaste(modelo, componente, medida):
    """% de desgaste por interpolação linear; extrapola até 150%; em branco -> None."""
    if medida is None or medida == "":
        return None
    v = float(medida)
    tab = TABELAS.get(modelo, {}).get(componente)
    if not tab:
        return None
    sinal = 1.0 if tab[-1] >= tab[0] else -1.0   # +1: medida cresce com o desgaste
    x = [sinal * t for t in tab]
    m = sinal * v
    if m <= x[0]:
        return 0.0
    for i in range(1, len(x)):
        if m <= x[i]:
            return (i - 1) * 10.0 + 10.0 * (m - x[i - 1]) / (x[i] - x[i - 1])
    pct = 100.0 + 10.0 * (m - x[-1]) / (x[-1] - x[-2])
    return min(pct, PCT_MAX)
