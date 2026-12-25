#!/usr/bin/env bash

set -euo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

cd "$HERE"


echo "Verification de la syntaxe Python..."

python3 -m py_compile \
    lambda_handler.py \
    db_common.py


echo "Preparation du dossier build..."

rm -rf build

mkdir -p build


echo "Installation des dependances..."

python3 -m pip install \
    --disable-pip-version-check \
    --no-cache-dir \
    --target build \
    -r requirements.txt


echo "Verification du certificat RDS..."

test -s global-bundle.pem


echo "Copie des fichiers..."

cp \
    lambda_handler.py \
    db_common.py \
    global-bundle.pem \
    build/


echo "Creation du package Lambda4..."

rm -f lambda4.zip

(
    cd build

    zip -q -r ../lambda4.zip .
)


echo "Verification du package..."

unzip -l lambda4.zip | grep -E \
    '(lambda_handler.py|db_common.py|global-bundle.pem|pg8000/)'

echo "Package Lambda4 cree : $HERE/lambda4.zip"
