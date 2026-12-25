#!/usr/bin/env bash

set -euo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

cd "$HERE"


echo "Vérification de la syntaxe Python..."

python3 -m py_compile \
    lambda_function.py \
    db_common.py \
    db_migration.py


echo "Préparation du dossier build..."

rm -rf build

mkdir -p build


echo "Installation des dépendances Python..."

python3 -m pip install \
    --disable-pip-version-check \
    --no-cache-dir \
    --target build \
    -r requirements.txt


echo "Téléchargement du certificat Amazon RDS..."

curl \
    --fail \
    --location \
    --silent \
    --show-error \
    https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem \
    --output global-bundle.pem


test -s global-bundle.pem


echo "Copie des fichiers Python..."

cp \
    lambda_function.py \
    db_common.py \
    db_migration.py \
    global-bundle.pem \
    build/


echo "Copie des migrations SQL..."

cp \
    ../sql/001_schema.sql \
    ../sql/002_anomalies.sql \
    ../sql/003_cycle_id.sql \
    build/


echo "Création du package Lambda..."

rm -f lambda_function.zip

(
    cd build

    zip -q -r ../lambda_function.zip .
)


echo "Vérification du contenu de l'archive..."

unzip -l lambda_function.zip | grep -E \
    '(lambda_function.py|db_common.py|db_migration.py|001_schema.sql|002_anomalies.sql|003_cycle_id.sql|global-bundle.pem|pg8000/)'


echo "Package créé : $HERE/lambda_function.zip"