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
// Etiqueta de estado: color, ícono (o punto) y palabra, para que nunca dependa solo del color
function pastilla(clase, texto, nombre) {
  const p = crear("span", "", "pastilla " + clase); p.append(nombre ? icono(nombre) : crear("span", "", "punto"), crear("span", texto)); return p;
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
// De dónde salió el modelo: se muestra en todas las pantallas para no prometer de más
function fichaModelo(m) {
  if (m.medido_con === "sin_modelo") return "Prueba sin modelo: las fotos se guardan, pero nadie las analiza. El resultado lo pones tú al confirmarlas.";
  const origen = { pan_publico: "Aprendió y se midió con fotos públicas de pan, no de panetón",
                   paneton: "Se midió con fotos de panetones que no vio al aprender", sin_medir: "Todavía no se ha medido" }[m.medido_con];
  const cifra = m.recall_moho == null ? "" : `: detectó ${pct(m.recall_moho)} de los casos con moho en ${m.fotos_de_prueba} fotos de prueba`;
  return `Modelo de prueba. ${origen}${cifra}. No lo uses para decidir si un panetón se puede comer o vender.`;
}
// iniciar(modelo) arranca cada pantalla cuando la clave es buena
function pedirClave(iniciar) {
  const entrar = async () => {
    const m = await api("modelo");
    sessionStorage.setItem("clave", clave); $("entrada").hidden = true; $("app").hidden = false;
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
document.querySelectorAll("[data-hacer]").forEach(b => b.onclick = () => {
  if (b.dataset.hacer === "salir") return salir();
  const t = document.documentElement.dataset.tema = oscuro() ? "claro" : "oscuro"; nombrarTema();
  try { localStorage.setItem("tema", t); } catch { /* sin almacenamiento: dura mientras la página siga abierta */ }
});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", nombrarTema); nombrarTema();
const AQUI = location.pathname.split("/").pop() || ".";
document.querySelectorAll(".lateral nav a, .inferior a").forEach(a => { if (a.getAttribute("href") === AQUI) a.setAttribute("aria-current", "page"); });
