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
    <img class="ing-logo" src="logo.svg" alt="ChecaYA">
    <p class="ing-lema">Decide hoy la aplicación de mañana.</p>
    <button class="escaner" id="rostro" aria-label="Ingresar con rostro">${CARA}<span class="barrido"></span></button>
    <p class="ing-estado" id="ingEstado" aria-live="polite">Rostro o huella</p>
    <div class="ing-acciones">
      <button class="btn alba" id="btnRostro">Ingresar con rostro</button>
      <button class="btn fantasma" id="btnClave">Usar clave</button>
      <form id="formClave" class="clave" hidden><label for="clave">Clave del fundo</label>
        <div class="fila-clave"><input id="clave" type="password" autocomplete="current-password" required placeholder="••••••••"><button class="btn alba" type="submit">Entrar</button></div></form>
      <button class="btn demo" id="btnDemo">Entrar en modo demostración →</button>
    </div>
    <p class="ing-nota" id="ingNota">${ico('<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>')}Estaciones del fundo protegidas</p>
  </section>`;
  const est = await estadoServidor(), puede = await rostroDisponible(), reg = leer("rostro", null);
  const st = $("#ingEstado"); if (!st) return;
  const escaner = $("#rostro");
  if (!est.privado_disponible) $("#ingNota").lastChild.textContent = "Versión de demostración";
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
/* En la versión en línea (sin disco en el servidor) las órdenes viven en este equipo, con las mismas reglas. */
const SIG_ORDEN = { borrador: ["aprobada", "descartada"], aprobada: ["enviada", "descartada"], enviada: ["confirmada", "cerrada"], confirmada: ["cerrada"], cerrada: [], descartada: [] };
const ordLocales = () => leer("ordenes_equipo", []);
function ordenLocal(ruta, c) {
  const L = ordLocales(), ahora = new Date().toISOString(), q = String((c && c.quien) || quien()).slice(0, 40);
  const limpio = t => String(t || "").split(/\s+/).filter(Boolean).join(" ").slice(0, 400);
  if (!c) { const dia = new URLSearchParams(ruta.split("?")[1] || "").get("dia");
    return { ordenes: L.filter(o => !dia || o.dia === dia).sort((a, b) => b.creada.localeCompare(a.creada)) }; }
  let o;
  if (ruta === "ordenes") {
    const destino = DESTINOS[c.destino] ? c.destino : "sanidad", instruccion = limpio(c.instruccion);
    if (!instruccion) throw new Error("La orden necesita una instrucción.");
    o = { id: Array.from(azar(4), x => x.toString(16).padStart(2, "0")).join(""), dia: D.dia, destino, destino_nombre: DESTINOS[destino],
      estacion: c.estacion ? String(c.estacion).slice(0, 60) : null, instruccion, estado: "borrador", origen: c.origen || "app",
      creada: ahora, historial: [{ estado: "borrador", cuando: ahora, quien: q }] };
    L.push(o);
  } else {
    o = L.find(x => x.id === ruta.split("/")[1]);
    if (!o) throw new Error("No existe esa orden.");
    if (c.instruccion != null) {
      if (!["borrador", "aprobada"].includes(o.estado)) throw new Error("Solo se edita una orden que aún no se envía.");
      const t = limpio(c.instruccion); if (!t) throw new Error("La orden necesita una instrucción.");
      if (t !== o.instruccion) { o.instruccion = t; o.historial.push({ estado: o.estado, cuando: ahora, quien: q, nota: "editada" }); }
    } else if (c.estado !== o.estado) {
      if (!(SIG_ORDEN[o.estado] || []).includes(c.estado)) throw new Error(`Una orden ${o.estado} no puede pasar a ${c.estado}.`);
      o.estado = c.estado; o.historial.push({ estado: c.estado, cuando: ahora, quien: q });
    }
  }
  guardar("ordenes_equipo", L.slice(-300));
  return o;
}
async function apiJSON(ruta, cuerpo) {
  const enEquipo = CON_SERVIDOR && (await estadoServidor()).ordenes_en_equipo;
  if (enEquipo && ruta.startsWith("ordenes")) return ordenLocal(ruta, cuerpo);
  if (enEquipo && ruta === "agente") cuerpo = { ...cuerpo, ordenes: ordLocales() };
  const r = await fetch(api(ruta), cuerpo ? { method: "POST", headers: { "Content-Type": "application/json", ...cabeceras() }, body: JSON.stringify(cuerpo) }
    : { headers: cabeceras(), cache: "no-store" });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || "Error " + r.status);
  if (enEquipo && ruta === "agente" && Array.isArray(j.ordenes)) guardar("ordenes_equipo", j.ordenes);
  return j;
}
const quien = () => ROLES[rol || "jefe"].nombre;
const ORD = {};                              // órdenes ya pintadas, por id (para la hoja de WhatsApp)
const vibrar = ms => { try { navigator.vibrate && navigator.vibrate(ms); } catch (e) { /* nada */ } };

/* ------------------------------------------------------------------ hoja de WhatsApp: a quién, vista previa y seguimiento */
function cerrarHoja() { const h = $("#hojaWA"); if (h) { h.classList.add("sale"); setTimeout(() => h.remove(), 220); } }
function hojaWA({ texto, area = "sanidad", orden = null, alEnviar = null, alTerminar = null }) {
  $("#hojaWA") && $("#hojaWA").remove();
  const el = document.createElement("div");
  el.className = "hwa-fondo"; el.id = "hojaWA";
  el.innerHTML = `<div class="hwa" role="dialog" aria-modal="true" aria-labelledby="hwTit"><div class="asa"></div>
    <header class="hwa-cab"><span class="wa-ico">${ico(WA)}</span><div><h2 id="hwTit">Enviar por WhatsApp</h2>
      <p>${orden ? "Orden para " + esc(orden.destino_nombre) : "Resumen de la madrugada"}</p></div>
      <button class="icono" data-cerrar aria-label="Cerrar">${ico('<path d="M6 6l12 12M18 6L6 18"/>')}</button></header>
    <div id="hwPaso1" class="hwa-cuerpo">
      <div class="capas" role="group" aria-label="Para quién">${Object.entries(DESTINOS).map(([a, t]) => `<button type="button" data-area="${a}" aria-pressed="${a === area}">${t}</button>`).join("")}</div>
      <label class="tel">${ico('<path d="M5 4h4l2 5-3 2a11 11 0 0 0 5 5l2-3 5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2"/>')}
        <input id="hwTel" type="tel" inputmode="tel" autocomplete="tel" placeholder="Número (51 987 654 321)" aria-label="Número de WhatsApp"></label>
      <p class="tel-nota" id="hwNota"></p>
      <div class="wa-chat"><div class="wa-burbuja">${burbuja(texto).replace(/\n/g, "<br>")}<span class="wa-hora">${new Date().toLocaleTimeString("es-PE", { hour: "numeric", minute: "2-digit" })} ✓✓</span></div></div>
      <a class="btn wa-btn" id="hwAbrir" target="_blank" rel="noopener">${ico(WA)}Abrir WhatsApp y enviar</a></div>
    <div id="hwPaso2" class="hwa-cuerpo listo" hidden>
      <div class="sello">${ico('<path d="M5 12l5 5 9-10"/>')}</div>
      <h3>${orden ? "Enviado. ¿Ya respondieron?" : "Listo en WhatsApp"}</h3>
      <p class="nota">${orden ? "Cuando contesten <b>CONFIRMADO</b>, márcalo y queda registrado." : "El mensaje quedó escrito en el chat."}</p>
      ${orden ? '<button class="btn alba" id="hwConf">Respondieron CONFIRMADO</button><button class="btn fantasma" data-cerrar>Aún no</button>' : '<button class="btn alba" data-cerrar>Listo</button>'}
    </div></div>`;
  $(".phone").append(el);
  const tel = $("#hwTel"), abrir = $("#hwAbrir"), nota = $("#hwNota");
  const pintar = () => {
    const n = tel.value.replace(/\D/g, "");
    abrir.href = `https://wa.me/${n.length >= 8 ? n : ""}?text=${encodeURIComponent(texto)}`;
    nota.textContent = n.length >= 8 ? `Se abrirá el chat con +${n}` : "Sin número: WhatsApp te deja elegir el chat";
  };
  const elegir = a => { area = a; tel.value = contactos()[a] || ""; el.querySelectorAll("[data-area]").forEach(b => b.setAttribute("aria-pressed", b.dataset.area === a)); pintar(); };
  el.querySelectorAll("[data-area]").forEach(b => b.onclick = () => elegir(b.dataset.area));
  tel.oninput = pintar;
  tel.onchange = () => { const k = contactos(); k[area] = tel.value.replace(/[^\d]/g, ""); guardar("contactos", k); };
  const cerrar = () => { cerrarHoja(); alTerminar && alTerminar(); };
  el.addEventListener("click", ev => { if (ev.target === el || ev.target.closest("[data-cerrar]")) cerrar(); });
  el.addEventListener("keydown", ev => { if (ev.key === "Escape") cerrar(); });
  abrir.addEventListener("click", async () => {
    tel.onchange();
    try { if (alEnviar) await alEnviar(); } catch (e) { toast(e.message); }
    vibrar(20);
    setTimeout(() => { $("#hwPaso1").hidden = true; $("#hwPaso2").hidden = false; }, 350);
  });
  const conf = $("#hwConf");
  if (conf) conf.onclick = async () => {
    try { if (orden) { const o = ORD[orden.id] || orden; if (o.estado !== "enviada") await moverOrden(o.id, "enviada").catch(() => {}); await moverOrden(o.id, "confirmada"); }
      vibrar([20, 40, 20]); toast("Confirmado y registrado ✓"); }
    catch (e) { toast(e.message); }
    cerrar();
  };
  elegir(area);
  requestAnimationFrame(() => el.classList.add("abierta"));
  setTimeout(() => abrir.focus({ preventScroll: true }), 300);
}
async function crearOrden(destino, instruccion, estacion, origen) {
  return apiJSON("ordenes", { destino, instruccion, estacion: estacion || null, origen: origen || "app", quien: quien() });
}
const moverOrden = (id, estado) => apiJSON("ordenes/" + id, { estado, quien: quien() });
function textoOrden(o) {
  return [`*ChecaYA · Orden para ${o.destino_nombre}*`, `Madrugada del ${fecha(o.dia, true)}${o.estacion ? " · " + o.estacion : ""}`, "",
    o.instruccion, "", `Aprobada por: ${quien()}`, "Responder *CONFIRMADO* al recibir."].join("\n");
}
function tarjetaOrden(o, compacta) {
  const pasos = { borrador: [["aprobada", "Aprobar", "alba"], ["editar", "Editar", "fantasma"], ["descartada", "Descartar", "fantasma"]],
    aprobada: [["enviar", "Enviar por WhatsApp", "wa"], ["editar", "Editar", "fantasma"], ["descartada", "Descartar", "fantasma"]],
    enviada: [["confirmada", "Confirmaron", "alba"], ["recordar", "Recordar", "fantasma"], ["cerrada", "Cerrar", "fantasma"]],
    confirmada: [["cerrada", "Cerrar", "alba"]] }[o.estado] || [];
  const ult = o.historial[o.historial.length - 1], min = Math.round((Date.now() - new Date(ult.cuando)) / 60000);
  const espera = o.estado === "enviada" && min >= 30 ? `<p class="nota alerta">Sin confirmar hace ${min < 120 ? min + " min" : Math.round(min / 60) + " h"}: recuérdales o reasigna.</p>` : "";
  ORD[o.id] = o;
  const etapas = ["borrador", "aprobada", "enviada", "confirmada", "cerrada"], k = etapas.indexOf(o.estado);
  const area = { sanidad: "🧪", riego: "💧", rrhh: "👷" }[o.destino] || "📋";
  return `<article class="orden e-${o.estado}" data-orden="${o.id}">
    <header><span class="o-ico" aria-hidden="true">${area}</span><div class="o-tit"><b>${esc(o.destino_nombre)}</b>${o.estacion ? `<small>${esc(o.estacion)}</small>` : "<small>Todo el fundo</small>"}</div>
      <span class="chip-est ${o.estado}">${EST_ORDEN[o.estado]}</span></header>
    ${o.estado === "descartada" ? "" : `<ol class="etapas" aria-label="Avance: ${EST_ORDEN[o.estado]}">${["Aprobada", "Enviada", "Confirmada", "Cerrada"].map((t, i) => `<li class="${i + 1 <= k ? "hecho" : ""} ${i + 1 === k + 1 ? "sigue" : ""}"><i></i><span>${t}</span></li>`).join("")}</ol>`}
    <p class="instr">${esc(o.instruccion)}</p>
    ${compacta ? "" : `<details class="historial"><summary>Historial · ${o.historial.length}</summary><ol class="linea-tiempo">${o.historial.map(h => `<li><span>${h.nota === "editada" ? "Editada" : EST_ORDEN[h.estado]}</span> ${esc(h.quien)} · ${hora(h.cuando)}</li>`).join("")}</ol></details>`}
    ${espera}${pasos.length ? `<div class="pasos">${pasos.map(([a, t, c]) => a === "enviar"
      ? `<button class="btn wa mini" data-enviar="${o.id}">${ico(WA)}Enviar</button>`
      : a === "recordar" ? `<button class="btn fantasma mini" data-recordar="${o.id}">${ico(WA)}${t}</button>`
      : a === "editar" ? `<button class="btn fantasma mini" data-editar="${o.id}" aria-label="Editar">${ico('<path d="M4 20h4L19 9l-4-4L4 16z"/>')}</button>`
      : a === "descartada" ? `<button class="btn fantasma mini" data-mover="${o.id}" data-a="descartada" aria-label="Descartar">${ico('<path d="M6 6l12 12M18 6L6 18"/>')}</button>`
      : `<button class="btn ${c} mini" data-mover="${o.id}" data-a="${a}">${t}</button>`).join("")}</div>` : ""}
    ${o.origen === "asistente" && o.estado === "borrador" ? '<p class="nota ia">✨ Propuesta del asistente</p>' : ""}
  </article>`;
}
function eventosOrdenes(raiz, alCambiar) {
  raiz.querySelectorAll("[data-mover]").forEach(b => b.onclick = async () => {
    b.disabled = true;
    try { await moverOrden(b.dataset.mover, b.dataset.a); toast("Orden: " + EST_ORDEN[b.dataset.a].toLowerCase()); alCambiar(); }
    catch (e) { toast(e.message); b.disabled = false; } });
  raiz.querySelectorAll(".orden .instr").forEach(t => t.onclick = () => t.classList.toggle("abierta"));
  raiz.querySelectorAll("[data-enviar]").forEach(b => b.onclick = () => { const o = ORD[b.dataset.enviar];
    hojaWA({ texto: textoOrden(o), area: o.destino, orden: o, alEnviar: () => moverOrden(o.id, "enviada"), alTerminar: alCambiar }); });
  raiz.querySelectorAll("[data-recordar]").forEach(b => b.onclick = () => { const o = ORD[b.dataset.recordar];
    hojaWA({ texto: "*Recordatorio*\n" + textoOrden(o), area: o.destino, orden: o, alTerminar: alCambiar }); });
  raiz.querySelectorAll("[data-editar]").forEach(b => b.onclick = () => {
    const art = b.closest(".orden"), p = art.querySelector(".instr");
    p.outerHTML = `<div class="editor"><textarea rows="4" maxlength="400" aria-label="Instrucción">${esc(p.textContent)}</textarea>
      <div class="pasos"><button class="btn alba mini" data-guardar>Guardar cambios</button><button class="btn fantasma mini" data-cancelar>Cancelar</button></div></div>`;
    art.querySelector(".pasos:not(.editor .pasos)").hidden = true;
    const ta = art.querySelector(".editor textarea"); ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length);
    art.querySelector("[data-cancelar]").onclick = alCambiar;
    art.querySelector("[data-guardar]").onclick = async () => {
      try { await apiJSON("ordenes/" + b.dataset.editar, { instruccion: ta.value, quien: quien() }); toast("Orden editada"); alCambiar(); }
      catch (e) { toast(e.message); } };
  });
}
function sugerenciaOrden(destino) {
  const malas = D.estaciones.filter(e => e.estado !== "ok"), nombres = malas.map(e => e.nombre).join(", ");
  if (!malas.length) return "Mantener el plan de madrugada en todas las estaciones.";
  return { sanidad: `Reprogramar o ajustar la aplicación de madrugada en ${nombres}. Usar la mejor ventana de cada estación.`,
    riego: `Revisar el fertirriego en ${nombres}: con humedad alta la planta absorbe cerca de la mitad.`,
    rrhh: `Prever cuadrilla extra para cerrar la aplicación antes de las 11:00 en ${nombres}.` }[destino];
}
PANT.ordenes = async () => {
  P.innerHTML = cielo("alba", `<h1>Órdenes</h1><p class="sub">Tú apruebas. ChecaYA envía y hace el seguimiento.</p>`) +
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
  const pre = JSON.parse(sessionStorage.getItem("borradorOrden") || "null");
  if (pre) { sessionStorage.removeItem("borradorOrden"); $("#formOrden").hidden = false; $("#ordTxt").value = pre.instruccion;
    if (pre.estacion) $("#ordEst").value = pre.estacion; $("#ordTxt").focus(); }
  const cargarLista = async () => {
    let ordenes = [];
    try { ordenes = (await apiJSON("ordenes?dia=" + D.dia)).ordenes; } catch (e) { $("#lista").innerHTML = `<p class="nota">${esc(e.message)}</p>`; return; }
    const lista = $("#lista"); if (!lista) return;
    const n = k => ordenes.filter(o => o.estado === k).length;
    $("#contador").innerHTML = ["borrador", "aprobada", "enviada", "confirmada"].map(k => `<span class="chip-est ${k}"><b>${n(k)}</b> ${EST_ORDEN[k]}</span>`).join("");
    const activas = ordenes.filter(o => !["cerrada", "descartada"].includes(o.estado)), cerradas = ordenes.filter(o => ["cerrada", "descartada"].includes(o.estado));
    lista.innerHTML = ordenes.length ? activas.map(o => tarjetaOrden(o)).join("") +
      (cerradas.length ? `<details class="cerradas"><summary>${cerradas.length} cerradas o descartadas</summary>${cerradas.map(o => tarjetaOrden(o, true)).join("")}</details>` : "")
      : `<div class="vacio"><span aria-hidden="true">📋</span><p><b>Sin órdenes todavía</b></p><p class="nota">Pídele al asistente «avisa a Sanidad».</p><a class="btn alba mini" href="#/asistente">Abrir el asistente</a></div>`;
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
        ${D.estaciones.map(e => { const w = mejorVentana(e), v = e.variables;
          return `<tr><td>${esc(e.nombre)}</td><td><span class="chip-est ${e.estado}">${TXT[e.estado]}</span></td><td>${w ? (w.desde === w.hasta ? horaTxt(w.desde) : `${w.desde}–${horaTxt(w.hasta)}`) : e.estado === "cri" ? "Sin ventana segura" : "Sin ventana"}</td>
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
    <div class="acciones no-imprimir cuerpo"><button class="btn wa" id="repWa">${ico(WA)}Enviar el resumen por WhatsApp</button>
      <button class="btn borde" id="repCsv">Descargar datos para Power BI o Excel</button></div>`;
  $("#imprimir").onclick = () => print();
  $("#repCsv").onclick = descargarCSV;
  $("#repWa").onclick = () => hojaWA({ texto: resumenDia(), area: "sanidad" });
  const poner = (id, html) => { const el = $(id); if (el) el.innerHTML = html; };   // quizá ya se salió del reporte
  try {
    const c = await apiJSON("costos", { costos: costos() });
    poner("#repCostos", `<h2>Costos estimados</h2><div class="duelo"><div><span class="nota">Reprogramar (cuadrilla extra)</span><b>${soles(c.total_reprogramar_soles)}</b></div>
      <div><span class="nota">Aplicar igual (insumo en riesgo)</span><b>${soles(c.total_insumo_en_riesgo_soles)}</b></div></div>
      <p class="nota">${c.aplicadores_extra ? `+${c.aplicadores_extra} aplicadores sobre ${c.aplicadores_normales}; ${c.horas_utiles_promedio} h útiles de 7. ` : ""}${esc(c.nota)}</p>`);
  } catch (e) { poner("#repCostos", `<h2>Costos estimados</h2><p class="nota">${esc(e.message)}</p>`); }
  try {
    const o = (await apiJSON("ordenes?dia=" + D.dia)).ordenes;
    poner("#repOrdenes", `<h2>Órdenes del día</h2>` + (o.length ? `<table><tr><th>Área</th><th>Instrucción</th><th>Estado</th></tr>${o.map(x =>
      `<tr><td>${esc(x.destino_nombre)}</td><td>${esc(x.instruccion)}</td><td>${EST_ORDEN[x.estado]}</td></tr>`).join("")}</table>` : `<p class="nota">Sin órdenes registradas.</p>`));
  } catch (e) { poner("#repOrdenes", `<h2>Órdenes del día</h2><p class="nota">${esc(e.message)}</p>`); }
};

/* ------------------------------------------------------------------ asistente */
const SUGERENCIAS = [["🌙", "¿Se aplica mañana?"], ["💸", "¿Cuánto cuesta reprogramar?"], ["📲", "Avisa a Sanidad"], ["📄", "Genera el reporte del día"]];
const historial = () => { try { return JSON.parse(sessionStorage.getItem("chat") || "[]"); } catch (e) { return []; } };
const guardarHist = h => { try { sessionStorage.setItem("chat", JSON.stringify(h.slice(-40))); } catch (e) { /* nada */ } };
const md = t => esc(t).replace(/\*(.+?)\*/g, "<b>$1</b>").replace(/\n/g, "<br>");
function tarjeta(t) {
  const punto = e => `<i class="punto ${e}"></i>`;
  if (t.tipo === "resumen") return `<div class="tarjeta"><div class="t-cab">Semáforo · ${esc(fecha(t.dia))}</div>
    <ul class="t-lista">${t.estaciones.map(e => `<li>${punto(e.estado)}<b>${esc(e.nombre)}</b><span>${VERBO[e.estado]}${e.ventana ? " · " + esc(e.ventana) : e.estado === "cri" ? " · sin ventana segura" : ""}</span></li>`).join("")}</ul>
    <a class="t-acc" href="#/inicio">Ver Mañana</a></div>`;
  if (t.tipo === "estacion") return `<div class="tarjeta"><div class="t-cab">${punto(t.estado)}${esc(t.nombre)} · ${TXT[t.estado]}</div>
    <div class="t-cifras"><span><b>${t.humedad} %</b>humedad</span><span><b>${t.lluvia} mm</b>lluvia</span><span><b>${t.viento}</b>km/h</span><span><b>${t.tmin} °C</b>mín.</span></div>
    ${t.barra ? `<div class="t-tira" aria-label="Hora por hora">${t.barra.filter(b => b.h <= 9).map(b => `<span class="e-${b.e}"><i></i>${b.h}</span>`).join("")}</div>` : ""}
    <p class="nota">${t.ventana ? "Mejor ventana: " + esc(t.ventana) : t.estado === "cri" ? "Sin ventana segura antes de las 9" : "Sin ventana buena antes de las 9"}</p><a class="t-acc" href="#/estacion/${esc(t.id)}">Abrir estación</a></div>`;
  if (t.tipo === "costos") return `<div class="tarjeta"><div class="t-cab">Costos estimados</div>
    <div class="duelo"><div><span class="nota">Reprogramar</span><b>${soles(t.total_reprogramar_soles)}</b></div><div><span class="nota">Insumo en riesgo</span><b>${soles(t.total_insumo_en_riesgo_soles)}</b></div></div>
    <a class="t-acc" href="#/perfil">Ajustar supuestos</a></div>`;
  if (t.tipo === "orden") return `<div class="tarjeta t-orden">${tarjetaOrden(t.orden, true)}</div>`;
  if (t.tipo === "ordenes") return `<div class="tarjeta"><div class="t-cab">Órdenes del día</div><ul class="t-lista">${t.ordenes.map(o =>
    `<li><span class="chip-est ${o.estado}">${EST_ORDEN[o.estado]}</span><b>${esc(o.destino_nombre)}</b></li>`).join("") || "<li>Sin órdenes</li>"}</ul><a class="t-acc" href="#/ordenes">Ir a Órdenes</a></div>`;
  if (t.tipo === "barras") { const max = Math.max(1, ...t.filas.map(f => Math.abs(+f.valor)));
    return `<div class="tarjeta"><div class="t-cab">${esc(t.titulo)}</div><ul class="t-barras">${t.filas.map(f =>
      `<li><span>${esc(f.nombre)}</span><i class="b-${f.estado}" style="--w:${Math.max(6, Math.round(Math.abs(+f.valor) / max * 100))}%"></i><b>${f.valor} ${esc(t.unidad)}</b></li>`).join("")}</ul></div>`; }
  if (t.tipo === "whatsapp") return `<div class="tarjeta t-wa"><div class="t-cab">${ico(WA)}Resumen listo para WhatsApp</div>
    <div class="wa-burbuja mini">${burbuja(resumenDia()).replace(/\n/g, "<br>")}</div>
    <button class="btn wa mini" data-wa-resumen="${esc(t.area || "sanidad")}">${ico(WA)}Elegir a quién y enviar</button></div>`;
  if (t.tipo === "confianza") return `<div class="tarjeta"><div class="t-cab">¿Cuánto confiar?</div>
    <div class="duelo"><div><span class="nota">ChecaYA</span><b>${t.aciertos}%</b><small>aciertos · error ${t.error_t} °C</small></div>
      <div class="gris"><span class="nota">GFS corregido</span><b>${t.aciertos_gfs}%</b><small>aciertos · error ${t.error_t_gfs} °C</small></div></div>
    <ul class="t-lista">${t.estaciones.map(e => `<li><b>${esc(e.nombre)}</b><span>Confianza ${esc(e.nivel)}</span></li>`).join("")}</ul></div>`;
  if (t.tipo === "enlace") return `<a class="tarjeta t-enlace" href="${esc(t.href)}"><span>${ico('<path d="M9 4 3 6v14l6-2 6 2 6-2V4l-6 2z"/><path d="M9 4v14M15 6v14"/>')}</span>
    <div><b>${esc(t.titulo)}</b><small>${esc(t.detalle)}</small></div><em>›</em></a>`;
  if (t.tipo === "reporte") return `<div class="tarjeta"><div class="t-cab">Reporte del día listo</div><p class="nota">Semáforo, costos, órdenes y tu firma.</p><a class="t-acc" href="#/reporte">Ver reporte</a></div>`;
  return "";
}
let pensando = false;
const PUNTOS = `<div class="msg ia" id="pensando"><span class="puntos"><i></i><i></i><i></i></span></div>`;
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
        <p>Pregunta, estima o manda órdenes.</p></div>
      ${h.map((m, i) => burbujaChat(i === h.length - 1 ? m : { ...m, sugerencias: [] })).join("")}</div>
    <form class="asis-entrada" id="formChat">
      <div class="caja"><textarea id="txtChat" rows="1" placeholder="Pregunta o pide una acción…" aria-label="Mensaje para el asistente"></textarea>
        <div class="caja-pie"><button class="enviar" type="submit" aria-label="Enviar">${ico('<path d="M12 19V5M6 11l6-6 6 6"/>')}</button></div></div>
      <div class="chips inicio-chips">${SUGERENCIAS.map(([i, s]) => `<button type="button" class="chip" data-sug="${esc(s)}"><span aria-hidden="true">${i}</span>${esc(s)}</button>`).join("")}</div>
      <p class="asis-nota">Nada sale sin tu aprobación.</p></form></section>`;
  const msgs = $("#msgs"), txt = $("#txtChat");
  if (pensando) msgs.insertAdjacentHTML("beforeend", PUNTOS);
  msgs.scrollTop = msgs.scrollHeight;
  const ajustar = () => { txt.style.height = "auto"; txt.style.height = Math.min(120, txt.scrollHeight) + "px"; };
  txt.oninput = ajustar;
  txt.onkeydown = ev => { if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); $("#formChat").requestSubmit(); } };
  $("#nuevoChat").onclick = () => { guardarHist([]); render(); };
  $(".asis").addEventListener("click", ev => {
    const s = ev.target.closest("[data-sug]"); if (s) { txt.value = s.dataset.sug; $("#formChat").requestSubmit(); return; }
    const w = ev.target.closest("[data-wa-resumen]"); if (w) hojaWA({ texto: resumenDia(), area: w.dataset.waResumen });
  });
  eventosOrdenes(msgs, () => toast("Revisa la orden en Órdenes"));
  $("#formChat").onsubmit = async ev => {
    ev.preventDefault();
    const m = txt.value.trim(); if (!m || pensando) return;
    pensando = true; txt.value = ""; ajustar();
    const hist = historial(); hist.push({ rol: "user", texto: m }); guardarHist(hist);
    $(".asis").classList.remove("vacio-chat");
    msgs.insertAdjacentHTML("beforeend", burbujaChat({ rol: "user", texto: m }) + PUNTOS);
    msgs.scrollTop = msgs.scrollHeight;
    let nuevo = null, fallo = null;
    try {
      const r = await apiJSON("agente", { mensaje: m, historial: hist.slice(0, -1).map(x => ({ rol: x.rol, texto: x.texto })), costos: costos(), rol: rol || "jefe" });
      nuevo = { rol: "ia", texto: r.texto, tarjetas: r.tarjetas, motor: r.motor, aviso: r.aviso, sugerencias: r.sugerencias || [] };
      const h2 = historial();
      if (h2.length) { h2.push(nuevo); guardarHist(h2); }        // vacío: se empezó otra conversación mientras respondía
    } catch (e) { fallo = e; }
    pensando = false;
    if (!msgs.isConnected) {          // se salió de la pantalla mientras respondía: al volver se pinta desde el historial
      if (location.hash === "#/asistente") { render(); if (fallo) toast("No pude responder; inténtalo otra vez."); }
      return;
    }
    if (fallo) $("#pensando").outerHTML = `<div class="msg ia"><p>No pude responder: ${esc(fallo.message)}. Revisa la conexión e inténtalo otra vez.</p></div>`;
    else {
      msgs.querySelectorAll(".sigue-chips").forEach(x => x.remove());
      $("#pensando").outerHTML = burbujaChat(nuevo);
      escribir(msgs.lastElementChild);
    }
    eventosOrdenes(msgs, () => toast("Revisa la orden en Órdenes"));
    msgs.scrollTop = msgs.scrollHeight;
  };
  if (!h.length) setTimeout(() => txt.focus({ preventScroll: true }), 50);
};
function burbujaChat(m) {
  if (m.rol === "user") return `<div class="msg tu"><p>${esc(m.texto)}</p></div>`;
  return `<div class="msg ia"><p>${md(m.texto)}</p>${(m.tarjetas || []).map(tarjeta).join("")}
    ${m.aviso ? `<p class="nota">${esc(m.aviso)}</p>` : ""}<div class="msg-acc"><button class="icono" data-copiar="${esc(m.texto)}" onclick="copiar(this.dataset.copiar)" aria-label="Copiar">${ico('<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>')}</button>
    <span class="motor">${m.motor === "claude" ? "Claude" : "Local"}</span></div>
    ${m.sugerencias && m.sugerencias.length ? `<div class="sigue-chips">${m.sugerencias.map(x => `<button type="button" class="chip" data-sug="${esc(x)}">${esc(x)}</button>`).join("")}</div>` : ""}</div>`;
}

/* La respuesta aparece palabra por palabra y luego sus tarjetas (sin animación si el sistema la reduce). */
function escribir(el) {
  if (!el || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const p = el.querySelector("p"); if (!p) return;
  const nodos = [], w = document.createTreeWalker(p, NodeFilter.SHOW_TEXT);
  while (w.nextNode()) nodos.push(w.currentNode);
  let i = 0;
  nodos.forEach(n => {
    const f = document.createDocumentFragment();
    n.textContent.split(/(\s+)/).forEach(t => { if (!t) return;
      if (/^\s+$/.test(t)) { f.append(t); return; }
      const sp = document.createElement("span"); sp.className = "pal"; sp.style.animationDelay = (i++ * 28) + "ms"; sp.textContent = t; f.append(sp); });
    n.replaceWith(f);
  });
  el.querySelectorAll(".tarjeta, .msg-acc, .sigue-chips").forEach((t, k) => { t.classList.add("tarde"); t.style.animationDelay = (i * 28 + 120 + k * 90) + "ms"; });
}

/* ------------------------------------------------------------------ aviso del día (Mañana): así llega un aviso */
const claveAviso = () => `aviso:${D.modo}:${D.dia}`;
function avisoPropuesto() {
  const malas = D.estaciones.filter(e => e.estado !== "ok");
  if (!malas.length) return null;
  const lluvia = malas.filter(e => e.variables.lluvia.estado !== "ok"), hum = malas.filter(e => e.variables.humedad.estado !== "ok");
  const max = (l, k) => Math.max(...l.map(e => +e.variables[k].valor));
  const riesgo = [lluvia.length && `lluvia de hasta ${max(lluvia, "lluvia")} mm`, hum.length && `humedad alta sostenida (hasta ${max(hum, "humedad")} %)`]
    .filter(Boolean).join(" y ");
  const ventanas = malas.map(e => { const w = mejorVentana(e); return w ? `${e.nombre} ${tramo(w)}` : `${e.nombre} ${e.estado === "cri" ? "sin ventana segura" : "sin ventana"}`; });
  const todas = malas.length === D.estaciones.length, cri = malas.some(e => e.estado === "cri");
  return { titulo: cri ? "Reprogramar antes del amanecer" : "Revisar antes del amanecer",
    donde: todas ? `Las ${malas.length} estaciones` : malas.map(e => e.nombre).join(", "),
    cuando: `${cuando()}, de 3 a 9 a. m.`, riesgo: riesgo[0].toUpperCase() + riesgo.slice(1),
    tarea: cri ? "Reprogramar o aplicar solo en la mejor ventana" : "Confirmar la aplicación antes de las 3:00",
    acargo: "Sanidad, con la cuadrilla de aplicadores", estacion: malas.length === 1 ? malas[0].nombre : "",
    instruccion: `${sugerenciaOrden("sanidad")} Ventanas: ${ventanas.join("; ")}`.replace(/([^.])$/, "$1.") };
}
function avisoHTML() {
  const a = avisoPropuesto(); if (!a) return "";
  return `<section class="aviso-dia" id="avisoDia" aria-labelledby="avisoTit"><div class="aviso-cab"><h2 id="avisoTit">Así llega el aviso</h2><span>Por aprobar</span></div>
    <div class="aviso-hoja"><p class="aviso-tit">ChecaYA · ${esc(a.titulo)}</p>
      <dl>${[["📍", "Dónde", a.donde], ["🕒", "Cuándo", a.cuando], ["⚠️", "Riesgo", a.riesgo], ["✅", "Tarea", a.tarea]].map(([i, k, v]) => `<dt><span aria-hidden="true">${i}</span>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl></div>
    <div id="avisoAcc" class="aviso-acc"></div>
    </section>`;
}
async function avisoEventos() {
  const caja = $("#avisoAcc"); if (!caja) return;
  const a = avisoPropuesto(), estado = leer(claveAviso(), {});
  let o = null;
  if (estado.id) try { o = (await apiJSON("ordenes?dia=" + D.dia)).ordenes.find(x => x.id === estado.id) || null; } catch (e) { /* sin red: se muestra la propuesta */ }
  if (!$("#avisoAcc")) return;
  const pintar = html => { caja.innerHTML = html; };
  if (estado.descartado) {
    $("#avisoDia").classList.add("plegado");
    pintar(`<p class="nota">Aviso descartado por ti. <button class="enlace" id="avDeshacer">Deshacer</button></p>`);
    $("#avDeshacer").onclick = () => { guardar(claveAviso(), {}); render(); }; return;
  }
  if (!o || o.estado === "descartada") {
    pintar(`<button class="btn alba" id="avAprobar">Aprobar</button><button class="btn fantasma" id="avEditar">Editar</button><button class="btn fantasma" id="avDescartar">Descartar</button>`);
    $("#avAprobar").onclick = async ev => { ev.target.disabled = true;
      try { const n = await crearOrden("sanidad", a.instruccion, a.estacion, "aviso"); await moverOrden(n.id, "aprobada");
        guardar(claveAviso(), { id: n.id }); toast("Aviso aprobado: ya puedes enviarlo"); avisoEventos(); }
      catch (e) { toast(e.message); ev.target.disabled = false; } };
    $("#avEditar").onclick = () => { sessionStorage.setItem("borradorOrden", JSON.stringify({ instruccion: a.instruccion, estacion: a.estacion })); location.hash = "#/ordenes"; };
    $("#avDescartar").onclick = () => { guardar(claveAviso(), { descartado: true }); toast("Aviso descartado"); avisoEventos(); };
    return;
  }
  $("#avisoDia .aviso-cab span").textContent = EST_ORDEN[o.estado];
  $("#avisoDia").dataset.estado = o.estado;
  if (o.estado === "aprobada" || o.estado === "borrador") {
    pintar(`<button class="btn wa" id="avEnviar">${ico(WA)}Enviar a Sanidad</button><a class="btn fantasma" href="#/ordenes">Ver orden</a>`);
    $("#avEnviar").onclick = () => hojaWA({ texto: textoOrden(o), area: "sanidad", orden: o, alTerminar: avisoEventos,
      alEnviar: async () => { if (o.estado === "borrador") await moverOrden(o.id, "aprobada"); await moverOrden(o.id, "enviada"); o.estado = "enviada"; } });
  } else if (o.estado === "enviada") {
    pintar(`<p class="burbuja-espera">Enviado a Sanidad · esperando que respondan <b>CONFIRMADO</b></p>
      <button class="btn alba" id="avConf">Marcar como confirmado</button>
      <button class="btn fantasma" id="avRec">${ico(WA)}Recordar</button>`);
    $("#avRec").onclick = () => hojaWA({ texto: "*Recordatorio*\n" + textoOrden(o), area: "sanidad", orden: o, alTerminar: avisoEventos });
    $("#avConf").onclick = async () => { try { await moverOrden(o.id, "confirmada"); avisoEventos(); } catch (e) { toast(e.message); } };
  } else {
    pintar(`<p class="burbuja-ok"><small>Sanidad</small>Confirmado, vamos al lote ✓</p>
      ${o.estado === "confirmada" ? '<button class="btn fantasma" id="avCerrar">Cerrar el aviso</button>' : '<p class="nota">Aviso cerrado y registrado en Órdenes.</p>'}`);
    const c = $("#avCerrar"); if (c) c.onclick = async () => { try { await moverOrden(o.id, "cerrada"); avisoEventos(); } catch (e) { toast(e.message); } };
  }
}
