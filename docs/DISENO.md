# Diseño de las pantallas

Colores, medidas y composición adaptados de **SnowUI**, de ByeWind: https://snowui.byewind.com

El archivo de Figma del kit dice que sigue la licencia MIT y pide atribuir el diseño a SnowUI con un enlace a su
sitio. Por eso cada pantalla lleva "Diseño adaptado de SnowUI": **no lo quites**. Aquí no hay archivos del kit: los
íconos, el símbolo de VisionQC y el código son propios.

La base es el cuadro "Dashboard Overview" del kit: menú a la izquierda, barra superior, bloques grises de esquinas
de 20 px, cuatro tarjetas pastel y una barra a la derecha con notificaciones y actividad.

## Archivos (`api/static/`)

| Archivo | Qué tiene |
|---|---|
| `cabeza.html` | Lo que va en `<head>`, y el tema elegido antes de dibujar |
| `comun.css` | Colores, medidas, marco y componentes compartidos |
| `iconos.html` | Íconos. Se usan con `<svg class="i"><use href="#i-camara"/></svg>` |
| `marco.html` | Menú lateral, barra superior, barra inferior (celular) y ventana de la foto ampliada |
| `entrada.html` | Clave de acceso |
| `comun.js` | Llamadas a la API, `etiqueta()`, `aviso()`, `conciliar()`, movimiento, tema y salir |

`api/app.py` une las partes en una sola respuesta. La página no pide nada a otros sitios.

## Componentes

| Componente | En el kit | Aquí |
|---|---|---|
| Marco, menú, ruta, barra superior | Tal cual | `.lateral` `.superior` `.pagina` `.derecha` |
| Tarjeta de cifra, lila y celeste | Tal cual | `.kpi` |
| Bloque gris | Tal cual | `.bloque` |
| Barras y anillo | Tal cual, con los colores de los resultados | "Inspecciones por hora" y "Resultados" |
| Notificación: ícono en cuadro, título y una línea | Tal cual | `.aviso`, dentro de `.avisos` |
| Actividad con hilo | Tal cual, con la foto en lugar del avatar | `.avisos.hilo` |
| Etiqueta | Adaptada: punto o ícono, y texto más oscuro para que se lea | `.etiqueta` + estado |
| Tabla | Adaptada: en pantallas angostas cada fila es una tarjeta | "Historial" |
| Selector de dos opciones | Adaptado: 44 px, y la marca se desliza | `.opciones` |
| Barra inferior del celular | Adaptada del menú | `.inferior` |
| Nota del modelo | Nuevo: etiqueta + menú flotante + notificaciones | `#ficha`, `.nota-modelo` |
| Alerta que se atiende | Nuevo: notificación + bloque + botones | `#alertas li` |
| Última inspección | Nuevo: bloque + foto + barra de progreso + lista | "Última inspección" |
| Visor y resultado de la cámara | Nuevo: bloque + tarjeta de cifra + miniatura | `#visor`, `#resultado` |
| Fotos sin enviar | Nuevo: notificación + botón | `#cola` |
| Foto ampliada | Nuevo: ventana del kit | `#ampliada` |

Estados: `ok` `moho` `revisar` `deforme` `sin_modelo` · riesgo `bajo` `medio` `alto` · alerta `nueva` `reconocida`
`resuelta` `falsa_alarma` · `nada` para lo apagado.

**Si falta un componente**, ármalo con las piezas de la primera columna antes de inventar otra.

## Reglas

1. **Verde, rojo y naranja solo hablan de resultados.** El lila y el celeste son fondo, y el negro es la acción principal.
2. **Nunca solo color.** Cada estado lleva también ícono o punto, y palabra.
3. **Un aviso es una línea.** El detalle se abre. Lo que limita el uso ("no decide si se come o se vende") se lee
   sin tocar nada.
4. **Contraste de 4.5 a 1 o más en los textos.** El kit usa grises más claros; aquí se oscurecieron.
5. **44 px como mínimo** en lo que se toca con el dedo. Con ratón, las medidas del kit.
6. **La cámara encendida no muestra el menú**, para no salir de la estación sin querer.

## Movimiento

El movimiento explica un cambio; si no cambió nada, nada se mueve.

| Duración | Para qué |
|---|---|
| 160 ms | Tocar, marcar y pasar por encima |
| 280 a 360 ms | Transformar una pieza en otra: la foto pasa del visor al resultado, el ícono de la alerta pasa a ser su foto |
| 500 ms | Cifras que ruedan, barras y anillo |

- Nada espera a una animación: el resultado y la alerta ya están en la página cuando empieza.
- `mover()` y `morfar()` animan solo `transform`, `opacity` y tamaños puntuales, sin librerías.
- `document.startViewTransition` se usa solo al cambiar de tema: mientras dura, la página entera no responde al dedo.
- Con "reducir movimiento" activado en el dispositivo no se anima nada.

La letra es Inter si el dispositivo la tiene. Si no, la del sistema: traerla de otro sitio exigiría abrir la política
de seguridad de la página.
