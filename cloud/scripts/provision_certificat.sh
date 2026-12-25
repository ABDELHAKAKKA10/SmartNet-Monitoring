#!/usr/bin/env bash
set -euo pipefail
umask 077

DEVICE="${1:-}"
case "$DEVICE" in
  esp32) THING='netsentinel-esp32'; POLICY='netsentinel-esp32-publish' ;;
  icmp)  THING='netsentinel-icmp';  POLICY='netsentinel-icmp-publish' ;;
  *) echo 'Usage: bash provision_certificat.sh esp32|icmp' >&2; exit 2 ;;
esac

PROFILE="${AWS_PROFILE:-terraform-iot}"
REGION="${AWS_REGION:-eu-west-3}"
BASE="$HOME/.netsentinel"
DIR="$BASE/certs/$DEVICE"
mkdir -p "$DIR"
chmod 700 "$BASE" "$BASE/certs" "$DIR"

AWS=(aws --profile "$PROFILE" --region "$REGION")
echo "[INFO] Vérification de l'identité AWS ($PROFILE / $REGION)"
IDENTITY="$("${AWS[@]}" sts get-caller-identity --query Arn --output text)"
echo "[IDENTITE] $IDENTITY"
if [[ "$IDENTITY" == *:root ]]; then
  echo '[ERREUR] Le profil utilise root. Configurez l\x27identité IAM dédiée.' >&2
  exit 1
fi


"${AWS[@]}" iot get-policy --policy-name "$POLICY" >/dev/null || {
  echo "[ERREUR] Politique $POLICY absente. Déployez d'abord Terraform." >&2
  exit 1
}
"${AWS[@]}" iot describe-thing --thing-name "$THING" >/dev/null || {
  echo "[ERREUR] Objet $THING absent. Déployez d'abord Terraform." >&2
  exit 1
}

CRT="$DIR/device.pem.crt"
KEY="$DIR/private.pem.key"
ARNFILE="$DIR/certificate.arn"

if [[ -s "$CRT" && -s "$KEY" && -s "$ARNFILE" ]]; then
  echo "[INFO] Réutilisation du certificat local existant pour $DEVICE"
elif [[ -e "$CRT" || -e "$KEY" || -e "$ARNFILE" ]]; then
  echo "[ARRET SECURITE] Fichiers de certificat partiels détectés dans $DIR" >&2
  echo 'Ne les supprimez pas. Récupérez l’ARN du certificat déjà créé avant de réessayer.' >&2
  exit 1
else
  echo "[INFO] Création d'un nouveau certificat pour $DEVICE"
  ARN="$("${AWS[@]}" iot create-keys-and-certificate \
      --set-as-active \
      --certificate-pem-outfile "$CRT" \
      --private-key-outfile "$KEY" \
      --public-key-outfile "$DIR/public.pem.key" \
      --query certificateArn --output text)"
  printf '%s\n' "$ARN" > "$ARNFILE"
  chmod 600 "$CRT" "$KEY" "$ARNFILE" "$DIR/public.pem.key"
fi

ARN="$(cat "$ARNFILE")"
case "$ARN" in arn:aws:iot:"$REGION":*:cert/*) ;; *) echo '[ERREUR] ARN du certificat invalide' >&2; exit 1 ;; esac
"${AWS[@]}" iot attach-policy --policy-name "$POLICY" --target "$ARN"
"${AWS[@]}" iot attach-thing-principal --thing-name "$THING" --principal "$ARN"
echo "[OK] Politique et Thing associés au certificat $DEVICE"

CA="$BASE/certs/AmazonRootCA1.pem"
if [[ ! -s "$CA" ]]; then
  curl --fail --location --silent --show-error \
    'https://www.amazontrust.com/repository/AmazonRootCA1.pem' -o "$CA"
  chmod 644 "$CA"
fi
ENDPOINT="$("${AWS[@]}" iot describe-endpoint --endpoint-type iot:Data-ATS \
    --query endpointAddress --output text)"
printf '%s\n' "$ENDPOINT" > "$BASE/endpoint.txt"
chmod 600 "$BASE/endpoint.txt"
echo '[OK] Endpoint et certificat racine disponibles'
echo "[INFO] Certificat local : $CRT"
echo "[INFO] Endpoint : $ENDPOINT"
echo 'Ne publiez jamais la clé privée ni le fichier de secrets Arduino.'