# Se construye desde la raíz del repo:  docker build -f api/Dockerfile .
FROM public.ecr.aws/lambda/python:3.13

COPY api/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/visionqc/__init__.py src/visionqc/preprocess.py src/visionqc/inference.py ./visionqc/
COPY api/*.py ./api/
COPY api/static ./api/static
# Si falta el modelo, la construcción falla aquí: no se despliega una API sin modelo.
COPY api/pesos/model.onnx api/pesos/labels.json api/pesos/metrics.json ./api/pesos/

CMD ["api.app.handler"]
