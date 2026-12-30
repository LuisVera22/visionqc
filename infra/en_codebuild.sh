#!/usr/bin/env bash
# Corre DENTRO de CodeBuild (ver taller.yaml). Lo lanza infra/nube.sh; no hace falta ejecutarlo a mano.
#   MODO=entrenar  descarga datos públicos, guarda una copia en S3, entrena, guarda el modelo y construye la imagen
#   MODO=imagen    reutiliza el modelo de CORRIDA y solo construye la imagen
#   MODO=imagenes  guarda en S3 las fotos con las que se entrenó CORRIDA; no entrena ni toca la imagen
#   MODO=sin_modelo  construye la imagen sin modelo: las pantallas funcionan y nadie da veredictos
set -euo pipefail
export PYTHONUNBUFFERED=1 # que el avance se vea en los registros mientras corre

SIN_MODELO=0
CONFIG=(--config configs/piloto.yaml)

descargar_fotos() {
  local fuente listos
  echo "== Descargar fotos públicas"
  ROBOFLOW_API_KEY=$(aws ssm get-parameter --name /visionqc/roboflow --with-decryption \
    --query Parameter.Value --output text)
  export ROBOFLOW_API_KEY
  listos=0
  for fuente in $(python -c 'import yaml; [print(d["name"]) for d in yaml.safe_load(open("configs/external_datasets.yaml"))["datasets"]]'); do
    # la clave nunca sale en los registros, ni siquiera dentro de un mensaje de error
    if visionqc "${CONFIG[@]}" externos --solo "$fuente" 2>&1 | sed -u "s/$ROBOFLOW_API_KEY/***/g"; then
      listos=$((listos + 1))
    else
      echo "AVISO: no se pudo usar $fuente; se sigue sin esa fuente"
      rm -rf "data/external/$fuente"
    fi
  done
  unset ROBOFLOW_API_KEY
  [ "$listos" -gt 0 ] || { echo "ERROR: no se descargó ninguna fuente. ¿Es correcta la clave de Roboflow?"; exit 1; }
}

if [ "$MODO" = entrenar ]; then
  CORRIDA=$(date -u +%Y%m%d-%H%M%S)
  echo "== Instalar"
  pip install -q torch torchvision --index-url https://download.pytorch.org/whl/cpu
  pip install -q ".[train,roboflow]"

  descargar_fotos

  echo "== Entrenar"
  visionqc "${CONFIG[@]}" catalogo
  # Antes de entrenar: si algún día dejan de estar publicadas, la corrida se puede repetir con esta copia
  visionqc "${CONFIG[@]}" guardar --destino imagenes
  aws s3 cp --recursive imagenes/ "s3://$ARTEFACTOS/corridas/$CORRIDA/imagenes/" --only-show-errors
  visionqc "${CONFIG[@]}" entrenar
  corridas=(runs/*/)
  salida=${corridas[-1]}
  # Se guarda antes de seguir: si falla la imagen, no hay que volver a entrenar
  aws s3 cp --recursive "$salida" "s3://$ARTEFACTOS/corridas/$CORRIDA/" --exclude "*.pt" --only-show-errors
  aws s3 cp data/catalog.csv "s3://$ARTEFACTOS/corridas/$CORRIDA/catalog.csv" --only-show-errors
  echo "Modelo guardado en s3://$ARTEFACTOS/corridas/$CORRIDA/"
  visionqc "${CONFIG[@]}" publicar --corrida "$salida"
elif [ "$MODO" = imagenes ]; then
  [ -n "$CORRIDA" ] || { echo "ERROR: falta CORRIDA"; exit 1; }
  pip install -q ".[roboflow]" onnxruntime
  aws s3 cp --recursive "s3://$ARTEFACTOS/corridas/$CORRIDA/" corrida/ --exclude "imagenes/*" --only-show-errors
  CONFIG=(--config corrida/config.yaml)
  descargar_fotos
  visionqc "${CONFIG[@]}" catalogo
  visionqc "${CONFIG[@]}" guardar --destino imagenes --catalogo corrida/catalog.csv --corrida corrida
  aws s3 cp --recursive imagenes/ "s3://$ARTEFACTOS/corridas/$CORRIDA/imagenes/" --only-show-errors
  echo "== Listo: s3://$ARTEFACTOS/corridas/$CORRIDA/imagenes/"
  exit 0
elif [ "$MODO" = sin_modelo ]; then
  SIN_MODELO=1
  CORRIDA=sin-modelo-$(date -u +%Y%m%d)
else
  [ -n "$CORRIDA" ] || { echo "ERROR: falta CORRIDA"; exit 1; }
  aws s3 cp --recursive "s3://$ARTEFACTOS/corridas/$CORRIDA/" api/pesos/ --exclude "*" \
    --include model.onnx --include labels.json --include metrics.json --only-show-errors
fi

echo "== Construir la imagen"
etiqueta="$CORRIDA-$(date -u +%H%M%S)"
# Lambda no acepta los manifiestos con "provenance" que Docker puede agregar
export BUILDX_NO_DEFAULT_ATTESTATIONS=1
docker build --platform linux/amd64 --build-arg "SIN_MODELO=$SIN_MODELO" -f api/Dockerfile -t "$ECR:$etiqueta" .
aws ecr get-login-password | docker login --username AWS --password-stdin "${ECR%%/*}"
docker push -q "$ECR:$etiqueta"
# La plantilla viaja junto a la imagen: así se despliega lo que corresponde a ese código
aws s3 cp infra/piloto.yaml "s3://$ARTEFACTOS/corridas/$CORRIDA/piloto.yaml" --only-show-errors
echo "$ECR:$etiqueta" > imagen.txt
aws s3 cp imagen.txt "s3://$ARTEFACTOS/corridas/$CORRIDA/imagen.txt" --only-show-errors
if [ "$SIN_MODELO" = 0 ]; then
  echo "$CORRIDA" > ultima.txt
  aws s3 cp ultima.txt "s3://$ARTEFACTOS/corridas/ultima.txt" --only-show-errors
fi
echo "== Listo: $ECR:$etiqueta"
