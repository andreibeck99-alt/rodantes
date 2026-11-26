#!/usr/bin/env python3
"""Gera sal + hash do PIN (SHA-256(sal + ':' + pin)) para cadastrar um inspetor direto na planilha/banco.

Uso: python tools/gerar_hash_pin.py      (o PIN é pedido sem aparecer na tela)
Cole 'sal' e 'pin_hash' nas colunas da aba inspetores. Não guarde o PIN em lugar nenhum.
"""
import getpass
import hashlib
import re
import secrets
import sys

pin = getpass.getpass("PIN (4 a 6 dígitos): ")
if not re.fullmatch(r"\d{4,6}", pin):
    sys.exit("PIN inválido: use de 4 a 6 dígitos.")
if getpass.getpass("Repita o PIN: ") != pin:
    sys.exit("Os PINs não conferem.")
sal = secrets.token_hex(16)
print("sal      =", sal)
print("pin_hash =", hashlib.sha256(f"{sal}:{pin}".encode()).hexdigest())
