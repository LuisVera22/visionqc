# Se construye desde la raíz del repo:  docker build -f api/Dockerfile .
FROM public.ecr.aws/lambda/python:3.13

COPY api/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/visionqc/__init__.py src/visionqc/preprocess.py src/visionqc/inference.py ./visionqc/
COPY api/*.py ./api/
COPY api/static ./api/static
COPY api/pesos ./api/pesos
# Si falta el modelo, la construcción falla aquí. SIN_MODELO=1 lo permite a propósito, para probar las
# pantallas antes de entrenar: la API guarda las fotos y no da ningún veredicto.
ARG SIN_MODELO=0
ENV SIN_MODELO=$SIN_MODELO
RUN [ "$SIN_MODELO" = 1 ] || { cd api/pesos && ls model.onnx labels.json metrics.json; }

CMD ["api.app.handler"]
