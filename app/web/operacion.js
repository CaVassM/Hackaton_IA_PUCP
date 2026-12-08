/* ChecaYA · ingreso, asistente, órdenes, reporte y ajustes del fundo.
   Se carga después de app.js y usa sus utilidades ($, esc, leer, guardar, api, D, rol, render…).
   Regla de producto: la app propone; la decisión final es del profesional. Las órdenes nacen en borrador. */
"use strict";

/* ------------------------------------------------------------------ sesión e ingreso */
const sesion = () => leer("sesion", null);
const sesionActiva = () => !!sesion();
const enModoPrivado = () => (sesion() || {}).modo === "privado" && !!leer("token", null);
let ESTADO_SRV = null;
async function estadoServidor() {
  if (ESTADO_SRV || !CON_SERVIDOR) return ESTADO_SRV || { ia: "local", privado_disponible: false };
  try { ESTADO_SRV = await (await fetch(api("estado"), { cache: "no-store" })).json(); } catch (e) { ESTADO_SRV = { ia: "local", privado_disponible: false }; }
  return ESTADO_SRV;
}

/* Passkey del propio equipo (Face ID, Windows Hello o huella): desbloquea la clave del modo privado guardada aquí. */
const b64u = buf => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const deB64u = s => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), c => c.charCodeAt(0));
const azar = n => crypto.getRandomValues(new Uint8Array(n));
async function rostroDisponible() {
  try { return !!(window.PublicKeyCredential && isSecureContext && await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable()); }
  catch (e) { return false; }
}
async function activarRostro(token) {
  const cred = await navigator.credentials.create({ publicKey: {
    challenge: azar(32), rp: { name: "ChecaYA" },
    user: { id: azar(16), name: "fundo@checaya", displayName: ROLES[rol || "jefe"].nombre },
    pubKeyCredParams: [{ type: "public-key", alg: -7 }, { type: "public-key", alg: -257 }],
    authenticatorSelection: { authenticatorAttachment: "platform", userVerification: "required", residentKey: "preferred" },
    timeout: 60000 } });
  guardar("rostro", { id: b64u(cred.rawId), token, desde: new Date().toISOString() });
}
async function verificarRostro() {
  const r = leer("rostro", null);
  if (!r) throw new Error("sin-registro");
  await navigator.credentials.get({ publicKey: { challenge: azar(32), timeout: 60000, userVerification: "required",
    allowCredentials: [{ type: "public-key", id: deB64u(r.id) }] } });
  return r.token;
}

async function entrar(modo, token) {
  const antes = D && D.modo;
  if (modo === "privado") guardar("token", token);
  else try { localStorage.removeItem("token"); } catch (e) { /* nada */ }
  guardar("sesion", { modo, desde: new Date().toISOString() });
  if (CON_SERVIDOR && (!D || antes !== modo)) {           // el pronóstico depende del modo
    D = null; cargando = true; calculando();
    try { await cargar(false); } catch (e) { aviso("No se pudo cargar el pronóstico: " + e.message); }
    cargando = false;
  }
  const ir = rol ? "#/inicio" : "#/portada";
  if (location.hash === ir) render(); else location.hash = ir;
}
function salir() {
  ["sesion", "token", "ultimo", "chat"].forEach(k => { try { localStorage.removeItem(k); sessionStorage.removeItem(k); } catch (e) { /* nada */ } });
  location.hash = "#/ingreso"; location.reload();
}

const CARA = `<svg viewBox="0 0 120 120" class="cara" aria-hidden="true"><path d="M20 38V26a6 6 0 0 1 6-6h12M82 20h12a6 6 0 0 1 6 6v12M100 82v12a6 6 0 0 1-6 6H82M38 100H26a6 6 0 0 1-6-6V82"/>
  <circle cx="47" cy="52" r="3.5"/><circle cx="73" cy="52" r="3.5"/><path d="M60 52v14h-5M48 78c7 6 17 6 24 0"/></svg>`;
