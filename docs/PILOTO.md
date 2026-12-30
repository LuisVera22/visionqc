# Piloto en AWS

Un celular fijo toma la foto del panetón y otro dispositivo muestra el resultado: **sin moho visible**,
**moho detectado** o **revisar a mano**, con alertas, historial y reporte.

```
Celular fijo (/camara) ─────┐
Otro equipo (/dashboard) ───┴─ HTTPS ─> API Gateway ─> Lambda (FastAPI + ONNX) ─> S3 (fotos)
        ▲                                                     │           └────> DynamoDB (resultados)
        └──────── WebSocket: "algo cambió" ───────────────────┘
```

## Usar la cámara y el dashboard

1. **Clave de acceso:** en AWS, Systems Manager → Parameter Store → `/visionqc/acceso` → *Show decrypted value*.
2. **Celular fijo:** abre `/camara` en Chrome (Android) o Safari (iPhone), entra con la clave, escribe el lote,
   toca *Encender cámara* y acepta el permiso. Fíjalo en un soporte, con cargador, y que la corona del panetón
   quede dentro del recuadro. Mantén siempre la misma luz.
3. **Otro dispositivo:** abre `/dashboard` y entra con la misma clave. Recibe un aviso con cada foto y se
   actualiza al instante. Si ese canal se cae, consulta cada 4 segundos hasta recuperarlo.

*Tomar foto* dispara a mano. Con *Automático*, deja la estación vacía un momento; después toma una foto cada vez
que pones un panetón y queda quieto, y espera a que lo retires antes de la siguiente.

**Si falla la red:** la foto queda guardada en el celular, con la hora en que se tomó, y se envía sola cuando
vuelve la conexión, aunque se cierre la página. Si llega dos veces, se guarda una. La cámara y el dashboard dicen
cuántas faltan enviar.

**Alertas:** cada una pasa de *nueva* a *reconocida*, *resuelta* o *falsa alarma*, y queda la hora de cada cambio en
el historial y en el reporte. Confirmar "Con moho" la deja en reconocida: falta separar el panetón y marcarla
resuelta. Si dos equipos la cambian a la vez, vale el primero y el otro recibe un aviso. No se guarda quién lo
hizo, porque hay una sola clave para todos.

| En el dashboard | De dónde sale |
|---|---|
| Conformes, con moho, por revisar | Lo que confirmó una persona; si nadie confirmó, lo que dijo el modelo |
| Aciertos del modelo | Solo de inspecciones que confirmó una persona. Sin confirmaciones no hay cifra |
| Riesgo | Alto: moho confirmado o con probabilidad de 85 % o más. Medio: moho con menos o "revisar". Bajo: sano |
| Riesgo promedio | Promedio de bajo (0), medio (1) y alto (2) en el periodo |
| Tiempo de análisis | Lo que tarda el servidor, sin contar el envío de la foto |

Sin modelo, la web guarda las fotos y no da ningún veredicto: lo marca una persona.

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

Las fotos con las que se entrenó quedan al lado, en `imagenes/`, por si dejan de estar publicadas:

- `entrenamiento.zip`: con las que aprendió el modelo.
- `validacion.zip`: las que eligieron la mejor época. El modelo no aprende de ellas.
- `prueba.zip`: las que dan la cifra de `metrics.json`. Tampoco aprende de ellas.
- `imagenes.csv`: el uso, la clase, la fuente y la huella de cada una. `sin_usar` son las que dejó fuera el tope por clase.
- `LEEME.txt`: crédito y licencia, que deben acompañar a las fotos si las compartes.

Para repetir el entrenamiento sin Roboflow, descomprime los tres zip en `data/`, copia ahí el `catalog.csv` de la
corrida y usa `visionqc --config configs/piloto.yaml entrenar`. No subas las fotos al repositorio.

## 2. Publicar

En el mismo CloudShell:

```bash
bash infra/nube.sh desplegar
```

Muestra la medición del modelo, pide un correo para los avisos de gasto y publica con CloudFormation
(`infra/piloto.yaml`). Con un modelo nuevo se corre otra vez: la dirección y la clave no cambian.

La primera foto tras un rato sin uso tarda más, porque Lambda carga el modelo: antes de la demo, envía una.

## 3. Plan B: sin internet, desde tu PC

```powershell
pip install -e ".[api]"
python -m visionqc.cli estacion
```

Muestra las dos direcciones y la clave. El celular y el otro equipo van en la misma wifi que la PC. Los navegadores
solo prestan la cámara a páginas con HTTPS, así que la PC crea su propio certificado: el celular avisa la primera
vez y hay que aceptarlo. Todo queda en la carpeta `estacion/`. Para usar el modelo entrenado, copia `model.onnx`,
`labels.json` y `metrics.json` de `corridas/<fecha-hora>/` a `api/pesos/`.

## Qué crea y cuánto cuesta

**Entrenamiento** (`entrenar`): CodeBuild de 8 vCPU, que se apaga solo al terminar o a los 60 minutos, un bucket
S3, un repositorio ECR y un rol de IAM. Unos US$ 0.02 por minuto: cerca de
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

El dashboard abierto 8 horas al día, 22 días, suma menos de US$ 0.10 con el WebSocket (mensajes, minutos de conexión y
una consulta por minuto). Si el WebSocket no funciona y consulta cada 4 segundos, serían unos US$ 0.90.

La alerta avisa por correo al 50 % y al 100 % de US$ 20 del gasto **de toda la cuenta**. No corta el
servicio.

Para borrar todo menos el modelo y las fotos: `bash infra/nube.sh borrar`.

## Fuera de esta versión, y por qué

- **Usuarios y perfiles:** hay una sola clave de acceso compartida.
- **Ubicación y tipo de moho:** el modelo clasifica la foto entera; no señala dónde está la mancha.
- **Video en vivo en el dashboard:** se ve la última foto, no la transmisión.
- **Aviso al responsable de calidad:** la alerta aparece en las pantallas; no envía correos ni mensajes al celular.
- **Clase "deforme":** no hay ninguna foto para aprenderla.
- **SageMaker:** las cuentas nuevas suelen tener cuota cero y hay que pedirla. CodeBuild cumple la misma función.

## Datos públicos usados

CC BY 4.0 exige citarlos en tu informe:

- mold_bread, de dataset-makanan-protein: https://universe.roboflow.com/dataset-makanan-protein/mold_bread
- mold-bread-b03lw, de mold-bread: https://universe.roboflow.com/mold-bread/mold-bread-b03lw
