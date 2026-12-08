/* ChecaYA · app móvil (una sola página, sin librerías).
   Datos: ../api/pronostico y ../api/validacion del servidor (app/servidor.py). */
"use strict";
const $ = s => document.querySelector(s);
const P = $("#pantalla");
const esc = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const guardar = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* modo privado */ } };
const leer = (k, d) => { try { const v = localStorage.getItem(k); return v ? JSON.parse(v) : d; } catch (e) { return d; } };
const CON_SERVIDOR = location.protocol.startsWith("http");
const api = ruta => new URL("../api/" + ruta, location.href).href;

const TXT = { ok: "Óptimo", mod: "Moderado", cri: "Crítico", na: "Sin umbral" };
const VERBO = { ok: "Se aplica", mod: "Con cuidado", cri: "Reprogramar" };
const FORMA = {
  ok: '<circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/>',
  mod: '<path d="M12 3l10 18H2z"/><path d="M12 10v4M12 17.5v.1"/>',
  cri: '<path d="M8 2h8l6 6v8l-6 6H8l-6-6V8z"/><path d="M12 7v6M12 16.5v.1"/>',
  na: '<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>',
};
const ico = p => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${p}</svg>`;
const estado = k => `<span class="estado ${k}">${ico(FORMA[k])}${TXT[k]}</span>`;
const IV = {
  lluvia: '<path d="M7 15a4 4 0 0 1 0-8 5 5 0 0 1 10 1 3.5 3.5 0 0 1 0 7M8 18l-1 3M13 18l-1 3M18 18l-1 3"/>',
  humedad: '<path d="M12 3s6 7 6 11a6 6 0 0 1-12 0c0-4 6-11 6-11z"/>',
  viento: '<path d="M3 8h11a3 3 0 1 0-3-3M3 12h16a3 3 0 1 1-3 3M3 16h7"/>',
  dpv: '<path d="M4 18h16M6 18V9M12 18V5M18 18v-6"/>',
  temperatura: '<path d="M10 4a2 2 0 0 1 4 0v10a4 4 0 1 1-4 0z"/><path d="M12 9v6"/>',
};
const NOMBRE_VAR = { lluvia: "Lluvia", humedad: "Humedad", viento: "Viento", dpv: "DPV", temperatura: "Temperatura" };
const WA = '<path d="M3 21l1.7-5A9 9 0 1 1 8 19.3z"/><path d="M9 9c0 3 2.5 6 6 6l1-1.5-2-1-1 1c-1-.5-2-1.5-2.5-2.5l1-1-1-2z"/>';

/* Lo que hace cada perfil según el color. Textos de la entrevista; son propuestas a validar con el fundo. */
const ROLES = {
  jefe: { nombre: "Jefe de Fundo", detalle: "Recibe la alerta y avisa a Sanidad, Riego y RR. HH.", cta: "Coordinar al equipo", nota: "Lo ideal es avisar a RR. HH. y Logística con 24 horas.",
    cri: [["Sanidad", "Suspender la aplicación de madrugada o pasarla hasta las 11:00"], ["Riego", "Revisar riego y fertilizante"], ["RR. HH. y Logística", "Pedir cuadrilla extra o reprogramar el turno"]],
    mod: [["Sanidad", "Confirmar la aplicación antes de las 3:00"], ["Riego", "Evaluar la dosis de fertilizante"], ["RR. HH. y Logística", "Dejar un turno en espera"]],
    ok: [["Sanidad", "Mantener el plan"], ["Riego", "Mantener el plan de riego"], ["RR. HH. y Logística", "Mantener el turno"]] },
  riego: { nombre: "Supervisor de Riego", detalle: "Ajusta riego y fertilización según la humedad.", cta: "Ajustar el riego", nota: "Con humedad alta por 5 horas la planta casi no absorbe el fertilizante.",
    cri: [["Dosis de fertilizante", "Evaluar aplicar cerca de la mitad"], ["Turno de riego", "Reprogramar por lluvia o neblina"], ["Sectores", "Revisar primero los sectores que se anegan"]],
    mod: [["Dosis de fertilizante", "Evaluar reducir la dosis"], ["Turno de riego", "Revisar el horario"], ["Sectores", "Separar los sectores más húmedos"]],
    ok: [["Dosis de fertilizante", "Mantener la dosis"], ["Turno de riego", "Mantener el turno"], ["Sectores", "Sin cambios"]] },
};

/* Modo privado (estaciones reales): la clave llega una vez en la URL (?token=…), se guarda en este equipo y se borra
   de la barra de direcciones. Sin clave, el servidor entrega estaciones de demostración. */
const enURL = new URLSearchParams(location.search);
if (enURL.has("token")) {
  guardar("token", enURL.get("token")); guardar("sesion", { modo: "privado", desde: new Date().toISOString() });
  try { localStorage.removeItem("ultimo"); } catch (e) { /* modo privado del navegador */ }
  history.replaceState(null, "", location.pathname + location.hash);
}
const cabeceras = () => { const t = leer("token", null); return t ? { Authorization: "Bearer " + t } : {}; };

/* Si lo que marca el color es solo la lluvia, las acciones de riego no deben hablar de humedad. */
const soloLluvia = e => e.variables.humedad.estado === "ok" && e.variables.lluvia.estado !== "ok";
function tareasDe(perfil, e) {
  const t = ROLES[perfil][e.estado];
  if (!soloLluvia(e)) return t;
  if (perfil === "riego") return [["Turno de riego", "Revisar o reprogramar por la lluvia"],
    ["Fertilizante", "Confirmar en campo antes de aplicar si llueve"], ["Sectores", "Revisar primero los sectores que se anegan"]];
  return t.map(a => a[0] === "Riego" ? ["Riego", "Revisar el turno de riego por la lluvia"] : a);
}

let D = null;        // pronóstico en uso
let cargando = CON_SERVIDOR;    // el primer pronóstico todavía no llega
let V = null;        // comparación con estaciones
let rol = leer("rol", null);

/* ------------------------------------------------------------------ utilidades */
function fecha(iso, largo) {
  const d = new Date(iso + "T12:00:00");
  return d.toLocaleDateString("es-PE", largo ? { weekday: "long", day: "numeric", month: "long" } : { weekday: "short", day: "numeric", month: "short" });
}
const horaTxt = h => h === 0 ? "12 a. m." : h < 12 ? `${h} a. m.` : h === 12 ? "12 m." : `${h - 12} p. m.`;
const cuando = () => D.es_hoy ? "Hoy" : "Mañana";
const est = id => D.estaciones.find(e => e.id === id);
/* Posición para dibujar: la real si viene (modo privado); si no, el centro de su celda de 3 km. */
const posicion = e => e.lat != null ? [e.lat, e.lon] : [D.terreno.lat[e.celda[0]], D.terreno.lon[e.celda[1]]];
const hora = iso => new Date(iso).toLocaleString("es-PE", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
function toast(t) { const el = $("#toast"); el.textContent = t; el.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(() => el.hidden = true, 3000); }
function aviso(t, clase) { const b = $("#aviso"); b.hidden = !t; b.className = "aviso " + (clase || ""); b.textContent = t || ""; }

/* Mejor tramo seguido para aplicar entre 3 y 9 a. m.: primero horas en verde, si no hay, en ámbar.
   Si la estación está para reprogramar solo cuenta el verde (el tramo sin riesgo), aunque sea una sola hora. */
function mejorVentana(e) {
  const dentro = e.barra.filter(b => b.h <= 9), cri = e.estado === "cri";
  for (const acepta of cri ? [["ok"]] : [["ok"], ["ok", "mod"]]) {
    let mejor = null, ini = null;
    dentro.forEach((b, i) => {
      if (acepta.includes(b.e)) { if (ini === null) ini = i; const largo = i - ini + 1;
        if (!mejor || largo > mejor.largo) mejor = { ini, fin: i, largo }; }
      else ini = null;
    });
    if (mejor && mejor.largo >= (cri ? 1 : 2)) return { desde: dentro[mejor.ini].h, hasta: dentro[mejor.fin].h, i0: mejor.ini, i1: mejor.fin, tipo: acepta.length === 1 ? "ok" : "mod" };
  }
  return null;
}
const tramo = (w, de = "de ") => w.desde === w.hasta ? `a las ${horaTxt(w.desde)}` : `${de}${horaTxt(w.desde)} a ${horaTxt(w.hasta)}`;
const sinVentana = e => e.estado === "cri" ? "sin ventana segura" : "sin ventana buena";

async function cargar(refrescar) {
  const r = await fetch(api("pronostico" + (refrescar ? "?refrescar=1" : "")), { cache: "no-store", headers: cabeceras() });
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || "El servidor respondió " + r.status);
  D = j; guardar("ultimo", j);
  avisoDe(j);
}
function avisoDe(j) {
  if (j.modo === "privado") aviso((j.aviso ? j.aviso + " " : "") + "Modo privado: estaciones reales. No grabar ni compartir esta pantalla.", "ejemplo");
  else if (j.instantanea) aviso("");
  else aviso(j.aviso || "");
}

/* ------------------------------------------------------------------ textos para compartir */
function resumen(e) {
  const v = e.variables, R = ROLES[rol || "jefe"], w = mejorVentana(e);
  return [`*ChecaYA* · ${cuando()} ${fecha(D.dia)}`,
    `${e.nombre}: *${TXT[e.estado].toUpperCase()}*${w ? ` · mejor ventana ${tramo(w, "")}` : ""}`,
    `Lluvia ${v.lluvia.valor} mm · Humedad: ${v.humedad.detalle.toLowerCase()} · Viento máx. ${v.viento.valor} km/h · DPV ${v.dpv.valor} hPa`,
    `Acciones (${R.nombre}):`, ...tareasDe(rol || "jefe", e).map(a => `• ${a[0]}: ${a[1]}`),
    D.ejemplo ? "_EJEMPLO con datos de prueba, no es un pronóstico._" : "_Pronóstico de modelo a 3 km; confirmar en campo._"].join("\n");
}
function resumenDia() {
  return [`*ChecaYA* · ${cuando()} ${fecha(D.dia)}, de 3 a 9 a. m.`,
    ...D.estaciones.map(e => { const w = mejorVentana(e);
      return `${e.estado === "cri" ? "🔴" : e.estado === "mod" ? "🟡" : "🟢"} ${e.nombre}: ${VERBO[e.estado]}${w ? `, ${e.estado === "cri" ? "única ventana posible" : "mejor ventana"} ${tramo(w)}` : `, ${sinVentana(e)}`}`; }),
    D.ejemplo ? "_EJEMPLO con datos de prueba, no es un pronóstico._" : "_Pronóstico de modelo a 3 km; confirmar en campo._"].join("\n");
}
async function copiar(t) {
  try { await navigator.clipboard.writeText(t); toast("Resumen copiado"); } catch (e) { prompt("Copia el resumen:", t); }
}

/* ------------------------------------------------------------------ cielo y cordillera */
const CORDILLERA = `<svg class="cordillera" viewBox="0 0 390 120" preserveAspectRatio="none" aria-hidden="true">
  <path d="M0 120V78l34-20 26 12 38-44 22 18 18-10 30 30 28-22 20 8 40-42 26 28 22-12 30 30 24-14 32 26v54z" fill="#4A2D7C" opacity=".7"/>
  <path d="M98 26l14 16-8-2-6 6-6-8zM252 18l15 18-9-3-6 6-7-9z" fill="#F1EDF8" opacity=".9"/>
  <path d="M0 120V96l40-14 30 8 44-22 36 16 34-10 40 18 36-14 44 12 40-10 46 16v30z" fill="#2E1A50"/></svg>`;
function cielo(tipo, contenido) {
  let fondo = "";
  if (tipo === "tormenta") fondo = `<div class="gotas">${Array.from({ length: 22 }, (_, k) => `<i style="left:${(k * 47) % 100}%;animation-delay:-${((k * 37) % 100) / 100}s;animation-duration:${.8 + (k % 4) * .1}s"></i>`).join("")}</div>`;
  else fondo = `<div class="estrellas">${Array.from({ length: 16 }, (_, k) => `<i style="left:${55 + (k * 61) % 45}%;top:${4 + (k * 29) % 22}%"></i>`).join("")}</div>`;
  return `<header class="cielo ${tipo}"><div class="fondo">${fondo}${CORDILLERA}</div>${contenido}</header>`;
}

/* ------------------------------------------------------------------ mapa (imagen 70 × 35 del modelo) */
const RAMPAS = {
  hr: { stops: [[30, [250, 244, 225]], [60, [158, 196, 226]], [80, [72, 120, 196]], [100, [27, 31, 59]]], txt: "Humedad (%)", div: 1, u: "%" },
  t: { stops: [[0, [44, 50, 99]], [8, [124, 136, 194]], [14, [245, 236, 205]], [20, [240, 180, 76]], [28, [179, 38, 30]]], txt: "Temperatura (°C)", div: 10, u: "°C" },
  viento: { stops: [[0, [238, 241, 246]], [10, [170, 210, 190]], [25, [60, 140, 110]], [45, [20, 70, 60]]], txt: "Viento (km/h)", div: 1, u: "km/h" },
  dpv: { stops: [[0, [44, 50, 99]], [5, [124, 136, 194]], [15, [245, 236, 205]], [35, [179, 38, 30]]], txt: "DPV (hPa)", div: 10, u: "hPa" },
};
function color(stops, v) {
  if (v <= stops[0][0]) return stops[0][1];
  for (let i = 1; i < stops.length; i++) if (v <= stops[i][0]) {
    const [a, ca] = stops[i - 1], [b, cb] = stops[i], f = (v - a) / (b - a);
    return ca.map((x, k) => Math.round(x + f * (cb[k] - x)));
  }
  return stops[stops.length - 1][1];
}
let SOMBRA = null;
function sombra(dem) {                // relieve sombreado con luz del noroeste
  const H = dem.length, W = dem[0].length, s = [];
  for (let r = 0; r < H; r++) { s.push([]); for (let c = 0; c < W; c++) {
    const dx = dem[r][Math.min(c + 1, W - 1)] - dem[r][Math.max(c - 1, 0)], dy = dem[Math.min(r + 1, H - 1)][c] - dem[Math.max(r - 1, 0)][c];
    s[r].push(Math.max(.4, Math.min(1, .8 + (dy - dx) / 2600)));
  } }
  return s;
}
const VALLE = [-9.35, -77.60];       // centro general del Callejón de Huaylas, para el fondo satelital
/* Ventana del mapa: "fundo" = ±13 celdas (~40 km) alrededor de las estaciones; "zona" = las 70 × 35 celdas. */
function vista(tipo) {
  const H = D.terreno.dem.length, W = D.terreno.dem[0].length;
  if (tipo !== "fundo") return { r0: 0, r1: H - 1, c0: 0, c1: W - 1 };
  const rs = D.estaciones.map(e => e.celda[0]), cs = D.estaciones.map(e => e.celda[1]);
  const rc = Math.round((Math.min(...rs) + Math.max(...rs)) / 2), cc = Math.round((Math.min(...cs) + Math.max(...cs)) / 2);
  const r0 = Math.max(0, Math.min(H - 27, rc - 13)), c0 = Math.max(0, Math.min(W - 21, cc - 8));
  return { r0, r1: r0 + 26, c0, c1: c0 + 20 };
}
const filaDe = lat => { const L = D.terreno.lat; return (lat - L[0]) / (L[L.length - 1] - L[0]) * (L.length - 1); };
const colDe = lon => { const L = D.terreno.lon; return (lon - L[0]) / (L[L.length - 1] - L[0]) * (L.length - 1); };
function dibujar(cv, capa, ancho, v, sinPuntos) {
  const dem = D.terreno.dem, H = dem.length, W = dem[0].length;
  v = v || vista("zona");
  SOMBRA = SOMBRA || sombra(dem);
  const off = document.createElement("canvas"); off.width = W; off.height = H;
  const og = off.getContext("2d"), img = og.createImageData(W, H);
  for (let r = 0; r < H; r++) for (let c = 0; c < W; c++) {
    const sh = SOMBRA[r][c];
    let rgb, a = .66;
    if (capa.tipo === "riesgo") { const n = capa.grid[r][c]; rgb = n === 2 ? [179, 38, 30] : n === 1 ? [224, 163, 58] : [120, 160, 140]; a = n ? .8 : .28; }
    else rgb = color(RAMPAS[capa.tipo].stops, capa.grid[r][c] / RAMPAS[capa.tipo].div);
    const base = 238 * sh, o = ((H - 1 - r) * W + c) * 4;            // fila 0 = sur: se dibuja abajo
    rgb.forEach((x, q) => img.data[o + q] = Math.round(base * (1 - a) + x * a * (.62 + .38 * sh)));
    img.data[o + 3] = 255;
  }
  og.putImageData(img, 0, 0);
  const nc = v.c1 - v.c0 + 1, nr = v.r1 - v.r0 + 1, k = ancho / nc;
  cv.width = Math.round(ancho * devicePixelRatio); cv.height = Math.round(nr * k * devicePixelRatio);
  cv.style.aspectRatio = `${nc} / ${nr}`;
  const g = cv.getContext("2d"); g.scale(devicePixelRatio, devicePixelRatio);
  g.imageSmoothingEnabled = true; g.imageSmoothingQuality = "high";
  g.drawImage(off, v.c0, H - 1 - v.r1, nc, nr, 0, 0, ancho, nr * k);       // suavizado entre celdas de 3 km
  const xy = (r, c) => [(c + .5 - v.c0) * k, (v.r1 - r + .5) * k];
  if (!sinPuntos) for (const e of D.estaciones) {
    const [r, c] = e.celda, [x, y] = xy(r, c);
    g.beginPath(); g.arc(x, y, Math.max(5, k * .45), 0, 7);
    g.fillStyle = e.estado === "cri" ? "#B3261E" : e.estado === "mod" ? "#E0A33A" : "#2E7D3A";
    g.fill(); g.lineWidth = 2.5; g.strokeStyle = "#fff"; g.stroke();
  }
}
function celdaDe(cv, ev, v) {
  const b = cv.getBoundingClientRect();
  return [v.r1 - Math.floor((ev.clientY - b.top) / b.height * (v.r1 - v.r0 + 1)), v.c0 + Math.floor((ev.clientX - b.left) / b.width * (v.c1 - v.c0 + 1))];
}

/* ------------------------------------------------------------------ pantallas */
const PANT = {};

PANT.portada = () => {
  const r = rol || "jefe";
  P.innerHTML = `<section class="portada">
    <div class="escena" aria-hidden="true"><div class="cielo-anim"></div><span class="sol"></span><div class="sat" id="satPortada"></div><div class="velo"></div>
      <svg viewBox="0 0 390 170" preserveAspectRatio="none"><path d="M0 170V96l40-22 34 14 46-60 28 24 22-12 36 40 34-30 24 10 48-56 32 36 26-16 36 40 30-18 34 30v94z" fill="#3A2366"/>
      <path d="M120 28l18 22-11-3-7 8-8-11zM272 26l18 22-11-3-7 8-8-11z" fill="#F7F6F1"/>
      <path d="M0 170v-36l46-16 36 10 52-26 44 20 40-12 48 22 42-16 52 14 30-8v48z" fill="#33205A"/></svg>
      <img class="marca-logo" src="logo-claro.svg" alt="ChecaYA">
      <span class="pie-foto">Cordillera Blanca y el Callejón de Huaylas. ${ATRIB}</span></div>
    <div class="texto">
      <h1>¿Se aplica mañana de madrugada?</h1>
      <p>Hoy en la tarde, estación por estación, a 3 km.</p>
      <div class="roles" role="radiogroup" aria-label="¿Quién eres?">${Object.entries(ROLES).map(([k, v]) =>
        `<button class="rol" role="radio" aria-checked="${k === r}" data-rol="${k}"><span class="marca-rol"></span><span><b>${v.nombre}</b><small>${v.detalle}</small></span></button>`).join("")}</div>
      <button class="btn alba" id="seguir">Ver el pronóstico →</button>
    </div></section>`;
  fondoSatelital($("#satPortada"), VALLE, 9.75);
  P.querySelectorAll("[data-rol]").forEach(b => b.onclick = () => P.querySelectorAll("[data-rol]").forEach(x => x.setAttribute("aria-checked", x === b)));
  $("#seguir").onclick = () => { rol = P.querySelector('[aria-checked=true]').dataset.rol; guardar("rol", rol); location.hash = "#/inicio"; };
};

function franja(lista) {
  const horas = lista[0].barra.map(b => b.h);
  return `<div class="franja"><div class="cab"><span></span>${horas.map(h => `<span>${h}</span>`).join("")}<span></span><span class="vent" aria-hidden="true"></span></div>
    ${lista.map(e => `<button class="fila" data-id="${e.id}" aria-label="${esc(e.nombre)}: ${TXT[e.estado]}">
      <span class="nom">${esc(e.nombre)}<small>${VERBO[e.estado]}</small></span>
      ${e.barra.map(b => `<span class="h e-${b.e} ${b.h > 9 ? "fuera" : ""}"></span>`).join("")}</button>`).join("")}
    <div class="ley"><span><i style="background:var(--alba)"></i>Ventana de aplicación 3–9 a. m.</span><span><i style="background:#57A85A"></i>Bien</span><span><i style="background:var(--mod-fill)"></i>Humedad alta</span><span><i style="background:var(--cri)"></i>Lluvia o &gt;90 %</span></div></div>`;
}

/* Titular y detalle según cuántas estaciones hay en cada color. */
function titular(n, total) {
  if (n.ok === total) return [`Se aplica en las ${total} estaciones`, ""];
  if (n.cri === total) return [`Reprogramar en las ${total} estaciones`, ""];
  if (n.mod === total) return [`Con cuidado en las ${total} estaciones`, ""];
  if (!n.ok) return [`Reprogramar en ${n.cri} de ${total} estaciones`, `Las otras ${n.mod}, con cuidado`];
  return [`Se aplica en ${n.ok} de ${total} estaciones`,
    [n.mod && `${n.mod} con cuidado`, n.cri && `${n.cri} para reprogramar`].filter(Boolean).join(" y ")];
}

PANT.inicio = () => {
  const n = D.conteo, total = D.estaciones.length, llueve = D.estaciones.some(e => e.variables.lluvia.estado !== "ok");
  const [respuesta, detalle] = titular(n, total);
  const zonas = D.zonas.length ? `<ul>${D.zonas.map(z => `<li><i class="punto ${z.nivel}"></i><span><b>${z.km2.toLocaleString("es-PE")} km²</b> · ${z.alt_min.toLocaleString("es-PE")}–${z.alt_max.toLocaleString("es-PE")} m<small>${z.dist_km ? `a ${z.dist_km} km de` : "incluye"} ${esc(z.cerca_de)}</small></span></li>`).join("")}</ul>`
    : `<p class="nota">Sin zonas húmedas cerca del fundo.</p>`;
  const pildoras = [["ok", "bien"], ["mod", "con cuidado"], ["cri", "reprogramar"]].filter(([k]) => n[k]).map(([k, t]) => `<span class="pild ${k}"><b>${n[k]}</b>${t}</span>`).join("");
  const RAP = [["#/asistente", "Preguntar", '<path d="M12 3l1.8 4.7L18 9.5l-4.2 1.8L12 16l-1.8-4.7L6 9.5l4.2-1.8z"/><path d="M19 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/>'],
    ["wa", "WhatsApp", WA], ["#/reporte", "Reporte", '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5M10 13h6M10 17h6"/>'], ["#/mapa", "Mapa 3 km", '<path d="M9 4 3 6v14l6-2 6 2 6-2V4l-6 2z"/><path d="M9 4v14M15 6v14"/>']];
  const corto = nom => nom.replace(/^Estaci[oó]n\s+/i, "").slice(0, 7);
  P.innerHTML = `<header class="portada-fundo heroe ${n.cri ? "tormenta" : ""}"><div class="sat" id="satFundo"></div><div class="velo"></div>
      <div class="pines" id="pines"></div>
      <div class="heroe-top"><img class="heroe-logo" src="logo-claro.svg" alt="ChecaYA"><span class="cuenta" id="cuenta" aria-live="off"></span></div>
      <div class="texto-fundo"><span class="hoy">${cuando()} · ${esc(fecha(D.dia))} · 3–9 a. m.</span>
        <h1>${esc(respuesta).replace(/(\d+)/, "<em>$1</em>")}</h1>
        <div class="sem-barra" role="list" aria-label="Estaciones">${D.estaciones.map((e, i) => `<a role="listitem" href="#/estacion/${e.id}" class="seg e-${e.estado}" style="animation-delay:${.25 + i * .07}s" aria-label="${esc(e.nombre)}: ${TXT[e.estado]}"><span>${esc(corto(e.nombre))}</span></a>`).join("")}</div>
        ${[n.ok, n.mod, n.cri].filter(Boolean).length > 1 ? `<div class="pildoras">${pildoras}</div>` : ""}</div></header>` + `
    <div class="cuerpo">
      <nav class="rapidas" aria-label="Acciones rápidas">${RAP.map(([h, t, i]) => h === "wa"
        ? `<button id="rapWa" class="rap wa">${ico(i)}<span>${t}</span></button>` : `<a class="rap" href="${h}">${ico(i)}<span>${t}</span></a>`).join("")}</nav>
      ${n.ok === total ? `<section class="impacto verde"><div class="imp-cab"><span>Todo en verde</span><b>Aplica normal</b></div><p class="nota">Turno habitual de 3 a 9 a. m. en las ${total} estaciones.</p></section>`
        : `<section class="impacto" id="impacto" aria-live="polite"><div class="imp-cab"><span>Decidir hoy te ahorra</span><b class="imp-total" id="impTotal">…</b></div>
        <div class="imp-barras"><div><span>Aplicar igual · insumo en riesgo</span><i class="mala" id="impMala"></i><b id="impMalaV">…</b></div>
          <div><span>Reprogramar · cuadrilla extra</span><i class="buena" id="impBuena"></i><b id="impBuenaV">…</b></div></div>
        <a class="imp-acc" href="#/perfil">Ajustar mis costos ›</a></section>`}
      ${avisoHTML()}
      <section class="bloque"><h2>Hora por hora</h2>${franja(D.estaciones)}</section>
      <section class="bloque"><h2>Zonas húmedas</h2>
        <a class="zonas" href="#/mapa"><canvas class="mapa mini" id="mini" role="img" aria-label="Mapa de riesgo por humedad"></canvas>${zonas}</a></section>
      <p class="nota">${D.ejemplo ? "Ejemplo con datos de prueba." : `Calculado el ${hora(D.generado)} con el GFS y nuestro modelo ${esc(D.modelo)} en ${D.segundos} s.`}
        ${D.lluvia_disponible ? "La lluvia es del GFS en cada estación." : ""} ${D.modo === "demo" ? "Estaciones de demostración, no son las del fundo." : ""} ${CON_SERVIDOR && !D.ejemplo && !D.instantanea ? '<button class="enlace" id="refrescar">Actualizar</button>' : ""}</p>
    </div>`;
  dibujar($("#mini"), { tipo: "riesgo", grid: D.mapas.nivel }, 130, vista("fundo"));
  const mf = fondoSatelital($("#satFundo"), VALLE, 9.75);
  if (mf) { const ponerPines = () => { const cont = $("#pines"); if (!cont) return; const vistos = new Set();
      cont.innerHTML = D.estaciones.filter(e => { const k = e.celda.join(); if (vistos.has(k)) return false; vistos.add(k); return true; }).map(e => {
        const pt = mf.latLngToContainerPoint(posicion(e));
        return `<span class="pin e-${e.estado}" style="left:${pt.x}px;top:${pt.y}px" title="${esc(e.nombre)}"></span>`; }).join(""); };
    mf.whenReady(() => { mf.fitBounds(L.latLngBounds(D.estaciones.map(posicion)).pad(.8), { animate: false, paddingTopLeft: [20, 60], paddingBottomRight: [20, 250] }); ponerPines(); }); }
  P.querySelectorAll("[data-id]").forEach(b => b.onclick = () => location.hash = "#/estacion/" + b.dataset.id);
  avisoEventos();
  cuentaRegresiva();
  impacto();
  $("#rapWa").onclick = () => hojaWA({ texto: resumenDia(), area: rol === "riego" ? "riego" : "sanidad" });
  const rf = $("#refrescar");
  if (rf) rf.onclick = async () => { toast("Actualizando el pronóstico…"); try { await cargar(true); render(); toast("Pronóstico actualizado"); } catch (e) { toast("No se pudo actualizar: " + e.message); } };
};

/* Cuenta regresiva hasta las 3 a. m. de la madrugada pronosticada (hora de Lima). */
function cuentaRegresiva() {
  clearInterval(cuentaRegresiva.t);
  const el = $("#cuenta"); if (!el) return;
  const meta = new Date(D.dia + "T03:00:00-05:00").getTime(), fin = new Date(D.dia + "T09:00:00-05:00").getTime();
  const pintar = () => {
    if (!document.body.contains(el)) return clearInterval(cuentaRegresiva.t);
    const ahora = Date.now(), m = Math.round((meta - ahora) / 60000);
    if (ahora >= fin) el.innerHTML = "Madrugada terminada";
    else if (m <= 0) el.innerHTML = '<i class="vivo"></i>En la ventana ahora';
    else el.innerHTML = `<i class="vivo"></i><b>${m >= 60 ? Math.floor(m / 60) + " h " : ""}${m % 60} min</b> para las 3 a. m.`;
  };
  pintar(); cuentaRegresiva.t = setInterval(pintar, 30000);
}
/* Lo que cuesta cada decisión, con conteo animado. */
async function impacto() {
  if (!$("#impacto")) return;
  let c; try { c = await apiJSON("costos", { costos: costos() }); } catch (e) { $("#impacto").hidden = true; return; }
  if (!$("#impacto")) return;
  const mala = c.total_insumo_en_riesgo_soles, buena = c.total_reprogramar_soles, ahorro = Math.max(0, mala - buena);
  if (!mala) { $("#impacto").hidden = true; return; }
  $("#impMalaV").textContent = soles(mala); $("#impBuenaV").textContent = soles(buena);
  requestAnimationFrame(() => { $("#impMala").style.width = "100%"; $("#impBuena").style.width = Math.max(3, buena / mala * 100) + "%"; });
  const el = $("#impTotal"), t0 = performance.now(), dur = 1100;
  const final = () => { el.textContent = soles(Math.round(ahorro)); };
  if (document.hidden || matchMedia("(prefers-reduced-motion: reduce)").matches) return final();
  const paso = t => { const k = Math.max(0, Math.min(1, (t - t0) / dur)); el.textContent = soles(Math.round(ahorro * (1 - Math.pow(1 - k, 3))));
    if (k < 1 && document.body.contains(el)) requestAnimationFrame(paso); };
  requestAnimationFrame(paso);
  setTimeout(final, dur + 200);             // si el navegador no llega a dibujar la animación
}

function descargarCSV() {
    const filas = ["dia;estacion;estado_estacion;hora;estado_hora;humedad_pct;temperatura_c;lluvia_mm;viento_kmh",
      ...D.estaciones.flatMap(e => e.barra.map(b => [D.dia, e.nombre, e.estado, b.h, b.e, b.hr, String(b.t).replace(".", ","), String(b.ll).replace(".", ","), b.v].join(";")))];
    const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob(["\ufeff" + filas.join("\n")], { type: "text/csv" }));
    a.download = `checaya_${D.dia}.csv`; a.click(); toast("Descargado");
}

PANT.estacion = id => {
  const e = est(id); if (!e) { location.hash = "#/inicio"; return; }
  const v = e.variables, R = ROLES[rol], w = mejorVentana(e), sd = e.confianza.sd_hr;
  /* Crítico por la lluvia del día con la ventana casi seca: que el detalle diga por qué es crítico. */
  const detalle = k => k === "lluvia" && v.lluvia.estado === "cri" && v.lluvia.ventana_mm < 0.5
    ? `Lluvia del día: riesgo de partidura (${v.lluvia.ventana_mm.toFixed(1)} mm entre 3 y 11 a. m.)` : v[k].detalle.replace(/\.\s*$/, "");
  const nivel = e.confianza.nivel === "alta" ? 3 : e.confianza.nivel === "media" ? 2 : 1;
  P.innerHTML = cielo(v.lluvia.estado !== "ok" ? "tormenta" : "alba", `<a class="volver" href="#/inicio">‹ Todas las estaciones</a>
      <h1>${esc(e.nombre)}</h1>
      <div class="respuesta" style="font-size:24px">${VERBO[e.estado]} ${cuando().toLowerCase()}</div>
      <p class="sub">Celda de 3 km a ${e.alt_celda.toLocaleString("es-PE")} m.${e.maps ? ` <a href="${esc(e.maps)}" target="_blank" rel="noopener" style="color:var(--alba-claro)">Ver en el mapa</a>` : ""}</p>`) + `
    <div class="cuerpo">
      <section class="bloque"><h2>${w ? `Mejor ventana: ${w.desde === w.hasta ? tramo(w) : `de ${w.desde} a ${horaTxt(w.hasta)}`}${w.tipo === "mod" ? ", con cuidado" : ""}` : e.estado === "cri" ? "Sin ventana segura antes de las 9" : "Sin una ventana buena antes de las 9"}</h2>
        <div class="horas" id="horas">${w ? `<span class="mejor" style="left:calc(${w.i0} * (100% + 4px) / 9);width:calc(${w.i1 - w.i0 + 1} * (100% + 4px) / 9 - 4px)">mejor</span>` : ""}
          ${e.barra.map((b, i) => `<button class="e-${b.e} ${b.h > 9 ? "fuera" : ""}" data-b="${i}" aria-pressed="false" aria-label="${horaTxt(b.h)}: ${TXT[b.e]}">${b.h}</button>`).join("")}</div>
        <div class="detalle-hora" id="hdet" aria-live="polite">Toca una hora para ver humedad, temperatura, lluvia y viento. Las 10 y 11 solo cuentan si llueve.</div></section>
      <dl class="vars">${["humedad", "lluvia", "viento", "dpv", "temperatura"].map(k => `<div class="var">
        <dt>${ico(IV[k])}${NOMBRE_VAR[k]}</dt><dd class="val">${v[k].valor} <small>${v[k].unidad}</small></dd><dd>${estado(v[k].estado)}</dd>
        <dd class="reg">${esc(detalle(k))}${v[k].fuente ? ". Fuente: " + esc(v[k].fuente) : ""}.</dd></div>`).join("")}
        <div class="var"><dt>Estado general</dt><dd class="val" style="font-size:22px">${TXT[e.estado]}</dd><dd class="reg">Lo decide la peor de lluvia y humedad.</dd></div></dl>
      <div class="confi"><span class="barras" aria-hidden="true">${[1, 2, 3].map(i => `<i class="${i <= nivel ? "on" : ""}" style="height:${8 + i * 5}px"></i>`).join("")}</span>
        <div><b>Confianza ${e.confianza.nivel}</b><div class="nota">Las 21 redes del modelo varían ±${sd} % en humedad.${e.corregido ? " Corregido con el historial de esta estación." : ""}</div></div></div>
      <section class="bloque"><h2>¿Cómo amaneció?</h2>
        <p class="nota">Márcalo la mañana siguiente: así medimos cuánto acierta la app en su fundo.</p>
        <div class="capas" role="group" aria-label="Cómo amaneció" style="margin-top:10px">${[["normal", "Normal"], ["neblina", "Neblina o humedad"], ["lluvia", "Llovió"]]
          .map(([k, t]) => `<button data-amanecio="${k}" aria-pressed="${(leer("bitacora", {})[D.dia + ":" + e.id] || {}).r === k}">${t}</button>`).join("")}</div></section>
      <a class="btn" href="#/accion/${e.id}">${R.cta}</a>
      <p class="nota">Umbrales: testimonio de un supervisor de campo y líneas de su tablero. Por validar.</p>
    </div>`;
  P.querySelectorAll("[data-amanecio]").forEach(b => b.onclick = () => {
    const bit = leer("bitacora", {}); bit[D.dia + ":" + e.id] = { r: b.dataset.amanecio, pred: e.estado }; guardar("bitacora", bit);
    P.querySelectorAll("[data-amanecio]").forEach(x => x.setAttribute("aria-pressed", x === b)); toast("Anotado en la bitácora");
  });
  P.querySelectorAll("[data-b]").forEach(b => b.onclick = () => {
    P.querySelectorAll("[data-b]").forEach(x => x.setAttribute("aria-pressed", x === b));
    const h = e.barra[+b.dataset.b];
    $("#hdet").innerHTML = h.e === "na" ? "Sin datos para esta hora." :
      `<b>${horaTxt(h.h)}</b>: humedad ${h.hr} %, ${h.t} °C, lluvia ${h.ll} mm y viento ${h.v} km/h.`;
  });
};

const DESTINOS = { sanidad: "Sanidad", riego: "Riego y fertilización", rrhh: "RR. HH. y Logística" };
const SUGERIDO = { jefe: "rrhh", riego: "riego" };
function horasUtiles(e) { return e.barra.filter(b => b.h <= 9 && b.e !== "cri").length; }
function cuadrillas() {
  const base = leer("aplicadores", 24), prom = D.estaciones.reduce((a, e) => a + horasUtiles(e), 0) / D.estaciones.length;
  if (prom < 1) return { base, extra: null, prom: 0 };
  return { base, prom: Math.round(prom * 10) / 10, necesita: Math.max(base, Math.ceil(base * 7 / prom)), extra: Math.max(0, Math.ceil(base * 7 / prom) - base) };
}
function reporte(tipo) {
  const lista = D.estaciones, marca = { ok: "🟢", mod: "🟡", cri: "🔴" };
  const humedas = lista.filter(e => e.estado !== "ok"), lluvia = lista.filter(e => e.variables.lluvia.estado !== "ok");
  const nombres = l => l.map(e => e.nombre).join(", ") || "ninguna";
  const linea = e => { const w = mejorVentana(e);
    return `${marca[e.estado]} *${e.nombre}*: ${VERBO[e.estado].toLowerCase()}${w ? `, mejor ${tramo(w)}` : `, ${sinVentana(e)}`}. Lluvia ${e.variables.lluvia.valor} mm.`.replace("m.. ", "m. "); };
  const cab = [`*${lluvia.length ? "Alerta de lluvia" : "Plan de madrugada"} · ${DESTINOS[tipo]}*`, `${cuando()} ${fecha(D.dia, true)}, de 3 a 9 a. m.`, ""];
  let cuerpo;
  if (tipo === "sanidad") cuerpo = [...lista.map(linea), "", "*Qué hacer*",
    humedas.length ? `1. Aplicar fortalecedor de membrana o reprogramar en: ${nombres(humedas)}.` : "1. Seguir el programa de aplicaciones.",
    "2. En cada estación, aplicar dentro de su mejor ventana."];
  else if (tipo === "riego") {
    const hum = lista.filter(e => e.variables.humedad.estado !== "ok");
    const pasos = [hum.length && `Ajustar o postergar el fertirriego en: ${nombres(hum)}. Con humedad alta la planta absorbe menos.`,
      lluvia.length && `Por la lluvia pronosticada, revisar el turno de riego en: ${nombres(lluvia)}.`].filter(Boolean);
    if (!pasos.length) pasos.push("Mantener lámina y dosis.");
    pasos.push("Revisar el drenaje de los sectores que se anegan.");
    cuerpo = [...(humedas.length ? humedas.map(linea) : ["🟢 Ninguna estación con humedad alta sostenida ni lluvia."]), "", "*Qué hacer*",
      ...pasos.map((p, k) => `${k + 1}. ${p}`)];
  }
  else { const c = cuadrillas();
    cuerpo = humedas.length ? [`⚠️ ${humedas.length} de ${lista.length} estaciones con humedad alta o lluvia.`,
      c.extra === null ? "• No hay horas aplicables: reprogramar la jornada." : `• Horas útiles por estación: ${c.prom} de 7. Aplicadores: ${c.base} → *${c.necesita}* (+${c.extra}).`,
      "• Ajustar transporte de personal e insumos al nuevo horario.", "", "Responder *CONFIRMADO* para cerrar la programación."]
      : ["✅ Sin reprogramación.", `• Turno habitual de 3 a 9 a. m. con ${c.base} aplicadores.`]; }
  return [...cab, ...cuerpo, "", D.ejemplo ? "_EJEMPLO con datos de prueba, no es un pronóstico._" : `_${ROLES[rol].nombre} · ChecaYA, pronóstico a 3 km. Confirmar en campo._`].join("\n");
}
const burbuja = t => esc(t).replace(/\*(.+?)\*/g, "<b>$1</b>").replace(/_(.+?)_/g, "<i>$1</i>");
let destino = null;
PANT.accion = id => {
  const e = est(id); if (!e) { location.hash = "#/inicio"; return; }
  const R = ROLES[rol], clave = `hecho:${D.dia}:${id}:${rol}`, hecho = leer(clave, {});
  destino = destino || SUGERIDO[rol];
  const c = cuadrillas();
  P.innerHTML = cielo(e.estado === "cri" ? "tormenta" : "alba", `<a class="volver" href="#/estacion/${e.id}">‹ ${esc(e.nombre)}</a>
      <h1>${R.cta}</h1><p class="sub">${esc(rol === "riego" && soloLluvia(e) ? "Lo que marca el color en esta estación es la lluvia, no la humedad." : R.nota)}</p>`) + `
    <div class="cuerpo">
      <section class="bloque"><h2>En ${esc(e.nombre)}</h2>
        <ul class="tareas">${tareasDe(rol, e).map((a, j) => `<li><input type="checkbox" id="a${j}" ${hecho[j] ? "checked" : ""}>
          <label for="a${j}"><span>${esc(a[0])}</span><b>${esc(a[1])}</b></label></li>`).join("")}</ul></section>
      <section class="bloque"><h2>Avisar al equipo</h2>
        <div class="capas" role="group" aria-label="Para quién">${Object.entries(DESTINOS).map(([k, v]) => `<button data-dest="${k}" aria-pressed="${k === destino}">${v}</button>`).join("")}</div>
        <div class="chat"><div class="chat-cab">${ico(WA)}${DESTINOS[destino]}</div><div class="chat-fondo"><div class="globo" id="globo">${burbuja(reporte(destino))}</div></div></div>
        ${destino === "rrhh" ? `<label class="aplic">Aplicadores de un turno normal <input type="number" id="aplic" min="1" max="500" value="${c.base}"></label>` : ""}
      </section>
      <div class="acciones">
        <button class="btn wa" id="enviar">${ico(WA)}Enviar a ${DESTINOS[destino]}</button>
        <button class="btn borde" id="comoOrden">Guardar como orden por aprobar</button>
        <button class="btn borde" id="copiar">Copiar el mensaje</button></div>
    </div>`;
  P.querySelectorAll(".tareas input").forEach((cb, j) => cb.onchange = () => { hecho[j] = cb.checked; guardar(clave, hecho); });
  P.querySelectorAll("[data-dest]").forEach(b => b.onclick = () => { destino = b.dataset.dest; const y = P.scrollTop; PANT.accion(id); P.scrollTop = y; });
  const ap = $("#aplic"); if (ap) ap.onchange = () => { guardar("aplicadores", Math.min(500, Math.max(1, Math.round(+ap.value) || 24))); const y = P.scrollTop; PANT.accion(id); P.scrollTop = y; };
  $("#copiar").onclick = () => copiar(reporte(destino));
  $("#enviar").onclick = () => hojaWA({ texto: reporte(destino), area: destino });
  $("#comoOrden").onclick = async () => {
    const txt = `${e.nombre}: ${VERBO[e.estado].toLowerCase()}. ` + tareasDe(rol, e).map(a => `${a[0]}: ${a[1].toLowerCase()}`).join(". ") + ".";
    try { await crearOrden(destino, txt, e.nombre, "app"); toast("Orden guardada: apruébala en Órdenes"); } catch (er) { toast(er.message); } };
};

/* ------------------------------------------------------------------ mapa satelital (Leaflet) */
const SAT = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}";
const ETQ = "https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}";
const ATRIB = "Imágenes © Esri, Maxar, Earthstar Geographics";
let capaMapa = "riesgo", horaMapa = 0, reproduciendo = null, MAPA = null, animacion = null, fondos = [];
function parar() { clearInterval(reproduciendo); reproduciendo = null; }
function limpiarMapas() {
  parar(); cancelAnimationFrame(animacion); animacion = null;
  fondos.forEach(m => m.remove()); fondos = [];
  if (MAPA) { MAPA.remove(); MAPA = null; }
}
const hayLeaflet = () => typeof L !== "undefined";
function limites() {                    // bordes de las celdas de 3 km (no sus centros)
  const la = D.terreno.lat, lo = D.terreno.lon, hl = (la[1] - la[0]) / 2, ho = (lo[1] - lo[0]) / 2;
  return L.latLngBounds([la[0] - hl, lo[0] - ho], [la[la.length - 1] + hl, lo[lo.length - 1] + ho]);
}
function limitesFundo() {
  const b = L.latLngBounds(D.estaciones.map(posicion));
  return b.pad(0.9);
}
/* Fondo satelital fijo (portada e inicio). Si no carga (sin internet), queda la ilustración de abajo. */
function fondoSatelital(el, centro, zoom) {
  if (!hayLeaflet() || !el) return null;
  const m = L.map(el, { zoomControl: false, attributionControl: false, dragging: false, scrollWheelZoom: false, doubleClickZoom: false,
    boxZoom: false, keyboard: false, touchZoom: false, zoomSnap: 0.25, fadeAnimation: true }).setView(centro, zoom);
  const t = L.tileLayer(SAT, { maxZoom: 17 }).addTo(m);
  t.once("load", () => el.classList.add("listo"));
  fondos.push(m);
  return m;
}
/* Imagen de una capa del modelo: un píxel por celda de 3 km, transparente donde no hay nada que decir. */
function imagenCapa(capa, idx) {
  const m = D.mapas, H = D.terreno.dem.length, W = D.terreno.dem[0].length;
  const cv = document.createElement("canvas"); cv.width = W; cv.height = H;
  const g = cv.getContext("2d"), img = g.createImageData(W, H);
  for (let r = 0; r < H; r++) for (let c = 0; c < W; c++) {
    let rgb = [0, 0, 0], a = 0;
    if (capa === "riesgo") { const n = m.nivel[r][c]; if (n) { rgb = n === 2 ? [214, 48, 38] : [240, 170, 50]; a = n === 2 ? 170 : 140; } }
    else if (capa === "viento") { const sp = m.viento[idx][r][c]; rgb = color(RAMPAS.viento.stops, sp); a = 110; }
    else if (capa !== "lluvia") { rgb = color(RAMPAS[capa].stops, m[capa][idx][r][c] / RAMPAS[capa].div); a = 150; }
    const o = ((H - 1 - r) * W + c) * 4;
    img.data[o] = rgb[0]; img.data[o + 1] = rgb[1]; img.data[o + 2] = rgb[2]; img.data[o + 3] = a;
  }
  g.putImageData(img, 0, 0);
  return cv.toDataURL();
}
/* Muestreo bilineal de U, V del modelo (m/s) en una posición. */
function vientoEn(lat, lon, idx) {
  const m = D.mapas, H = m.u[idx].length, W = m.u[idx][0].length;
  const r = Math.max(0, Math.min(H - 1.001, filaDe(lat))), c = Math.max(0, Math.min(W - 1.001, colDe(lon)));
  const r0 = Math.floor(r), c0 = Math.floor(c), fr = r - r0, fc = c - c0;
  const s = g => ((g[r0][c0] * (1 - fc) + g[r0][c0 + 1] * fc) * (1 - fr) + (g[r0 + 1][c0] * (1 - fc) + g[r0 + 1][c0 + 1] * fc) * fr) / 10;
  return [s(m.u[idx]), s(m.v[idx])];
}
function lluviaEn(lat, lon, idx) {
  const m = D.mapas, gr = m.lluvia && m.lluvia[idx]; if (!gr) return 0;
  const la = m.lluvia_lats, lo = m.lluvia_lons;                       // fila 0 = norte
  const r = Math.round((la[0] - lat) / (la[0] - la[la.length - 1]) * (la.length - 1)), c = Math.round((lon - lo[0]) / (lo[lo.length - 1] - lo[0]) * (lo.length - 1));
  return r >= 0 && r < la.length && c >= 0 && c < lo.length ? gr[r][c] : 0;
}
/* Partículas: el viento del modelo arrastra trazos; la lluvia del GFS cae como líneas. */
function animarCapa(cv) {
  cancelAnimationFrame(animacion);
  const g = cv.getContext("2d"), dpr = devicePixelRatio || 1;
  const ajustar = () => { const b = cv.parentElement.getBoundingClientRect(); cv.width = b.width * dpr; cv.height = b.height * dpr; g.setTransform(dpr, 0, 0, dpr, 0, 0); };
  ajustar();
  if (matchMedia("(prefers-reduced-motion: reduce)").matches || !["viento", "lluvia"].includes(capaMapa)) { g.clearRect(0, 0, cv.width, cv.height); return; }
  const B = MAPA.getBounds(), zona = limites();
  const azar = () => { const s = zona.getSouth(), n = zona.getNorth(), w = zona.getWest(), e = zona.getEast();
    const s2 = Math.max(s, B.getSouth()), n2 = Math.min(n, B.getNorth()), w2 = Math.max(w, B.getWest()), e2 = Math.min(e, B.getEast());
    return [s2 + Math.random() * (n2 - s2), w2 + Math.random() * (e2 - w2)]; };
  const parts = Array.from({ length: capaMapa === "viento" ? 900 : 500 }, () => ({ p: azar(), edad: Math.random() * 80 }));
  const escala = (B.getEast() - B.getWest()) / 2400;                  // grados por (m/s · cuadro)
  MAPA.off("movestart zoomstart").on("movestart zoomstart", () => { g.clearRect(0, 0, cv.width, cv.height); });
  MAPA.off("moveend zoomend").on("moveend zoomend", () => { ajustar(); animarCapa(cv); });
  const paso = () => {
    if (!MAPA) return;
    const idx = horaMapa;
    if (capaMapa === "viento") {
      g.globalCompositeOperation = "destination-in"; g.fillStyle = "rgba(0,0,0,.9)"; g.fillRect(0, 0, cv.width, cv.height);
      g.globalCompositeOperation = "source-over"; g.lineWidth = 1.3; g.strokeStyle = "rgba(255,255,255,.85)"; g.beginPath();
      for (const q of parts) {
        const [u, v] = vientoEn(q.p[0], q.p[1], idx), a = MAPA.latLngToContainerPoint(q.p);
        q.p = [q.p[0] + v * escala, q.p[1] + u * escala]; q.edad++;
        const b = MAPA.latLngToContainerPoint(q.p);
        if (q.edad > 90 || !zona.contains(q.p) || Math.hypot(u, v) < 0.05) { q.p = azar(); q.edad = 0; continue; }
        g.moveTo(a.x, a.y); g.lineTo(b.x, b.y);
      }
      g.stroke();
    } else {
      g.clearRect(0, 0, cv.width, cv.height); g.lineWidth = 1.4; g.strokeStyle = "rgba(200,220,255,.8)"; g.beginPath();
      for (const q of parts) {
        const mm = lluviaEn(q.p[0], q.p[1], idx);
        if (mm < 0.1 || q.edad > 30) { q.p = azar(); q.edad = 0; continue; }
        q.edad += 1 + Math.min(mm, 4) * .4;
        const a = MAPA.latLngToContainerPoint(q.p), y = a.y + q.edad * 6;
        g.moveTo(a.x - q.edad * 1.2, y); g.lineTo(a.x - q.edad * 1.2 - 3, y + 9 + Math.min(mm, 5) * 2);
      }
      g.stroke();
    }
    animacion = requestAnimationFrame(paso);
  };
  animacion = requestAnimationFrame(paso);
}
const CAPAS = [["riesgo", "Riesgo"], ["hr", "Humedad"], ["t", "Temperatura"], ["viento", "Viento"], ["lluvia", "Lluvia"], ["dpv", "DPV"]];
PANT.mapa = () => {
  const m = D.mapas, hayLluvia = Array.isArray(m.lluvia) && m.lluvia.some(Boolean);
  horaMapa = Math.min(horaMapa, m.horas.length - 1);
  if (capaMapa === "lluvia" && !hayLluvia) capaMapa = "riesgo";
  P.classList.add("lleno");
  P.innerHTML = `<section class="mapa-pantalla">
    <div id="lmap" class="lmap" role="application" aria-label="Mapa satelital con el pronóstico de 3 km"></div>
    <canvas class="particulas" id="particulas" aria-hidden="true"></canvas>
    <div class="flota-arriba">
      <div class="titulo-mapa"><h1>${cuando()} de madrugada</h1><span>${esc(fecha(D.dia, true))} · celdas de 3 km</span></div>
      <div class="capas" role="group" aria-label="Qué mostrar">${CAPAS.map(([k, t]) =>
        `<button data-capa="${k}" aria-pressed="${k === capaMapa}" ${k === "lluvia" && !hayLluvia ? "disabled title=\"Sin datos de lluvia\"" : ""}>${t}</button>`).join("")}</div>
    </div>
    <div class="zoom-flota" role="group" aria-label="Encuadre"><button data-zoom="fundo">Estaciones</button><button data-zoom="zona">Toda la zona</button></div>
    <div class="hoja" id="hoja"></div>
    <div class="sin-mapa" id="sinmapa" hidden>Sin conexión, el mapa satelital no carga. Se muestra el relieve del modelo.</div>
  </section>`;
  if (!hayLeaflet()) { $("#lmap").innerHTML = '<p class="nota" style="padding:20px">No se pudo cargar el mapa.</p>'; return; }
  MAPA = L.map("lmap", { zoomControl: false, attributionControl: true, zoomSnap: 0.25, minZoom: 8, maxZoom: 15, maxBounds: limites().pad(0.4) });
  MAPA.attributionControl.setPrefix(false);
  const sat = L.tileLayer(SAT, { maxZoom: 17, attribution: ATRIB }).addTo(MAPA);
  MAPA.createPane("etiquetas"); MAPA.getPane("etiquetas").style.zIndex = 420; MAPA.getPane("etiquetas").style.pointerEvents = "none";
  L.tileLayer(ETQ, { maxZoom: 17, pane: "etiquetas", opacity: .9 }).addTo(MAPA);
  let fallas = 0;
  sat.on("tileerror", () => { if (++fallas === 4) {               // sin internet: relieve del propio modelo
    const cv = document.createElement("canvas"); dibujar(cv, { tipo: "riesgo", grid: m.nivel.map(f => f.map(() => 0)) }, 350, vista("zona"), true);
    L.imageOverlay(cv.toDataURL(), limites(), { opacity: 1 }).addTo(MAPA).bringToBack(); $("#sinmapa").hidden = false; } });
  MAPA.fitBounds(limitesFundo());
  const capa = L.imageOverlay(imagenCapa(capaMapa, horaMapa), limites(), { className: "celdas", interactive: false }).addTo(MAPA);
  const marcas = D.estaciones.map(e => L.circleMarker(posicion(e), { pane: "markerPane", radius: 9, weight: 3, color: "#fff", fillOpacity: 1,
      fillColor: e.estado === "cri" ? "#B3261E" : e.estado === "mod" ? "#E0A33A" : "#2E7D3A" })
    .bindTooltip(esc(e.nombre), { direction: "top", offset: [0, -8] })
    .on("click", ev => { L.DomEvent.stop(ev); location.hash = "#/estacion/" + e.id; }).addTo(MAPA));
  const pc = $("#particulas");
  const hoja = () => {
    const R = RAMPAS[capaMapa === "lluvia" ? "hr" : capaMapa];
    const leyenda = capaMapa === "riesgo" ? `<div class="leyenda">${estado("ok")}${estado("mod")}${estado("cri")}</div>
        <p class="nota">Horas seguidas de humedad alta de 3 a 9 a. m. Ámbar: 5 h sobre 75 %. Rojo: 5 h sobre 90 %.</p>`
      : capaMapa === "lluvia" ? `<p class="nota">Lluvia del GFS (celdas de 27 km): nuestro modelo no predice lluvia. Cada línea que cae es lluvia pronosticada.</p>`
      : `<div class="leyenda"><span>${R.stops[0][0]}</span><span class="rampa" style="background:linear-gradient(90deg,${R.stops.map(x => `rgb(${x[1]})`).join(",")})"></span><span>${R.stops[R.stops.length - 1][0]} ${R.u}</span></div>
        ${capaMapa === "viento" ? '<p class="nota">Las líneas blancas siguen el viento que calcula el modelo a 3 km.</p>' : ""}`;
    $("#hoja").innerHTML = `${capaMapa === "riesgo" ? "" : `<div class="reproducir"><button class="play" id="play" aria-label="${reproduciendo ? "Pausar" : "Reproducir de 3 a 11 a. m."}">${ico(reproduciendo ? '<path d="M8 5v14M16 5v14"/>' : '<path d="M7 4l13 8-13 8z"/>')}</button>
        <div class="deslizador"><div class="hora-grande">${horaTxt(m.horas[horaMapa])}</div>
        <input type="range" id="hora" min="0" max="${m.horas.length - 1}" value="${horaMapa}" aria-label="Hora"></div></div>`}
      ${leyenda}<p class="info" id="info" aria-live="polite">Toca una celda para ver su valor, o un punto para abrir la estación.</p>`;
    const h = $("#hora"); if (h) h.oninput = ev => { parar(); horaMapa = +ev.target.value; refrescar(false); };
    const pl = $("#play"); if (pl) pl.onclick = () => {
      if (reproduciendo) parar(); else reproduciendo = setInterval(() => { if (!MAPA) return parar(); horaMapa = (horaMapa + 1) % m.horas.length; refrescar(false); }, 1100);
      hoja(); };
  };
  const refrescar = (todo) => { capa.setUrl(imagenCapa(capaMapa, horaMapa)); capa.setOpacity(capaMapa === "lluvia" ? 0 : 1);
    if (todo) { hoja(); animarCapa(pc); } else { const hg = $(".hora-grande"); if (hg) hg.textContent = horaTxt(m.horas[horaMapa]); const h = $("#hora"); if (h) h.value = horaMapa; } };
  P.querySelectorAll("[data-capa]").forEach(b => b.onclick = () => {
    capaMapa = b.dataset.capa; P.querySelectorAll("[data-capa]").forEach(x => x.setAttribute("aria-pressed", x === b)); refrescar(true); });
  P.querySelectorAll("[data-zoom]").forEach(b => b.onclick = () => MAPA.flyToBounds(b.dataset.zoom === "fundo" ? limitesFundo() : limites(), { duration: .9 }));
  MAPA.on("click", ev => {
    const r = Math.round(filaDe(ev.latlng.lat)), c = Math.round(colDe(ev.latlng.lng)), H = m.nivel.length, W = m.nivel[0].length;
    if (r < 0 || c < 0 || r >= H || c >= W) return;
    const val = capaMapa === "riesgo" ? ["sin horas largas de humedad alta", "5 h o más sobre 75 %", "5 h o más sobre 90 %"][m.nivel[r][c]]
      : capaMapa === "lluvia" ? `${lluviaEn(ev.latlng.lat, ev.latlng.lng, horaMapa)} mm (GFS)`
      : `${(m[capaMapa][horaMapa][r][c] / RAMPAS[capaMapa].div).toFixed(RAMPAS[capaMapa].div > 1 ? 1 : 0)} ${RAMPAS[capaMapa].u}`;
    $("#info").innerHTML = `Celda a <b>${D.terreno.dem[r][c].toLocaleString("es-PE")} m</b>, ${horaTxt(m.horas[horaMapa])}: ${val}.`;
  });
  hoja(); setTimeout(() => { if (MAPA) { MAPA.invalidateSize(); animarCapa(pc); } }, 60);
};

/* Lo que ya medimos (REPORTE_PRODUCTO.md): 12 meses, 6 estaciones del fundo, cada mes evaluado sin usarlo en el ajuste. */
const MEDIDO = `<section class="bloque"><h2>Lo que medimos en 12 meses</h2>
    <p class="nota">Diciembre 2025 a noviembre 2026, 6 estaciones del fundo, hora por hora.</p>
    <div class="duelo"><div class="gana"><span class="nota">Avisos de humedad alta acertados</span><b>80 %</b></div><div><span class="nota">GFS con la misma corrección</span><b>70 %</b></div></div>
    <p class="nota">De 641 días con humedad alta por estación. 1 de cada 5 avisos fue falso (GFS: 23 %).</p>
    <div class="duelo" style="margin-top:10px"><div class="gana"><span class="nota">Error de temperatura con corrección</span><b>1.4 °C</b></div><div><span class="nota">GFS con la misma corrección</span><b>1.5 °C</b></div></div>
    <p class="nota">GFS: 8.0 °C sin corregir.</p>
    <p class="nota">Medido con pronósticos de pocas horas: a un día el resultado será algo peor. Por eso la app pide anotar cómo amaneció.</p></section>`;
PANT.confianza = async () => {
  P.innerHTML = cielo("alba", `<h1>¿Cuánto acierta?</h1><p class="sub">Lo que habría dicho la app, comparado hora por hora con lo que midieron sus estaciones.</p>`) +
    `<div class="cuerpo" id="cf"><p class="nota">Cargando la comparación…</p></div>`;
  if (!V && CON_SERVIDOR && !D.ejemplo) { try { V = await (await fetch(api("validacion"), { headers: cabeceras() })).json(); } catch (e) { V = null; } }
  const cf = $("#cf"); if (!cf) return;
  const bit = Object.values(leer("bitacora", {}));
  const acierta = bit.filter(b => (b.r === "normal") === (b.pred === "ok")).length;
  const bitHtml = `<section class="bloque"><h2>Bitácora del fundo</h2><p class="nota">${bit.length ? `De ${bit.length} mañanas anotadas, la app acertó en <b>${acierta}</b> (${Math.round(acierta / bit.length * 100)} %). Se guarda en este celular.`
    : "Aún no hay mañanas anotadas. En cada estación, marca cómo amaneció."}</p></section>`;
  if (V && V.pendiente && V.corriendo) {
    cf.innerHTML = `<section class="bloque"><h2>Comparando con sus estaciones…</h2><p class="nota">Bajamos el GFS de las últimas dos semanas, corremos el modelo y lo comparamos hora por hora con lo que midieron. Tarda unos minutos; esta pantalla se actualiza sola.</p></section>` + bitHtml;
    setTimeout(() => { if (location.hash === "#/confianza") { V = null; render(); } }, 15000);
    return;
  }
  if (V && V.pendiente && V.hay_estaciones && V.error) {
    cf.innerHTML = `<section class="bloque"><h2>No se pudo comparar</h2><p class="nota">${esc(V.error.join(" "))}. Revisa la conexión a internet y vuelve a abrir esta pantalla.</p></section>` + bitHtml;
    V = null; return;
  }
  if (!V || V.pendiente) {
    cf.innerHTML = MEDIDO + `<details class="bloque"><summary>Comparar con las estaciones de su fundo</summary>
      <p class="nota" style="margin-top:8px">Con el historial de las estaciones, la app compara sola su pronóstico con lo que midieron. Para cargarlo, en la computadora que corre la app:</p>
      <p class="codigo">python app/preparar_estaciones.py --carpeta CARPETA_DE_LOS_EXCEL</p></details>` + bitHtml;
    V = null;
    return;
  }
  const t = V.todo_el_periodo, a = t.alerta_humedad, s = V.segunda_mitad, nom = id => (D.estaciones.find(e => e.id === id) || { nombre: id }).nombre;
  const duelo = (k, u) => `<div class="duelo"><div class="${t.modelo[k] <= t.gfs[k] ? "gana" : ""}"><span class="nota">Con nuestro modelo</span><b>${t.modelo[k]} ${u}</b></div>
    <div class="${t.gfs[k] < t.modelo[k] ? "gana" : ""}"><span class="nota">GFS sin modelo</span><b>${t.gfs[k]} ${u}</b></div></div>`;
  cf.innerHTML = `<p class="nota">Del ${esc(V.periodo[0])} al ${esc(V.periodo[1])}, ${V.horas_comparadas.toLocaleString("es-PE")} horas comparadas.</p>
    <section class="bloque"><h2>Error medio de temperatura</h2>${duelo("mae_T", "°C")}</section>
    <section class="bloque"><h2>Error medio de humedad</h2>${duelo("mae_HR", "%")}</section>
    <section class="bloque"><h2>Alerta de humedad acertada en ${Math.round(a.acierto * 100)} % de los días</h2>
      <p class="nota">${a.dias} días por estación: ${a.falsas_alarmas} falsas alarmas, ${a.no_avisadas} sin aviso y ${a.dias_con_alerta_real} con alerta real.</p></section>
    <section class="bloque"><h2>Corregido con su historial</h2>
      <p>Temperatura de ${s.sin_correccion.modelo.mae_T} a <b>${s.con_correccion.modelo.mae_T} °C</b>; humedad de ${s.sin_correccion.modelo.mae_HR} a <b>${s.con_correccion.modelo.mae_HR} %</b>.</p>
      <p class="nota">Ajustada con la primera mitad de los días y medida en la segunda.</p></section>
    ${V.por_estacion ? `<table><tr><th>Estación</th><th>Error T</th><th>Error HR</th><th>Alerta</th></tr>
      ${Object.entries(V.por_estacion).map(([id, m]) => `<tr><td>${esc(nom(id))}</td><td>${m.modelo.mae_T} °C</td><td>${m.modelo.mae_HR} %</td><td>${Math.round(m.alerta_humedad.acierto * 100)} %</td></tr>`).join("")}</table>` : ""}
    <p class="nota">${esc(V.nota)}</p>` + bitHtml;
};

PANT.perfil = () => {
  P.innerHTML = cielo("alba", `<h1>Tu perfil</h1><p class="sub">Cambia las acciones que ves en cada estación.</p>`) + `
    <div class="cuerpo claro">
      <div class="roles" role="radiogroup" aria-label="Perfil">${Object.entries(ROLES).map(([k, v]) =>
        `<button class="rol" role="radio" aria-checked="${k === rol}" data-rol="${k}"><span class="marca-rol"></span><span><b>${v.nombre}</b><small>${v.detalle}</small></span></button>`).join("")}</div>
      <details><summary>Cómo se decide el color</summary><table style="margin-top:10px">
        <tr><th>Qué</th><th>Moderado</th><th>Crítico</th></tr>
        <tr><td>Lluvia del día (GFS)</td><td>2 mm o más, o lluvia entre 3 y 11 a. m.*</td><td>10 mm o más</td></tr>
        <tr><td>Humedad, 3 a 9 a. m.</td><td>Sobre 75 % por 5 h seguidas, o bajo 30 %</td><td>Sobre 90 % por 5 h seguidas*</td></tr>
        <tr><td>Viento y DPV</td><td colspan="2">Solo valor; DPV con las líneas 5–35 hPa de su tablero</td></tr></table>
        <p class="nota" style="margin-top:8px">Umbrales del supervisor entrevistado. * Propuesta nuestra: con 75 % como rojo, el 92 % de los días de enero a abril saldrían en alerta según sus estaciones.</p></details>
      <details><summary>De dónde salen los datos</summary><ul class="nota" style="padding-left:18px;margin-top:8px;display:grid;gap:6px">
        <li>Pronóstico global GFS de Open-Meteo, cada hora.</li>
        <li>Nuestro modelo: 21 redes U-Net y un ridge que bajan humedad, temperatura y viento a celdas de 3 km. Lo entrenamos con datos WRF del Grupo IA-PUCP.</li>
        <li>La lluvia es la del GFS en cada estación: el modelo no la predice.</li>
        <li>La ubicación de las estaciones del fundo es privada: la versión pública usa estaciones de demostración.</li></ul></details>
      ${perfilExtra()}
      <button class="btn borde" id="instalar" hidden>Instalar en el celular</button>
    </div>`;
  P.querySelectorAll("[data-rol]").forEach(b => b.onclick = () => {
    rol = b.dataset.rol; guardar("rol", rol); P.querySelectorAll("[data-rol]").forEach(x => x.setAttribute("aria-checked", x === b)); toast("Perfil: " + ROLES[rol].nombre);
  });
  perfilExtraEventos();
  if (instalar) { const b = $("#instalar"); b.hidden = false; b.onclick = () => { instalar.prompt(); instalar = null; b.hidden = true; }; }
};

const PASOS = ["Bajando el pronóstico global (GFS)…", "Corriendo las 21 redes del modelo…", "Bajando a celdas de 3 km…", "Armando el semáforo de cada estación…"];
let paso = 0;
/* La versión en línea no calcula nada: sirve el último pronóstico (la marca la pone exportar_vercel.py). */
const EN_LINEA = document.documentElement.hasAttribute("data-instantanea");
function calculando() {
  $("#tabbar").hidden = true;
  P.innerHTML = `<div class="espera"><div class="sol-carga"></div><h2>${EN_LINEA ? "Pronóstico" : "Calculando el pronóstico"} a 3 km</h2>
    ${EN_LINEA ? "<p>Cargando el último pronóstico…</p>" : `<p id="paso">${PASOS[paso]}</p><p class="nota" style="color:#CBBEE2">La primera vez puede tardar hasta un minuto.</p>`}</div>`;
}

/* Sin servidor o sin pronóstico: explica qué hacer y ofrece un ejemplo marcado como tal. */
function sinDatos(motivo) {
  $("#tabbar").hidden = true;
  P.innerHTML = `<div class="espera"><div class="sol-carga" style="animation:none"></div>
    <h2>${CON_SERVIDOR ? "No se pudo calcular el pronóstico" : "Abre la app con su servidor"}</h2>
    <p>${CON_SERVIDOR ? esc(motivo) + ". Revisa que la computadora tenga internet y vuelve a intentar."
      : "Esta página necesita el servidor que corre el modelo. Cierra esta pestaña y abre <code>iniciar.bat</code> en la carpeta del proyecto; se abrirá sola en http://localhost:8000."}</p>
    <div class="acciones">${CON_SERVIDOR ? '<button class="btn alba" id="reintentar">Reintentar</button>' : ""}
      <button class="btn borde" id="ejemplo" style="color:#fff;border-color:#fff">Ver un ejemplo con datos de prueba</button></div></div>`;
  const re = $("#reintentar"); if (re) re.onclick = () => location.reload();
  $("#ejemplo").onclick = () => {
    const s = document.createElement("script"); s.src = "ejemplo.js";
    s.onload = () => { D = window.EJEMPLO; aviso("Ejemplo con datos de prueba: no es un pronóstico real.", "ejemplo"); location.hash = rol ? "#/inicio" : "#/portada"; render(); };
    s.onerror = () => toast("No se encontró el ejemplo.");
    document.head.appendChild(s);
  };
}

/* ------------------------------------------------------------------ navegación */
let instalar = null;
addEventListener("beforeinstallprompt", e => { e.preventDefault(); instalar = e; });
const TABS = ["inicio", "mapa", "asistente", "ordenes", "perfil"];
const PESTANA = { estacion: "inicio", accion: "inicio", confianza: "perfil", reporte: "ordenes" };

/* Una sola transición a la vez: dos encadenadas se superponen y el navegador aborta la primera. */
let transicion = null, transicionPinto = false;
function render() {
  if (transicion) {
    if (!transicionPinto) return;                 // la que está en curso pintará la pantalla de la dirección actual
    transicion.skipTransition(); pintar(); return;
  }
  const animar = document.startViewTransition && !document.hidden && !matchMedia("(prefers-reduced-motion: reduce)").matches && render.lista;
  render.lista = true;
  if (!animar) return pintar();
  transicionPinto = false;
  try { transicion = document.startViewTransition(() => { transicionPinto = true; pintar(); }); }
  catch (e) { transicion = null; return pintar(); }
  const nada = () => {};                          // si la animación falla, la pantalla ya cambió sin ella
  transicion.ready.catch(nada);
  transicion.updateCallbackDone.catch(e => console.error(e));
  transicion.finished.catch(nada).finally(() => { transicion = null; });
}
function pintar() {
  limpiarMapas(); P.classList.remove("lleno");
  const [nombre, arg] = location.hash.replace(/^#\/?/, "").split("/");
  if (!sesionActiva()) { if (nombre !== "ingreso") { location.hash = "#/ingreso"; return; } PANT.ingreso(); return; }
  if (nombre === "ingreso") { location.hash = rol ? "#/inicio" : "#/portada"; return; }
  if (!rol) { if (nombre !== "portada") { location.hash = "#/portada"; return; } }
  const n = PANT[nombre] ? nombre : "inicio";
  if (n === "portada") { $("#tabbar").hidden = true; parar(); P.scrollTop = 0; PANT.portada(); return; }
  if (!D) { cargando ? calculando() : sinDatos("Todavía no hay pronóstico"); return; }
  $("#tabbar").hidden = false;
  const activa = PESTANA[n] || n;
  document.querySelectorAll("[data-tab]").forEach(a => a.dataset.tab === activa ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  $("#indicador").style.transform = `translateX(${TABS.indexOf(activa) * 100}%)`;
  if (n !== "mapa") parar();
  P.scrollTop = 0;
  try { PANT[n](arg); } catch (e) { console.error(e); sinDatos("Error al mostrar la pantalla: " + e.message); }
}
addEventListener("hashchange", render);

/* Arranca cuando ya cargó operacion.js (ingreso, asistente, órdenes y reporte). */
addEventListener("DOMContentLoaded", async () => {
  if (CON_SERVIDOR && "serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
  if (!sesionActiva()) { cargando = false; render(); return; }   // primero, rostro o clave
  if (!rol) render();                 // la portada se ve mientras se calcula
  else calculando();
  if (!CON_SERVIDOR) { if (rol) sinDatos(""); }
  else {
    const reloj = setInterval(() => { paso = Math.min(paso + 1, PASOS.length - 1); const el = $("#paso"); if (el) el.textContent = PASOS[paso]; }, 2500);
    try { await cargar(false); cargando = false; if (rol || location.hash !== "#/portada") render(); }
    catch (e) {
      cargando = false;
      const u = leer("ultimo", null);
      if (u) { D = u; aviso(`Sin conexión: se muestra el pronóstico calculado el ${hora(u.generado)}.`); if (rol) render(); }
      else if (rol) sinDatos(e.message || "Sin respuesta del servidor");
    }
    clearInterval(reloj);
  }
});