PANT.ingreso = async () => {
  $("#tabbar").hidden = true;
  P.innerHTML = `<section class="ingreso">
    <div class="ing-marca"><img src="icon.svg" alt=""><span>Checa<b>YA</b></span></div>
    <p class="ing-lema">Checa hoy en la tarde, decide la madrugada.</p>
    <button class="escaner" id="rostro" aria-label="Ingresar con rostro">${CARA}<span class="barrido"></span></button>
    <p class="ing-estado" id="ingEstado" aria-live="polite">Ingresa con tu rostro o huella</p>
    <div class="ing-acciones">
      <button class="btn alba" id="btnRostro">Ingresar con rostro</button>
      <button class="btn fantasma" id="btnClave">Usar clave</button>
      <form id="formClave" class="clave" hidden><label for="clave">Clave del fundo</label>
        <div class="fila-clave"><input id="clave" type="password" autocomplete="current-password" required placeholder="••••••••"><button class="btn alba" type="submit">Entrar</button></div></form>
      <button class="btn demo" id="btnDemo">Entrar en modo demostración</button>
    </div>
    <p class="ing-nota" id="ingNota">La demostración usa estaciones ficticias. Las del fundo solo con rostro o clave.</p>
  </section>`;
  const est = await estadoServidor(), puede = await rostroDisponible(), reg = leer("rostro", null);
  const st = $("#ingEstado"); if (!st) return;
  const escaner = $("#rostro");
  if (!est.privado_disponible) $("#ingNota").textContent = "Este equipo solo tiene la demostración: aún no están cargadas las estaciones del fundo.";
  const pedirClave = msg => { $("#formClave").hidden = false; $("#clave").focus(); if (msg) st.textContent = msg; };
  const conRostro = async () => {
    if (!puede || !reg) {                        // sin lector o primera vez: muestra la lectura y pide la clave
      escaner.classList.add("leyendo"); st.textContent = "Buscando un rostro registrado…";
      await new Promise(r => setTimeout(r, 1400)); escaner.classList.remove("leyendo");
      return pedirClave(puede ? "Primera vez en este equipo: entra con tu clave y activa el rostro para la próxima."
        : "Este equipo no tiene lector de rostro o huella disponible. Usa tu clave.");
    }
    escaner.classList.add("leyendo"); st.textContent = "Mira a la cámara o pon tu huella…";
    try { const token = await verificarRostro(); escaner.classList.replace("leyendo", "ok"); st.textContent = "Identidad verificada";
      setTimeout(() => entrar("privado", token), 450); }
    catch (e) { escaner.classList.remove("leyendo"); st.textContent = "No se verificó. Intenta otra vez o usa tu clave."; }
  };
  escaner.onclick = conRostro; $("#btnRostro").onclick = conRostro;
  $("#btnClave").onclick = () => pedirClave("");
  $("#btnDemo").onclick = () => { escaner.classList.add("ok"); st.textContent = "Modo demostración"; setTimeout(() => entrar("demo"), 250); };
  $("#formClave").onsubmit = async ev => {
    ev.preventDefault();
    const clave = $("#clave").value.trim(); st.textContent = "Verificando…";
    try {
      const r = await fetch(api("sesion"), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ clave }) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || !j.ok) { st.textContent = "Clave incorrecta."; $("#clave").select(); return; }
      if (puede && !reg) {
        st.textContent = "¿Activar el ingreso con rostro en este equipo?";
        $(".ing-acciones").innerHTML = `<button class="btn alba" id="si">Sí, activar rostro o huella</button><button class="btn fantasma" id="no">Ahora no</button>`;
        $("#si").onclick = async () => { try { await activarRostro(clave); toast("Rostro activado en este equipo"); } catch (e) { toast("No se activó: " + (e.name || e.message)); } entrar("privado", clave); };
        $("#no").onclick = () => entrar("privado", clave);
      } else entrar("privado", clave);
    } catch (e) { st.textContent = "Sin conexión con el servidor."; }
  };
};

/* ------------------------------------------------------------------ costos y contactos (Perfil) */
const COSTOS_CAMPOS = [["jornal", "Jornal por aplicador (S/)", 60], ["aplicadores", "Aplicadores por turno", 24],
  ["hectareas", "Hectáreas por estación en una madrugada", 10], ["insumo_ha", "Insumo por ha y aplicación (S/)", 180],
  ["perdida_humedad", "Insumo que se pierde con humedad alta (0 a 1)", 0.5]];
