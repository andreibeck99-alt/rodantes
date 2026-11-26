#!/usr/bin/env python3
"""Gera os ícones PNG do PWA (fundo amarelo #FFC000 com a letra R) sem dependências externas.

Uso: python tools/gerar_icones.py
Saída: app/icons/icon-192.png, icon-512.png, icon-maskable-512.png, apple-touch-icon.png (180)
"""
import struct
import zlib
from pathlib import Path

AMARELO = (0xFF, 0xC0, 0x00)
PRETO = (0x26, 0x26, 0x26)
DESTINO = Path(__file__).resolve().parent.parent / "app" / "icons"


def dentro_R(x, y):
    """Letra R em coordenadas normalizadas 0..1 (origem no canto superior esquerdo)."""
    # haste vertical
    if 0.0 <= x <= 0.24 and 0.0 <= y <= 1.0:
        return True
    # bojo: anel em "D" de y 0..0.56, centro (0.5, 0.28)
    if 0.0 <= y <= 0.56:
        if 0.0 <= x <= 0.5 and (y <= 0.18 or y >= 0.38):
            return True
        dx, dy = x - 0.5, y - 0.28
        r2 = dx * dx + dy * dy
        if x >= 0.5 and 0.10 ** 2 <= r2 <= 0.28 ** 2:
            return True
    # perna diagonal de (0.36, 0.50) até (0.86, 1.0)
    if 0.48 <= y <= 1.0:
        t = (y - 0.48) / 0.52
        cx = 0.36 + t * 0.50
        if abs(x - cx) <= 0.13:
            return True
    return False


def desenhar(tam, escala_glifo):
    """Retorna linhas RGB; glifo ocupa `escala_glifo` da altura, centralizado; antisserrilhado 4x4."""
    alt = escala_glifo * tam
    larg = alt * 0.80
    x0, y0 = (tam - larg) / 2 + larg * 0.04, (tam - alt) / 2
    ss = 4
    linhas = []
    for py in range(tam):
        linha = bytearray()
        for px in range(tam):
            n = 0
            for sy in range(ss):
                for sx in range(ss):
                    gx = (px + (sx + 0.5) / ss - x0) / larg
                    gy = (py + (sy + 0.5) / ss - y0) / alt
                    if 0 <= gx <= 1 and 0 <= gy <= 1 and dentro_R(gx, gy):
                        n += 1
            a = n / (ss * ss)
            linha += bytes(round(AMARELO[i] * (1 - a) + PRETO[i] * a) for i in range(3))
        linhas.append(bytes(linha))
    return linhas


def png(caminho, tam, linhas):
    def bloco(tipo, dados):
        c = tipo + dados
        return struct.pack(">I", len(dados)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    cru = b"".join(b"\x00" + l for l in linhas)
    dados = b"\x89PNG\r\n\x1a\n" + bloco(b"IHDR", struct.pack(">IIBBBBB", tam, tam, 8, 2, 0, 0, 0)) \
        + bloco(b"IDAT", zlib.compress(cru, 9)) + bloco(b"IEND", b"")
    caminho.write_bytes(dados)


def main():
    DESTINO.mkdir(parents=True, exist_ok=True)
    for nome, tam, escala in (("icon-192.png", 192, 0.62), ("icon-512.png", 512, 0.62),
                              ("icon-maskable-512.png", 512, 0.46), ("apple-touch-icon.png", 180, 0.58)):
        png(DESTINO / nome, tam, desenhar(tam, escala))
        print("gerado", DESTINO / nome)


if __name__ == "__main__":
    main()
