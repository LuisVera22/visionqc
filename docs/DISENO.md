# Diseño de las pantallas

Colores, medidas y composición adaptados de **SnowUI**, de ByeWind: https://snowui.byewind.com

El archivo de Figma del kit dice que sigue la licencia MIT y pide atribuir el diseño a SnowUI con un enlace a su
sitio. Por eso cada pantalla lleva "Diseño adaptado de SnowUI" al pie: **no lo quites**. Aquí no hay archivos del kit:
los íconos y el símbolo de VisionQC son propios.

## Archivos (`api/static/`)

| Archivo | Qué tiene |
|---|---|
| `cabeza.html` | Lo que va en `<head>`, y el tema elegido antes de dibujar |
| `comun.css` | Colores, tamaños y componentes compartidos |
| `iconos.html` | Íconos. Se usan con `<svg class="i"><use href="#i-camara"/></svg>` |
| `marco.html` | Menú lateral (desde 1024 px), barra superior e inferior (celular) |
| `entrada.html` | Clave de acceso |
| `comun.js` | Llamadas a la API, `pastilla()`, `icono()`, tema y salir |

`api/app.py` une las partes en una sola respuesta. La página no pide nada a otros sitios.

## Reglas

1. **El color solo habla de resultados.** Verde, rojo y naranja significan sano, moho y revisar, y no se usan de adorno.
   Azul es la acción principal. Por eso los títulos no llevan color, a diferencia del kit.
2. **Nunca solo color.** Cada estado lleva también ícono o punto, y palabra.
3. **Contraste de 4.5 a 1 o más en los textos.** El kit usa grises y verdes más claros; aquí se oscurecieron.
4. **44 px como mínimo** en todo lo que se toca.
5. **La cámara encendida no muestra el menú**, para no salir de la estación sin querer.

## Componentes

| Clase | Para qué |
|---|---|
| `.kpi` (`.azul`, `.rojo`) | Cifra principal. "Con moho" pasa a rojo solo cuando hay alguno |
| `.pastilla` + estado | Resultado, riesgo, alerta, cámara o conexión |
| `.veredicto` + estado | Resultado grande, con qué hacer |
| `.medidor` | Probabilidad de moho |
| `.opciones` | Elegir una: Sano / Con moho, Manual / Automático. La elegida va con `aria-pressed="true"` |
| `.aviso` | Nota sobre el modelo. Va en todas las pantallas |
| `.vacio` | Cuando todavía no hay datos |
| `.flotante` | Aviso breve, como cuando otro dispositivo cambió la alerta antes |
| `#alertas li` | Alerta con su foto. El siguiente paso va primero y en azul |
| `#cola` | Fotos guardadas en el celular que faltan enviar |

Estados: `ok` `moho` `revisar` `deforme` `sin_modelo` · riesgo `bajo` `medio` `alto` · alerta `nueva` `reconocida`
`resuelta` `falsa_alarma` · `nada` para lo apagado.

La letra es Inter si el dispositivo la tiene. Si no, la del sistema: traerla de otro sitio exigiría abrir la política
de seguridad de la página.