const costos = () => Object.fromEntries(COSTOS_CAMPOS.map(([k, , d]) => [k, leer("costos", {})[k] ?? (k === "aplicadores" ? leer("aplicadores", d) : d)]));
const contactos = () => Object.assign({ sanidad: "", riego: "", rrhh: "" }, leer("contactos", {}));
const soles = n => "S/ " + Math.round(n).toLocaleString("es-PE");
/* WhatsApp a un número si el área lo tiene; si no, WhatsApp elige el contacto. */
const waA = (texto, area) => { const n = (contactos()[area] || "").replace(/\D/g, ""); return `https://wa.me/${n}?text=${encodeURIComponent(texto)}`; };

function perfilExtra() {
  const c = costos(), k = contactos(), s = sesion() || {};
  return `<details id="costos"><summary>Costos del fundo</summary>
      <p class="nota" style="margin:8px 0">Supuestos para estimar cuánto cuesta reprogramar o aplicar igual. Cámbialos por los del fundo.</p>
      <div class="formulario">${COSTOS_CAMPOS.map(([id, t]) => `<label>${t}<input type="number" step="any" min="0" data-costo="${id}" value="${c[id]}"></label>`).join("")}</div></details>
    <details><summary>Contactos de WhatsApp</summary>
      <p class="nota" style="margin:8px 0">Número con código de país (51…). Vacío: WhatsApp te deja elegir el chat.</p>
      <div class="formulario">${Object.entries(DESTINOS).map(([id, t]) => `<label>${t}<input type="tel" inputmode="tel" data-contacto="${id}" value="${esc(k[id])}" placeholder="51987654321"></label>`).join("")}</div></details>
    <details><summary>Seguridad y sesión</summary><div class="formulario">
      <p class="nota">Sesión: <b>${s.modo === "privado" ? "estaciones del fundo" : "demostración"}</b>${leer("rostro", null) ? " · rostro o huella activo en este equipo" : ""}.</p>
      ${s.modo === "privado" && !leer("rostro", null) ? '<button class="btn borde" id="activarRostro">Activar ingreso con rostro o huella</button>' : ""}
      ${leer("rostro", null) ? '<button class="btn borde" id="quitarRostro">Quitar el rostro de este equipo</button>' : ""}
      <button class="btn borde" id="cerrarSesion">Cerrar sesión</button></div></details>
    <a class="btn borde" href="#/confianza">¿Cuánto acierta el modelo?</a>`;
}
function perfilExtraEventos() {
  P.querySelectorAll("[data-costo]").forEach(i => i.onchange = () => {
    const c = leer("costos", {}); c[i.dataset.costo] = Math.max(0, +i.value || 0); guardar("costos", c);
    if (i.dataset.costo === "aplicadores") guardar("aplicadores", Math.max(1, Math.round(+i.value) || 24));
    toast("Costos guardados"); });
  P.querySelectorAll("[data-contacto]").forEach(i => i.onchange = () => { const k = contactos(); k[i.dataset.contacto] = i.value.replace(/[^\d+]/g, ""); guardar("contactos", k); toast("Contacto guardado"); });
  const a = $("#activarRostro"); if (a) a.onclick = async () => {
    if (!await rostroDisponible()) return toast("Este navegador no permite rostro o huella aquí.");
    try { await activarRostro(leer("token", "")); toast("Rostro activado"); render(); } catch (e) { toast("No se activó: " + (e.name || e.message)); } };
  const q = $("#quitarRostro"); if (q) q.onclick = () => { try { localStorage.removeItem("rostro"); } catch (e) { /* nada */ } toast("Rostro quitado"); render(); };
  $("#cerrarSesion").onclick = salir;
}

