# Piloto en AWS

Una foto de panetón desde el celular → **sin moho visible**, **moho detectado** o **revisar a mano**,
con historial y resumen por lote.

```
Celular o PC ── HTTPS ──> API Gateway ──> Lambda (FastAPI + ONNX) ──> S3 (fotos)
                                                              └────> DynamoDB (resultados)
```

## Qué puedes afirmar y qué no

- El modelo del piloto aprende con **fotos públicas de pan**, no de panetón. Su cifra (`test_externo` en
  `metrics.json`) dice cómo le va con pan. **No es la precisión del detector de panetones.**
- La medición que sí vale para tu trabajo sale de panetones reales. La pantalla la va armando: cada vez
  que marcas *Sano* o *Con moho*, el resumen cuenta los aciertos y el moho que no vio.
- Siempre da una respuesta, incluso si la foto no es de un panetón.
- "Sin moho visible" no significa apto para consumo.

## 1. Entrenar (en AWS, sin instalar nada)

1. Entra a la consola de AWS con tu **cuenta personal**, elige la región **us-east-1** (N. Virginia) y abre
   **CloudShell** (el ícono `>_` de la barra).
2. Pega esto:

   ```bash
   git clone -b feat/piloto-aws https://github.com/LuisVera22/visionqc.git && cd visionqc
   bash infra/nube.sh entrenar
   ```

3. Comprueba que el número de cuenta sea el tuyo y escribe `si`. Cuando la pida, pega tu clave de Roboflow
   (https://app.roboflow.com → Settings → API Keys). No se ve al escribirla y queda cifrada en tu cuenta.

CodeBuild descarga las fotos públicas, entrena, guarda el modelo en S3 y construye la imagen de la API. Puedes
cerrar la ventana: el trabajo sigue. Para volver a verlo, `cd visionqc && bash infra/nube.sh ver`.

Si AWS dice que la cuenta no permite ese tamaño de máquina:
`TAMANO=BUILD_GENERAL1_MEDIUM bash infra/nube.sh entrenar`.

El modelo y sus medidas quedan en el bucket del taller, en `corridas/<fecha-hora>/` (`model.onnx`,
`metrics.json`). Si casi no distingue moho, el proceso se detiene y no construye la imagen.

## 2. Desplegar

En el mismo CloudShell:

```bash
bash infra/nube.sh desplegar
```

Muestra la medición del modelo, pide un correo para los avisos de gasto y enseña el plan de Terraform. No crea
la API hasta que escribas `yes`. Al final te da la dirección y la clave de acceso.

La primera foto tras un rato sin uso tarda más, porque Lambda carga el modelo: antes de la demo, envía una.

## 3. Plan B: correrlo en tu PC

Descarga los tres archivos de `corridas/<fecha-hora>/` a `api/pesos/` y corre:

```powershell
pip install -e ".[api]"
$env:VISIONQC_LOCAL = "1"; $env:CLAVE_ACCESO = "prueba"
uvicorn api.app:app
```

Abre http://127.0.0.1:8000 y entra con `prueba`. Aquí el historial vive en memoria.

## Qué crea y cuánto cuesta

**Entrenamiento** (`entrenar`): CodeBuild de 8 vCPU, que se apaga solo al terminar o a los 60 minutos, un bucket
S3, un repositorio ECR y un rol de IAM. Unos US$ 0.02 por minuto (tarifa por confirmar en tu factura): cerca de
US$ 0.50 por corrida y US$ 1.20 como tope.

**Piloto** (`desplegar`): Lambda (2 GB), API Gateway HTTP, S3 privado, DynamoDB bajo demanda, CloudWatch Logs
(14 días) y una alerta de Budgets. Estimado para **1000 inspecciones al mes** en us-east-1, sin contar la capa gratuita:

| Servicio | Supuesto | US$ al mes |
|---|---|---|
| Lambda | 4000 llamadas, 2000 GB-s | 0.04 |
| API Gateway | 5000 unidades de 512 KB | 0.01 |
| S3 | 0.5 GB de fotos y 1000 subidas | 0.02 |
| ECR | 3 imágenes, 1.5 GB en total | 0.15 |
| DynamoDB y logs | pocos MB | menos de 0.05 |
| **Total** | | **menos de 1** |

Tarifas de Lambda, API Gateway y ECR leídas en la web de AWS el 22-12-2026. Las de S3, DynamoDB y logs son
aproximadas.

La alerta avisa por correo al 50 % y al 100 % de US$ 20 del gasto **de toda la cuenta**. No corta el
servicio.

Para borrar todo menos el modelo y las fotos: `bash infra/nube.sh borrar`.

## Fuera del piloto, y por qué

- **Clase "deforme":** no hay ninguna foto para aprenderla.
- **Cámara fija con OpenCV:** el celular cumple la misma función en la demo.
- **Usuarios con login propio:** hay una sola clave de acceso compartida.
- **Dashboard en Streamlit:** el resumen va en la misma pantalla web y no exige instalar nada.
- **SageMaker:** las cuentas nuevas suelen tener cuota cero y hay que pedirla. CodeBuild cumple la misma función.
- **Despliegue desde GitHub Actions:** se hace desde CloudShell con un comando.

## Datos públicos usados

CC BY 4.0 exige citarlos en tu informe:

- mold_bread, de dataset-makanan-protein: https://universe.roboflow.com/dataset-makanan-protein/mold_bread
- mold-bread-b03lw, de mold-bread: https://universe.roboflow.com/mold-bread/mold-bread-b03lw
