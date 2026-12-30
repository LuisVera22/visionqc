const $ = id => document.getElementById(id);
const TEXTO = { ok: "Sin moho visible", moho: "Moho detectado", deforme: "Deforme", revisar: "Revisar a mano", sin_modelo: "Sin veredicto" };
const REAL = { ok: "sano", moho: "con moho", deforme: "deforme" };
const pct = p => Math.round(p * 100) + " %";
const ICONO = { ok: "ok", moho: "alerta", deforme: "alerta", revisar: "ojo", sin_modelo: "nada" };
const crear = (etiqueta, texto, clase) => Object.assign(document.createElement(etiqueta), { textContent: texto ?? "", className: clase ?? "" });
function icono(nombre) {
  const NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg"), use = document.createElementNS(NS, "use");
  svg.setAttribute("class", "i"); svg.setAttribute("aria-hidden", "true"); use.setAttribute("href", "#i-" + nombre); svg.append(use); return svg;
}
// Tag del kit: color, ícono (o punto) y palabra, para que nunca dependa solo del color
function etiqueta(clase, texto, nombre) {
  const p = crear("span", "", "etiqueta " + clase); p.append(nombre ? icono(nombre) : crear("span", "", "punto"), crear("span", texto)); return p;
}
// Notificación del kit: cuadro con ícono o foto, texto y, debajo, la hora o el detalle
function aviso(cuadro, texto, detalle, elemento = "div") {
  const a = crear(elemento, "", "aviso"), t = crear("div");
  if (typeof cuadro === "string") { const c = crear("span", "", "cuadro"); c.append(icono(cuadro)); cuadro = c; }
  t.append(crear("span", texto)); if (detalle) t.append(typeof detalle === "string" ? crear("span", detalle, "suave") : detalle);
  a.append(cuadro, t); return a;
}
function hace(f) {
  const min = Math.floor((Date.now() - new Date(f)) / 60000);
  return min < 1 ? "Justo ahora" : min < 60 ? `Hace ${min} min` : min < 1440 && new Date(f).getDate() === new Date().getDate() ? `Hace ${Math.floor(min / 60)} h` : new Date(f).toLocaleString("es-PE", { dateStyle: "short", timeStyle: "short" });
}
const cuando = f => Object.assign(crear("span", hace(f), "suave"), { title: new Date(f).toLocaleString("es-PE") });
// --- Movimiento ---
// Se anima con el navegador, sin librerías. No usa transiciones de documento donde se trabaja: bloquean los toques mientras duran.
const SIN_MOVIMIENTO = matchMedia("(prefers-reduced-motion: reduce)");
const mover = (el, cuadros, ms = 280) => SIN_MOVIMIENTO.matches || !el.animate || document.visibilityState !== "visible" ? null : el.animate(cuadros, { duration: ms, easing: "cubic-bezier(.2,.8,.2,1)" });
// Morphing: el elemento sale desde el lugar y el tamaño que ocupaba otro
function morfar(el, desde, ms) {
  const a = el.getBoundingClientRect(); if (!a.width || !desde?.width) return null;
  return mover(el, [{ transformOrigin: "0 0", transform: `translate(${desde.left - a.left}px, ${desde.top - a.top}px) scale(${desde.width / a.width}, ${desde.height / a.height})` }, { transformOrigin: "0 0", transform: "none" }], ms);
}
// Cifra que rueda, como "Rolling number" del kit. Solo se mueven los dígitos que cambian
function rodar(el, texto) {
  texto = String(texto); const antes = el.textContent; if (antes === texto && el.firstElementChild) return;
  el.replaceChildren(...[...texto].map((c, i) => {
    const v = crear("span", "", "ventana"), d = crear("span", c, "digito"), previo = antes[antes.length - texto.length + i] ?? ""; v.append(d);
    if (/\d/.test(c) && previo !== c) { d.dataset.antes = previo; requestAnimationFrame(() => mover(d, [{ transform: "translateY(100%)" }, { transform: "none" }], 500 + 40 * i)); }
    else if (c === " ") v.style.whiteSpace = "pre";
    return v;
  }));
}
// Actualiza una lista sin rehacerla: lo que sigue ahí se desliza a su lugar y lo nuevo entra
function conciliar(lista, items, hacer, actualizar, animar) {
  const viejos = new Map([...lista.children].map(e => [e.dataset.clave, e])), antes = new Map(animar ? [...viejos].map(([k, e]) => [k, e.getBoundingClientRect().top]) : []);
  const nodos = items.map(i => { let e = viejos.get(i.id); if (e) { viejos.delete(i.id); actualizar(e, i); } else { e = hacer(i); e.dataset.clave = i.id; } return e; });
  viejos.forEach(e => e.remove());
  nodos.forEach((n, k) => { if (lista.children[k] !== n) lista.insertBefore(n, lista.children[k] || null); });
  if (animar) for (const n of nodos) {
    if (!antes.has(n.dataset.clave)) mover(n, [{ opacity: 0, transform: "translateY(-12px)" }, { opacity: 1, transform: "none" }], 360);
    else { const dy = antes.get(n.dataset.clave) - n.getBoundingClientRect().top; if (dy) mover(n, [{ transform: `translateY(${dy}px)` }, { transform: "none" }]); }
  }
}
let clave = sessionStorage.getItem("clave") || "";