/* ------------------------------------------------------------------ órdenes */
const EST_ORDEN = { borrador: "Por aprobar", aprobada: "Aprobada", enviada: "Enviada", confirmada: "Confirmada", cerrada: "Cerrada", descartada: "Descartada" };
async function apiJSON(ruta, cuerpo) {
  const r = await fetch(api(ruta), cuerpo ? { method: "POST", headers: { "Content-Type": "application/json", ...cabeceras() }, body: JSON.stringify(cuerpo) }
    : { headers: cabeceras(), cache: "no-store" });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || "Error " + r.status);
  return j;
}
const quien = () => ROLES[rol || "jefe"].nombre;
async function crearOrden(destino, instruccion, estacion, origen) {
  return apiJSON("ordenes", { destino, instruccion, estacion: estacion || null, origen: origen || "app", quien: quien() });
}
const moverOrden = (id, estado) => apiJSON("ordenes/" + id, { estado, quien: quien() });
function textoOrden(o) {
  return [`*ChecaYA · Orden para ${o.destino_nombre}*`, `Madrugada del ${fecha(o.dia, true)}${o.estacion ? " · " + o.estacion : ""}`, "",
    o.instruccion, "", `Aprobada por: ${quien()}`, "Responder *CONFIRMADO* al recibir."].join("\n");
}
function tarjetaOrden(o, compacta) {
  const pasos = { borrador: [["aprobada", "Aprobar", "alba"], ["descartada", "Descartar", "fantasma"]],
    aprobada: [["enviar", "Enviar por WhatsApp", "wa"], ["descartada", "Descartar", "fantasma"]],
    enviada: [["confirmada", "Confirmaron", "alba"], ["cerrada", "Cerrar", "fantasma"]], confirmada: [["cerrada", "Cerrar", "alba"]] }[o.estado] || [];
  return `<article class="orden e-${o.estado}" data-orden="${o.id}">
    <header><b>${esc(o.destino_nombre)}</b><span class="chip-est ${o.estado}">${EST_ORDEN[o.estado]}</span></header>
    ${o.estacion ? `<p class="nota">${esc(o.estacion)}</p>` : ""}<p class="instr">${esc(o.instruccion)}</p>
    ${compacta ? "" : `<ol class="linea-tiempo">${o.historial.map(h => `<li><span>${EST_ORDEN[h.estado]}</span> ${esc(h.quien)} · ${hora(h.cuando)}</li>`).join("")}</ol>`}
    ${pasos.length ? `<div class="pasos">${pasos.map(([a, t, c]) => a === "enviar"
      ? `<a class="btn wa mini" data-enviar="${o.id}" href="${waA(textoOrden(o), o.destino)}" target="_blank" rel="noopener">${ico(WA)}${t}</a>`
      : `<button class="btn ${c} mini" data-mover="${o.id}" data-a="${a}">${t}</button>`).join("")}</div>` : ""}
    ${o.origen === "asistente" && o.estado === "borrador" ? '<p class="nota ia">Propuesta del asistente: revisa antes de aprobar.</p>' : ""}
  </article>`;
}
function eventosOrdenes(raiz, alCambiar) {
  raiz.querySelectorAll("[data-mover]").forEach(b => b.onclick = async () => {
    b.disabled = true;
    try { await moverOrden(b.dataset.mover, b.dataset.a); toast("Orden: " + EST_ORDEN[b.dataset.a].toLowerCase()); alCambiar(); }
    catch (e) { toast(e.message); b.disabled = false; } });
  raiz.querySelectorAll("[data-enviar]").forEach(a => a.addEventListener("click", async () => {
    try { await moverOrden(a.dataset.enviar, "enviada"); setTimeout(alCambiar, 300); } catch (e) { toast(e.message); } }));
}
function sugerenciaOrden(destino) {
  const malas = D.estaciones.filter(e => e.estado !== "ok"), nombres = malas.map(e => e.nombre).join(", ");
  if (!malas.length) return "Mantener el plan de madrugada en todas las estaciones.";
  return { sanidad: `Reprogramar o ajustar la aplicación de madrugada en ${nombres}. Usar la mejor ventana de cada estación.`,
    riego: `Revisar el fertirriego en ${nombres}: con humedad alta la planta absorbe cerca de la mitad.`,
    rrhh: `Prever cuadrilla extra para cerrar la aplicación antes de las 11:00 en ${nombres}.` }[destino];
}
PANT.ordenes = async () => {
  P.innerHTML = cielo("alba", `<h1>Órdenes</h1><p class="sub">ChecaYA prepara; tú apruebas y envías. Nada sale sin tu visto bueno.</p>`) +
    `<div class="cuerpo"><div id="contador" class="contador"></div>
      <button class="btn alba" id="nueva">+ Nueva orden</button>
      <form id="formOrden" class="bloque form-orden" hidden>
        <div class="capas" role="group" aria-label="Para quién">${Object.entries(DESTINOS).map(([k, v], i) => `<button type="button" data-dest="${k}" aria-pressed="${i === 0}">${v}</button>`).join("")}</div>
        <label>Estación<select id="ordEst"><option value="">Todo el fundo</option>${D.estaciones.map(e => `<option>${esc(e.nombre)}</option>`).join("")}</select></label>
        <label>Instrucción<textarea id="ordTxt" rows="3" maxlength="400" required>${esc(sugerenciaOrden("sanidad"))}</textarea></label>
        <button class="btn alba" type="submit">Guardar como borrador</button></form>
      <div id="lista"><p class="nota">Cargando…</p></div>
      <a class="btn borde" href="#/reporte">Ver el reporte del día</a></div>`;
  let destino = "sanidad";
  const cargarLista = async () => {
    let ordenes = [];
    try { ordenes = (await apiJSON("ordenes?dia=" + D.dia)).ordenes; } catch (e) { $("#lista").innerHTML = `<p class="nota">${esc(e.message)}</p>`; return; }
    const lista = $("#lista"); if (!lista) return;
    const n = k => ordenes.filter(o => o.estado === k).length;
    $("#contador").innerHTML = ["borrador", "aprobada", "enviada", "confirmada"].map(k => `<span class="chip-est ${k}"><b>${n(k)}</b> ${EST_ORDEN[k]}</span>`).join("");
    const activas = ordenes.filter(o => !["cerrada", "descartada"].includes(o.estado)), cerradas = ordenes.filter(o => ["cerrada", "descartada"].includes(o.estado));
    lista.innerHTML = ordenes.length ? activas.map(o => tarjetaOrden(o)).join("") +
      (cerradas.length ? `<details class="cerradas"><summary>${cerradas.length} cerradas o descartadas</summary>${cerradas.map(o => tarjetaOrden(o, true)).join("")}</details>` : "")
      : `<div class="vacio"><p><b>Sin órdenes para esta madrugada.</b></p><p class="nota">Créalas aquí, desde una estación o pídeselas al asistente: «avisa a Sanidad».</p></div>`;
    eventosOrdenes(lista, cargarLista);
  };
  $("#nueva").onclick = () => { const f = $("#formOrden"); f.hidden = !f.hidden; };
  P.querySelectorAll("[data-dest]").forEach(b => b.onclick = () => { destino = b.dataset.dest;
    P.querySelectorAll("[data-dest]").forEach(x => x.setAttribute("aria-pressed", x === b)); $("#ordTxt").value = sugerenciaOrden(destino); });
  $("#formOrden").onsubmit = async ev => { ev.preventDefault();
    try { await crearOrden(destino, $("#ordTxt").value, $("#ordEst").value); $("#formOrden").hidden = true; toast("Orden guardada como borrador"); cargarLista(); }
    catch (e) { toast(e.message); } };
  cargarLista();
};

