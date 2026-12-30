#!/usr/bin/env bash
# Entrena y despliega el piloto dentro de AWS, sin instalar nada en tu PC. Se corre en AWS CloudShell.
#   bash infra/nube.sh entrenar    crea el taller, entrena y construye la imagen
#   bash infra/nube.sh ver         vuelve a mostrar el avance si se cerró CloudShell
#   bash infra/nube.sh imagen      reconstruye la imagen con el último modelo, sin reentrenar
#   bash infra/nube.sh desplegar   publica la web (o le pone el último modelo, en la misma dirección)
#   bash infra/nube.sh borrar      borra todo menos el modelo y las fotos
set -euo pipefail
cd "$(dirname "$0")/.."

export AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1 AWS_PAGER=""
STACK=visionqc-taller
PROYECTO=visionqc-taller
CLAVE_SSM=/visionqc/roboflow
PILOTO=visionqc-piloto
CLAVE_ACCESO=/visionqc/acceso

decir() { printf '\n\033[1m%s\033[0m\n' "$*"; }
morir() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }
confirmar() { local r; read -r -p "$1 Escribe si para seguir: " r; [ "$r" = si ] || morir "Cancelado. No se creó nada nuevo."; }
salida_stack() {
  aws cloudformation describe-stacks --stack-name "$STACK" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}

mostrar_cuenta() {
  CUENTA=$(aws sts get-caller-identity --query Account --output text) || morir "No hay sesión de AWS."
  decir "Cuenta $CUENTA"
  aws sts get-caller-identity --query Arn --output text
  local alias org
  alias=$(aws iam list-account-aliases --query 'AccountAliases[0]' --output text 2>/dev/null || true)
  [ -z "$alias" ] || [ "$alias" = None ] || echo "Alias: $alias"
  org=$(aws organizations describe-organization --query Organization.MasterAccountEmail --output text 2>/dev/null || true)
  [ -z "$org" ] || echo "OJO: esta cuenta pertenece a la organización de $org. El piloto va en tu cuenta personal."
}

seguir() {
  local id=$1 fase="" nueva estado
  echo "Puedes cerrar esta ventana: el trabajo sigue en AWS. Para volver a verlo: bash infra/nube.sh ver"
  while :; do
    read -r estado nueva < <(aws codebuild batch-get-builds --ids "$id" \
      --query 'builds[0].[buildStatus,currentPhase]' --output text)
    [ "$nueva" = "$fase" ] || { fase=$nueva; echo "$(date +%H:%M:%S)  $fase"; }
    [ "$estado" = IN_PROGRESS ] || break
    sleep 15
  done
  decir "Últimas líneas"
  aws logs tail /aws/codebuild/visionqc-taller --log-stream-names "${id#*:}" --since 3h --format short | tail -25
  [ "$estado" = SUCCEEDED ] || morir "Terminó en $estado. Copia esas líneas y pégaselas a Claude."
  decir "Modelo e imagen listos. Sigue: bash infra/nube.sh desplegar"
}

lanzar() {
  local id
  id=$(aws codebuild start-build --project-name "$PROYECTO" --query build.id --output text "$@") \
    || morir "AWS no dejó iniciar el trabajo. Si habla de un límite de la cuenta, prueba: TAMANO=BUILD_GENERAL1_MEDIUM bash infra/nube.sh entrenar"
  seguir "$id"
}

