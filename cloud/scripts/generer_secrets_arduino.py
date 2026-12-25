#!/usr/bin/env python3
"""Convertit les certificats locaux vers un header ESP32; NE PAS VERSIONNER ce header."""
import json
import re
import sys
from pathlib import Path

HOME = Path.home() / '.netsentinel'
ESP = HOME / 'certs/esp32'


def main():
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python3 generer_secrets_arduino.py /chemin/esp32_snmp/aws_iot_secrets.h')
    output = Path(sys.argv[1]).expanduser()
    if not output.parent.is_dir():
        raise SystemExit(f'Dossier Arduino introuvable : {output.parent}')
    if output.exists():
        raise SystemExit(f'Fichier existant : {output}. Sauvegardez-le avant de le remplacer.')
    required = [HOME / 'endpoint.txt', HOME / 'certs/AmazonRootCA1.pem',
                ESP / 'device.pem.crt', ESP / 'private.pem.key']
    missing = [str(f) for f in required if not f.is_file() or f.stat().st_size == 0]
    if missing:
        raise SystemExit('Fichiers manquants : ' + ', '.join(missing))
    endpoint = (HOME / 'endpoint.txt').read_text().strip()
    if not re.fullmatch(r'[a-zA-Z0-9.-]+\.amazonaws\.com', endpoint):
        raise SystemExit('Endpoint AWS IoT invalide dans ~/.netsentinel/endpoint.txt')

    def pem(name, path):
        content = path.read_text()
        if '-----BEGIN ' not in content:
            raise SystemExit(f'Certificat/clé invalide : {path}')
        delimiter = 'NSIOT'
        if f'){delimiter}"' in content:
            raise SystemExit('Collision de délimiteur improbable ; génération interrompue')
        return f'static const char {name}[] = R"{delimiter}({content}){delimiter}";\n'

    text = ('#pragma once\n'
            '// FICHIER SECRET : NE JAMAIS AJOUTER A GIT/GITHUB.\n'
            f'static const char AWS_IOT_ENDPOINT[] = {json.dumps(endpoint)};\n'
            'static const char AWS_IOT_CLIENT_ID[] = "netsentinel-esp32";\n'
            + pem('AWS_ROOT_CA', HOME / 'certs/AmazonRootCA1.pem')
            + pem('AWS_DEVICE_CERT', ESP / 'device.pem.crt')
            + pem('AWS_PRIVATE_KEY', ESP / 'private.pem.key'))
    output.write_text(text, encoding='utf-8')
    output.chmod(0o600)
    print(f'[OK] Fichier secret créé : {output}')
    print('[IMPORTANT] Ne le publiez pas sur GitHub; il contient la clé privée X.509.')


if __name__ == '__main__':
    main()
