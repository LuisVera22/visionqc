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

## 1. Entrenar el modelo (tu PC)

En https://app.roboflow.com → Settings → API Keys copia tu clave. Escríbela solo en tu terminal.

```powershell
git fetch
git switch feat/piloto-aws
.venv\Scripts\Activate.ps1
pip install -e ".[dev,train,roboflow,api]"
$env:ROBOFLOW_API_KEY = Read-Host "Clave de Roboflow"
visionqc --config configs/piloto.yaml externos
visionqc --config configs/piloto.yaml catalogo
visionqc --config configs/piloto.yaml entrenar
```

`externos` no debería avisar de clases sin mapear. Si avisa, corrige `class_map` en
`configs/external_datasets.yaml` y repite con `externos --solo-adaptar`.

Pruébalo con panetones de verdad antes de publicarlo:

```powershell
visionqc probar C:\ruta\a\tus\fotos
visionqc publicar            # copia el modelo a api/pesos/; se niega si no está medido
```

## 2. Probar en tu PC

```powershell
$env:VISIONQC_LOCAL = "1"; $env:CLAVE_ACCESO = "prueba"
uvicorn api.app:app
```

Abre http://127.0.0.1:8000 y entra con `prueba`. Aquí el historial vive en memoria. También es tu plan B
para la demo si algo falla en AWS.

## 3. Desplegar

Va en tu cuenta personal de AWS. Necesitas Docker Desktop abierto, Terraform
(`winget install -e --id Hashicorp.Terraform`) y la AWS CLI 2.32 o más nueva (`aws --version`).

Usa un perfil aparte, `personal`, para no mezclarla con otras cuentas ni con las credenciales de DynamoDB local.
Se abre el navegador: revisa que la sesión sea la de tu cuenta personal.

```powershell
aws login --profile personal
aws sts get-caller-identity --profile personal                # "Account" es tu número de cuenta
Copy-Item infra\piloto.tfvars.example infra\piloto.tfvars     # pon tu número de cuenta y tu correo
.\infra\desplegar.ps1
terraform -chdir=infra output -raw clave_acceso
```

El script se detiene si la sesión no es de la cuenta que pusiste en `piloto.tfvars`. Muestra el plan de Terraform dos veces y espera tu `yes`. Al final comprueba que la API responda
y te da la dirección. La primera foto tras un rato sin uso tarda más, porque Lambda carga el modelo: antes de
la demo, envía una.

El estado de Terraform queda en `infra/terraform.tfstate` y contiene la clave. No lo borres (sin él,
Terraform no sabe qué creó) ni lo compartas.

## Qué crea y cuánto cuesta

ECR, Lambda (2 GB), API Gateway HTTP, S3 privado, DynamoDB bajo demanda, CloudWatch Logs (14 días) y una
alerta de Budgets. Estimado para **1000 inspecciones al mes** en us-east-1, sin contar la capa gratuita:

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

Para borrar todo:

```powershell
aws configure export-credentials --profile personal --format powershell | Out-String | Invoke-Expression
terraform -chdir=infra destroy -var-file=piloto.tfvars -var=etiqueta_imagen=x
```

Si hay fotos guardadas, se detiene y las conserva. Para borrarlas también, antes de `destroy` corre
`terraform -chdir=infra apply` con las mismas opciones y `-var=borrar_fotos_al_destruir=true`.

## Fuera del piloto, y por qué

- **Clase "deforme":** no hay ninguna foto para aprenderla.
- **Cámara fija con OpenCV:** el celular cumple la misma función en la demo.
- **Usuarios con login propio:** hay una sola clave de acceso compartida.
- **Dashboard en Streamlit:** el resumen va en la misma pantalla web y no exige instalar nada.
- **Entrenamiento en SageMaker y despliegue desde GitHub Actions:** se hacen desde tu PC.

## Datos públicos usados

CC BY 4.0 exige citarlos en tu informe:

- mold_bread, de dataset-makanan-protein: https://universe.roboflow.com/dataset-makanan-protein/mold_bread
- mold-bread-b03lw, de mold-bread: https://universe.roboflow.com/mold-bread/mold-bread-b03lw