async function api(ruta, opciones = {}) {
  const r = await fetch(ruta, { ...opciones, headers: { ...opciones.headers, "x-clave": clave } });
  if (r.status === 401) { salir(); throw Object.assign(new Error("Clave de acceso incorrecta."), { codigo: 401 }); }
  if (r.ok && opciones.crudo) return r.blob();
  const cuerpo = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(typeof cuerpo.detail === "string" ? cuerpo.detail : "El servicio no respondió. Vuelve a intentar."), { codigo: r.status });
  return cuerpo;
}
function salir() {
  sessionStorage.removeItem("clave"); clave = ""; dispatchEvent(new Event("salir"));
  $("app").hidden = true; $("entrada").hidden = false; $("clave").value = ""; $("clave").focus();
}
function mostrarError(id, e) {
  $(id).textContent = e ? (e instanceof TypeError ? "No hay conexión con el servicio." : e.message) : ""; $(id).hidden = !e;
}
// De dónde salió el modelo: va en todas las pantallas para no prometer de más. El límite de uso se lee sin tocar nada
function fichaModelo(m) {
  if (m.medido_con === "sin_modelo") return { corto: "Sin modelo: el resultado lo pones tú", filas: [["info", "Las fotos se guardan, pero nadie las analiza", "Confirma cada una como sana o con moho"]] };
  const filas = [["info", { pan_publico: "Aprendió con fotos públicas de pan, no de panetón", paneton: "Se midió con fotos de panetones que no vio al aprender", sin_medir: "Todavía no se ha medido" }[m.medido_con], "Es un modelo de prueba"]];
  if (m.recall_moho != null) filas.push(["meta", `Detectó ${pct(m.recall_moho)} de los casos con moho`, `En ${m.fotos_de_prueba} fotos de prueba${m.medido_con === "pan_publico" ? " de pan" : ""}`]);
  filas.push(["alerta", "No lo uses para decidir si un panetón se puede comer o vender", "Esa decisión es de una persona"]);
  return { corto: "Modelo de prueba: no decide si se come o se vende", filas };
}
function ponerFicha(m) {
  const { corto, filas } = fichaModelo(m), nota = $("ficha"), s = crear("summary"), e = etiqueta("nada", corto, "info"), g = crear("div", "", "globo"), ul = crear("ul", "", "avisos");
  e.append(icono("abajo")); s.append(e); ul.append(...filas.map(f => { const li = crear("li"); li.append(aviso(...f)); return li; })); g.append(ul); nota.replaceChildren(s, g);
  // La etiqueta se abre hasta ser el texto completo
  nota.ontoggle = () => { if (!nota.open) return; const a = e.getBoundingClientRect(), b = g.getBoundingClientRect(); mover(g, [{ clipPath: `inset(0 ${Math.max(0, b.width - a.width)}px ${Math.max(0, b.height - a.height)}px 0 round 13px)`, transform: `translateY(${a.top - b.top}px)`, opacity: .4 }, { clipPath: "inset(0 0 0 0 round 16px)", transform: "none", opacity: 1 }]); };
}
addEventListener("click", e => document.querySelectorAll(".nota-modelo[open]").forEach(n => { if (!n.contains(e.target)) n.open = false; }));
addEventListener("keydown", e => { if (e.key === "Escape") document.querySelectorAll(".nota-modelo[open]").forEach(n => n.open = false); });
// iniciar(modelo) arranca cada pantalla cuando la clave es buena
function pedirClave(iniciar) {
  const entrar = async () => {
    const m = await api("modelo");
    sessionStorage.setItem("clave", clave); $("entrada").hidden = true; $("app").hidden = false; marcarMenu();
    await iniciar(m);
  };
  $("entrada").onsubmit = e => {
    e.preventDefault(); clave = $("clave").value.trim(); mostrarError("error-entrada");
    entrar().catch(err => { $("entrada").hidden = false; $("app").hidden = true; mostrarError("error-entrada", err); });
  };
  if (clave) entrar().catch(e => { salir(); mostrarError("error-entrada", e); }); else $("entrada").hidden = false;
}
// --- Menú y tema, iguales en todas las pantallas ---
const oscuro = () => (document.documentElement.dataset.tema || (matchMedia("(prefers-color-scheme: dark)").matches ? "oscuro" : "claro")) === "oscuro";
const nombrarTema = () => document.querySelectorAll("[data-tema-texto]").forEach(e => e.textContent = oscuro() ? "Tema claro" : "Tema oscuro");
const guardar = (k, v) => { try { localStorage.setItem(k, v); } catch { /* sin almacenamiento: dura mientras la página siga abierta */ } };
const leer = k => { try { return localStorage.getItem(k); } catch { return null; } };
function cambiarTema() { const t = document.documentElement.dataset.tema = oscuro() ? "claro" : "oscuro"; nombrarTema(); guardar("tema", t); }
document.querySelectorAll("[data-hacer]").forEach(b => b.onclick = () => {
  const que = b.dataset.hacer;
  if (que === "salir") return salir();
  if (que === "tema") return document.startViewTransition && !SIN_MOVIMIENTO.matches ? void document.startViewTransition(cambiarTema) : cambiarTema();
  guardar("sin-" + que, document.body.classList.toggle("sin-" + que) ? "1" : "");
});
for (const lado of ["lateral", "derecha"]) if (leer("sin-" + lado)) document.body.classList.add("sin-" + lado);
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", nombrarTema); nombrarTema();
const AQUI = location.pathname.split("/").pop() || ".";
document.querySelectorAll("[data-pagina]").forEach(e => e.textContent = document.title.split(" · ")[0]);
document.querySelectorAll(".lateral nav a, .inferior a").forEach(a => { if (a.getAttribute("href") === AQUI) a.setAttribute("aria-current", "page"); });
// La selección del menú se desliza desde la pantalla anterior
function marcarMenu() {
  const previa = sessionStorage.getItem("pantalla"); sessionStorage.setItem("pantalla", AQUI);
  document.querySelectorAll(".lateral nav, .inferior").forEach(nav => {
    const actual = nav.querySelector("[aria-current]"); if (!actual || actual.querySelector(".marcador")) return;
    const m = crear("span", "", "marcador"), de = [...nav.querySelectorAll("a")].find(a => a.getAttribute("href") === previa); actual.prepend(m);
    if (de && de !== actual) { const a = de.getBoundingClientRect(), b = actual.getBoundingClientRect(); mover(m, [{ transform: `translate(${a.left - b.left}px, ${a.top - b.top}px)` }, { transform: "none" }], 360); }
  });
}
// Una foto chica se abre hasta verse grande, y vuelve a su lugar al cerrarla
let origenFoto = null;
function ampliar(chica, texto) {
  const d = $("ampliada"), g = d.querySelector("img"); origenFoto = chica; g.src = chica.src; d.querySelector("p").textContent = texto; d.showModal();
  morfar(g, chica.getBoundingClientRect(), 320);
}
if ($("ampliada")) {
  const d = $("ampliada"), g = d.querySelector("img");
  const cerrar = () => {
    const a = g.getBoundingClientRect(), b = origenFoto?.isConnected ? origenFoto.getBoundingClientRect() : null;
    const m = b?.width && mover(g, [{ transformOrigin: "0 0", transform: "none" }, { transformOrigin: "0 0", transform: `translate(${b.left - a.left}px, ${b.top - a.top}px) scale(${b.width / a.width}, ${b.height / a.height})` }], 220);
    if (m) m.onfinish = m.oncancel = () => d.close(); else d.close();
  };
  d.addEventListener("cancel", e => { e.preventDefault(); cerrar(); }); d.addEventListener("click", cerrar);
}