/* ------------------------------------------------------------------ reporte del día (imprimible) */
PANT.reporte = async () => {
  $("#tabbar").hidden = true;
  const n = D.conteo, total = D.estaciones.length, [titulo, detalle] = titular(n, total);
  P.innerHTML = `<div class="barra-rep no-imprimir"><a class="volver" href="#/ordenes">‹ Volver</a>
      <button class="btn alba mini" id="imprimir">Imprimir o guardar PDF</button></div>
    <article class="reporte" id="rep"><header><img src="icon.svg" alt=""><div><h1>Reporte de madrugada</h1>
      <p>ChecaYA · ${esc(fecha(D.dia, true))}, de 3 a 9 a. m.</p></div></header>
      <p class="rep-meta">Calculado el ${hora(D.generado)} con el GFS y nuestro modelo ${esc(D.modelo)} (celdas de 3 km). ${D.modo === "demo" ? "Estaciones de demostración." : "Estaciones del fundo."}</p>
      <section><h2>${esc(titulo)}</h2>${detalle ? `<p>${esc(detalle[0].toUpperCase() + detalle.slice(1))}.</p>` : ""}
        <table><tr><th>Estación</th><th>Estado</th><th>Mejor ventana</th><th>Lluvia</th><th>Humedad</th><th>Viento</th><th>Confianza</th></tr>
        ${D.estaciones.map(e => { const w = mejorVentana(e.barra), v = e.variables;
          return `<tr><td>${esc(e.nombre)}</td><td><span class="chip-est ${e.estado}">${TXT[e.estado]}</span></td><td>${w ? `${w.desde}–${horaTxt(w.hasta)}` : "Sin ventana"}</td>
            <td>${v.lluvia.valor} mm</td><td>${v.humedad.valor} %</td><td>${v.viento.valor} km/h</td><td>${e.confianza.nivel}</td></tr>`; }).join("")}</table></section>
      <section id="repCostos"><h2>Costos estimados</h2><p class="nota">Calculando…</p></section>
      <section id="repOrdenes"><h2>Órdenes del día</h2><p class="nota">Cargando…</p></section>
      <section><h2>Acciones sugeridas · ${esc(ROLES[rol || "jefe"].nombre)}</h2><ul>${D.estaciones.filter(e => e.estado !== "ok").map(e =>
        `<li><b>${esc(e.nombre)}:</b> ${tareasDe(rol || "jefe", e).map(a => esc(a[0] + ": " + a[1].toLowerCase())).join("; ")}.</li>`).join("") || "<li>Mantener el plan en todas las estaciones.</li>"}</ul></section>
      <section class="firma"><h2>Decisión final del profesional</h2>
        <p>☐ Aplicar según plan &nbsp; ☐ Ajustar horario &nbsp; ☐ Reprogramar</p>
        <div class="lineas"><span>Nombre y firma del Jefe de Fundo</span><span>Hora</span></div></section>
      <footer>Humedad, temperatura y viento: modelo de downscaling del equipo (21 U-Net + ridge, los mismos pesos de Kaggle). Lluvia: GFS en cada estación.
        Umbrales: testimonio de un supervisor de campo, por validar. ChecaYA sugiere; decide el profesional.</footer></article>
    <div class="acciones no-imprimir cuerpo"><a class="btn wa" href="${waA(resumenDia(), "sanidad")}" target="_blank" rel="noopener">${ico(WA)}Enviar el resumen por WhatsApp</a>
      <button class="btn borde" id="repCsv">Descargar datos para Power BI o Excel</button></div>`;
  $("#imprimir").onclick = () => print();
  $("#repCsv").onclick = descargarCSV;
  try {
    const c = await apiJSON("costos", { costos: costos() });
    $("#repCostos").innerHTML = `<h2>Costos estimados</h2><div class="duelo"><div><span class="nota">Reprogramar (cuadrilla extra)</span><b>${soles(c.total_reprogramar_soles)}</b></div>
      <div><span class="nota">Aplicar igual (insumo en riesgo)</span><b>${soles(c.total_insumo_en_riesgo_soles)}</b></div></div>
      <p class="nota">${c.aplicadores_extra ? `+${c.aplicadores_extra} aplicadores sobre ${c.aplicadores_normales}; ${c.horas_utiles_promedio} h útiles de 7. ` : ""}${esc(c.nota)}</p>`;
  } catch (e) { $("#repCostos").innerHTML = `<h2>Costos estimados</h2><p class="nota">${esc(e.message)}</p>`; }
  try {
    const o = (await apiJSON("ordenes?dia=" + D.dia)).ordenes;
    $("#repOrdenes").innerHTML = `<h2>Órdenes del día</h2>` + (o.length ? `<table><tr><th>Área</th><th>Instrucción</th><th>Estado</th></tr>${o.map(x =>
      `<tr><td>${esc(x.destino_nombre)}</td><td>${esc(x.instruccion)}</td><td>${EST_ORDEN[x.estado]}</td></tr>`).join("")}</table>` : `<p class="nota">Sin órdenes registradas.</p>`);
  } catch (e) { $("#repOrdenes").innerHTML = `<h2>Órdenes del día</h2><p class="nota">${esc(e.message)}</p>`; }
};

