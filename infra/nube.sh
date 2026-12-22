#!/usr/bin/env bash
# Entrena y despliega el piloto dentro de AWS, sin instalar nada en tu PC. Se corre en AWS CloudShell.
#   bash infra/nube.sh entrenar    crea el taller, entrena y construye la imagen
#   bash infra/nube.sh ver         vuelve a mostrar el avance si se cerró CloudShell
#   bash infra/nube.sh imagen      reconstruye la imagen con el último modelo, sin reentrenar
#   bash infra/nube.sh desplegar   crea la API con Terraform y te da la dirección y la clave
#   bash infra/nube.sh borrar      borra todo menos el modelo y las fotos
set -euo pipefail
cd "$(dirname "$0")/.."

export AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1 AWS_PAGER=""
STACK=visionqc-taller
PROYECTO=visionqc-taller
CLAVE_SSM=/visionqc/roboflow
TF_VERSION=1.17.3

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

# Terraform se instala en /tmp: el proveedor de AWS no cabe en el disco de 1 GB de CloudShell
preparar_terraform() {
  export TF_DATA_DIR=/tmp/visionqc-tf TF_IN_AUTOMATION=1 CHECKPOINT_DISABLE=1
  TF=/tmp/terraform-$TF_VERSION/terraform
  if [ ! -x "$TF" ]; then
    decir "Descargando Terraform $TF_VERSION"
    local base=https://releases.hashicorp.com/terraform/$TF_VERSION zip=terraform_${TF_VERSION}_linux_amd64.zip
    mkdir -p "$(dirname "$TF")"
    ( cd "$(dirname "$TF")"
      curl -sSfO "$base/$zip"
      curl -sSf "$base/terraform_${TF_VERSION}_SHA256SUMS" | grep " $zip\$" | sha256sum -c --quiet
      python3 -m zipfile -e "$zip" . && chmod +x terraform && rm "$zip" )
  fi
  BUCKET=$(salida_stack Artefactos)
  "$TF" -chdir=infra init -input=false -reconfigure -backend-config="bucket=$BUCKET" >/dev/null
}

desplegar() {
  mostrar_cuenta
  preparar_terraform
  local corrida uri correo="${CORREO_ALERTAS:-}"
  corrida=$(ultima_corrida)
  uri=$(aws s3 cp "s3://$BUCKET/corridas/$corrida/imagen.txt" - 2>/dev/null) || morir "No hay imagen: corre primero entrenar."
  decir "Modelo $corrida"
  aws s3 cp "s3://$BUCKET/corridas/$corrida/metrics.json" - | python3 -c '
import json, sys
t = json.load(sys.stdin)["test_externo"]; m = t["per_class"]["moho"]
n = sum(map(sum, t["confusion_matrix"]))
print("Con", n, "fotos de pan (no panetón): recall de moho", format(m["recall"], ".0%"), "y precisión", format(m["precision"], ".0%"))'
  [ -n "$correo" ] || read -r -p "Correo para los avisos de gasto: " correo
  decir "Terraform te muestra lo que creará. Escribe yes para aceptarlo"
  "$TF" -chdir=infra apply -var="cuenta_aws=$CUENTA" -var="correo_alertas=$correo" -var="imagen=$uri"

  local url; url=$("$TF" -chdir=infra output -raw url)
  decir "Comprobando que responde"
  curl -sSf --retry 5 --retry-delay 3 --retry-all-errors --max-time 60 "${url}salud"
  decir "Listo"
  echo "Dirección: $url"
  echo "Clave de acceso: $("$TF" -chdir=infra output -raw clave_acceso)"
}

borrar() {
  mostrar_cuenta
  confirmar "Se borrarán la API, los resultados, las imágenes y el taller. El modelo y las fotos se conservan en S3."
  preparar_terraform
  # Las fotos se sacan del control de Terraform para que no las borre
  "$TF" -chdir=infra state rm aws_s3_bucket.fotos aws_s3_bucket_public_access_block.fotos \
    aws_s3_bucket_policy.solo_https || true
  "$TF" -chdir=infra destroy -var="cuenta_aws=$CUENTA" -var="correo_alertas=x@ejemplo.com" -var="imagen=x"
  aws ssm delete-parameter --name "$CLAVE_SSM" 2>/dev/null || true
  aws cloudformation delete-stack --stack-name "$STACK"
  aws cloudformation wait stack-delete-complete --stack-name "$STACK"
  decir "Borrado. Quedan en S3 el modelo ($BUCKET) y el bucket de fotos."
}

case "${1:-}" in
  entrenar | ver | imagen | desplegar | borrar) "$1" ;;
  *) sed -n '2,7p' "$0"; exit 1 ;;
esac