entrenar() {
  mostrar_cuenta
  cat <<'T'

Se creará en esta cuenta (región us-east-1):
  - CodeBuild de 8 vCPU: entrena y construye la imagen. Se apaga solo, a los 60 minutos como máximo.
    Unos US$ 0.02 por minuto: cerca de US$ 0.50 por corrida y US$ 1.20 como tope.
  - Un bucket S3 privado con el modelo, un repositorio ECR, un rol de IAM y registros por 14 días:
    centavos al mes.
  - Tu clave de Roboflow, cifrada en Parameter Store: gratis.
T
  confirmar "¿Es tu cuenta personal y quieres crear esto?"

  if ! aws ssm get-parameter --name "$CLAVE_SSM" --query Parameter.Name >/dev/null 2>&1; then
    echo "Tu clave está en https://app.roboflow.com > Settings > API Keys. Pégala aquí; no se verá."
    local clave
    read -r -s -p "Clave de Roboflow: " clave; echo
    clave=${clave//[[:space:]]/}
    [ -n "$clave" ] || morir "No escribiste la clave."
    printf %s "$clave" | aws ssm put-parameter --name "$CLAVE_SSM" --type SecureString \
      --value file:///dev/stdin >/dev/null
    unset clave
  fi

  decir "Creando el taller (un par de minutos)"
  aws cloudformation deploy --template-file infra/taller.yaml --stack-name "$STACK" \
    --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset \
    --parameter-overrides "Tamano=${TAMANO:-BUILD_GENERAL1_LARGE}" --tags Proyecto=visionqc
  decir "Entrenando"
  lanzar
}

ver() {
  local id
  id=$(aws codebuild list-builds-for-project --project-name "$PROYECTO" --query 'ids[0]' --output text)
  [ "$id" != None ] || morir "Todavía no hay corridas."
  seguir "$id"
}

ultima_corrida() {
  aws s3 cp "s3://$(salida_stack Artefactos)/corridas/ultima.txt" - 2>/dev/null \
    || aws s3 ls "s3://$(salida_stack Artefactos)/corridas/" | awk '$1=="PRE"{print $2}' | tr -d / | tail -1
}

imagen() {
  mostrar_cuenta
  local corrida; corrida=$(ultima_corrida)
  [ -n "$corrida" ] || morir "No hay un modelo guardado: corre primero entrenar."
  confirmar "Se construirá la imagen con el modelo $corrida (unos 5 minutos de CodeBuild)."
  lanzar --environment-variables-override "name=MODO,value=imagen" "name=CORRIDA,value=$corrida"
}

desplegar() {
  mostrar_cuenta
  local bucket corrida uri correo="${CORREO_ALERTAS:-}" url
  bucket=$(salida_stack Artefactos)
  corrida=$(ultima_corrida)
  uri=$(aws s3 cp "s3://$bucket/corridas/$corrida/imagen.txt" - 2>/dev/null) || morir "No hay imagen: corre primero entrenar."
  decir "Modelo $corrida"
  aws s3 cp "s3://$bucket/corridas/$corrida/metrics.json" - | python3 -c '
import json, sys
t = json.load(sys.stdin)["test_externo"]; m = t["per_class"]["moho"]
n = sum(map(sum, t["confusion_matrix"]))
print("Con", n, "fotos de pan (no panetón): recall de moho", format(m["recall"], ".0%"), "y precisión", format(m["precision"], ".0%"))'
  local parametros=("Imagen=$uri")
  # Si ya está publicado, se conserva el correo de la alerta
  if ! aws cloudformation describe-stacks --stack-name "$PILOTO" >/dev/null 2>&1; then
    [ -n "$correo" ] || read -r -p "Correo para los avisos de gasto (Enter para no crear la alerta): " correo
  fi
  [ -z "$correo" ] || parametros+=("Correo=$correo")
  confirmar "Se publicará en esta cuenta: Lambda, API Gateway, S3 privado, DynamoDB y registros."
  if ! aws ssm get-parameter --name "$CLAVE_ACCESO" --query Parameter.Name >/dev/null 2>&1; then
    python3 -c 'import secrets; print(secrets.token_hex(6), end="")' | aws ssm put-parameter \
      --name "$CLAVE_ACCESO" --type SecureString --value file:///dev/stdin >/dev/null
  fi
  aws cloudformation deploy --template-file infra/piloto.yaml --stack-name "$PILOTO" \
    --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset \
    --parameter-overrides "${parametros[@]}" --tags Proyecto=visionqc

  url=$(aws cloudformation describe-stacks --stack-name "$PILOTO" \
    --query "Stacks[0].Outputs[?OutputKey=='Direccion'].OutputValue" --output text)
  decir "Comprobando que responde"
  curl -sSf --retry 5 --retry-delay 3 --retry-all-errors --max-time 60 "${url}salud"
  decir "Listo"
  echo "Celular (cámara):  ${url}camara"
  echo "Otro dispositivo:  ${url}dashboard"
  echo "Clave de acceso:   Parameter Store > $CLAVE_ACCESO > Show decrypted value"
}

borrar() {
  mostrar_cuenta
  local bucket; bucket=$(salida_stack Artefactos)
  confirmar "Se borrarán la web, los resultados, las imágenes, el taller y las claves. El modelo y las fotos se conservan en S3."
  local pila
  for pila in "$PILOTO" "$STACK"; do
    aws cloudformation delete-stack --stack-name "$pila"
    aws cloudformation wait stack-delete-complete --stack-name "$pila"
  done
  aws ssm delete-parameter --name "$CLAVE_SSM" 2>/dev/null || true
  aws ssm delete-parameter --name "$CLAVE_ACCESO" 2>/dev/null || true
  decir "Borrado. Quedan en S3 el modelo ($bucket) y el bucket de fotos."
}

case "${1:-}" in
  entrenar | ver | imagen | desplegar | borrar) "$1" ;;
  *) sed -n '2,7p' "$0"; exit 1 ;;
esac