/* ------------------------------------------------------------------ asistente */
const SUGERENCIAS = ["¿Se aplica mañana?", "¿Cuánto cuesta reprogramar?", "Avisa a Sanidad", "Genera el reporte del día"];
const historial = () => { try { return JSON.parse(sessionStorage.getItem("chat") || "[]"); } catch (e) { return []; } };
const guardarHist = h => { try { sessionStorage.setItem("chat", JSON.stringify(h.slice(-40))); } catch (e) { /* nada */ } };
const md = t => esc(t).replace(/\*(.+?)\*/g, "<b>$1</b>").replace(/\n/g, "<br>");
function tarjeta(t) {
  const punto = e => `<i class="punto ${e}"></i>`;
  if (t.tipo === "resumen") return `<div class="tarjeta"><div class="t-cab">Semáforo · ${esc(fecha(t.dia))}</div>
    <ul class="t-lista">${t.estaciones.map(e => `<li>${punto(e.estado)}<b>${esc(e.nombre)}</b><span>${VERBO[e.estado]}${e.ventana ? " · " + esc(e.ventana) : ""}</span></li>`).join("")}</ul>
    <a class="t-acc" href="#/inicio">Ver Mañana</a></div>`;
  if (t.tipo === "estacion") return `<div class="tarjeta"><div class="t-cab">${punto(t.estado)}${esc(t.nombre)} · ${TXT[t.estado]}</div>
    <div class="t-cifras"><span><b>${t.humedad} %</b>humedad</span><span><b>${t.lluvia} mm</b>lluvia</span><span><b>${t.viento}</b>km/h</span><span><b>${t.tmin} °C</b>mín.</span></div>
    <p class="nota">${t.ventana ? "Mejor ventana: " + esc(t.ventana) : "Sin ventana buena antes de las 9"}</p><a class="t-acc" href="#/estacion/${esc(t.id)}">Abrir estación</a></div>`;
  if (t.tipo === "costos") return `<div class="tarjeta"><div class="t-cab">Costos estimados</div>
    <div class="duelo"><div><span class="nota">Reprogramar</span><b>${soles(t.total_reprogramar_soles)}</b></div><div><span class="nota">Insumo en riesgo</span><b>${soles(t.total_insumo_en_riesgo_soles)}</b></div></div>
    <a class="t-acc" href="#/perfil">Ajustar supuestos</a></div>`;
  if (t.tipo === "orden") return `<div class="tarjeta t-orden">${tarjetaOrden(t.orden, true)}</div>`;
  if (t.tipo === "ordenes") return `<div class="tarjeta"><div class="t-cab">Órdenes del día</div><ul class="t-lista">${t.ordenes.map(o =>
    `<li><span class="chip-est ${o.estado}">${EST_ORDEN[o.estado]}</span><b>${esc(o.destino_nombre)}</b></li>`).join("") || "<li>Sin órdenes</li>"}</ul><a class="t-acc" href="#/ordenes">Ir a Órdenes</a></div>`;
  if (t.tipo === "reporte") return `<div class="tarjeta"><div class="t-cab">Reporte del día listo</div><p class="nota">Semáforo, costos, órdenes y tu firma.</p><a class="t-acc" href="#/reporte">Ver reporte</a></div>`;
  return "";
}
let pensando = false;
PANT.asistente = async () => {
  P.classList.add("lleno");
  const est = await estadoServidor(), h = historial();
  if (location.hash !== "#/asistente") return;
  const nombre = ROLES[rol || "jefe"].nombre.split(" ")[0];
  P.innerHTML = `<section class="asis ${h.length ? "" : "vacio-chat"}">
    <header class="asis-cab"><span class="asis-titulo"><img src="icon.svg" alt="">ChecaYA <small>${est.ia === "claude" ? "con Claude" : "modo local"}</small></span>
      <button class="icono" id="nuevoChat" aria-label="Nueva conversación" title="Nueva conversación">${ico('<path d="M12 5v14M5 12h14"/>')}</button></header>
    <div class="asis-msgs" id="msgs" aria-live="polite">
      <div class="asis-hola"><img src="icon.svg" alt=""><h1>¿Qué decidimos hoy, ${esc(nombre)}?</h1>
        <p>Pronóstico a 3 km, costos, órdenes y reporte. Tú tienes la última palabra.</p></div>
      ${h.map(m => burbujaChat(m)).join("")}</div>
    <form class="asis-entrada" id="formChat">
      <div class="caja"><textarea id="txtChat" rows="1" placeholder="Pregunta o pide una acción…" aria-label="Mensaje para el asistente"></textarea>
        <div class="caja-pie"><button class="enviar" type="submit" aria-label="Enviar">${ico('<path d="M12 19V5M6 11l6-6 6 6"/>')}</button></div></div>
      <div class="chips">${SUGERENCIAS.map(s => `<button type="button" class="chip" data-sug="${esc(s)}">${esc(s)}</button>`).join("")}</div>
      <p class="asis-nota">Las órdenes quedan en borrador hasta que las apruebes.</p></form></section>`;
  const msgs = $("#msgs"), txt = $("#txtChat");
  msgs.scrollTop = msgs.scrollHeight;
  const ajustar = () => { txt.style.height = "auto"; txt.style.height = Math.min(120, txt.scrollHeight) + "px"; };
  txt.oninput = ajustar;
  txt.onkeydown = ev => { if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); $("#formChat").requestSubmit(); } };
  $("#nuevoChat").onclick = () => { guardarHist([]); render(); };
  P.querySelectorAll("[data-sug]").forEach(b => b.onclick = () => { txt.value = b.dataset.sug; $("#formChat").requestSubmit(); });
  eventosOrdenes(msgs, () => toast("Revisa la orden en Órdenes"));
  $("#formChat").onsubmit = async ev => {
    ev.preventDefault();
    const m = txt.value.trim(); if (!m || pensando) return;
    pensando = true; txt.value = ""; ajustar();
    const hist = historial(); hist.push({ rol: "user", texto: m }); guardarHist(hist);
    $(".asis").classList.remove("vacio-chat");
    msgs.insertAdjacentHTML("beforeend", burbujaChat({ rol: "user", texto: m }) + `<div class="msg ia" id="pensando"><span class="puntos"><i></i><i></i><i></i></span></div>`);
    msgs.scrollTop = msgs.scrollHeight;
    try {
      const r = await apiJSON("agente", { mensaje: m, historial: hist.slice(0, -1).map(x => ({ rol: x.rol, texto: x.texto })), costos: costos(), rol: rol || "jefe" });
      const nuevo = { rol: "ia", texto: r.texto, tarjetas: r.tarjetas, motor: r.motor, aviso: r.aviso };
      const h2 = historial(); h2.push(nuevo); guardarHist(h2);
      $("#pensando").outerHTML = burbujaChat(nuevo);
    } catch (e) {
      $("#pensando").outerHTML = `<div class="msg ia"><p>No pude responder: ${esc(e.message)}. Revisa la conexión e inténtalo otra vez.</p></div>`;
    }
    pensando = false;
    eventosOrdenes(msgs, () => toast("Revisa la orden en Órdenes"));
    msgs.scrollTop = msgs.scrollHeight;
  };
  if (!h.length) setTimeout(() => txt.focus({ preventScroll: true }), 50);
};
function burbujaChat(m) {
  if (m.rol === "user") return `<div class="msg tu"><p>${esc(m.texto)}</p></div>`;
  return `<div class="msg ia"><p>${md(m.texto)}</p>${(m.tarjetas || []).map(tarjeta).join("")}
    ${m.aviso ? `<p class="nota">${esc(m.aviso)}</p>` : ""}<div class="msg-acc"><button class="icono" data-copiar="${esc(m.texto)}" onclick="copiar(this.dataset.copiar)" aria-label="Copiar">${ico('<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>')}</button>
    <span class="motor">${m.motor === "claude" ? "Claude" : "Local"}</span></div></div>`;
}
