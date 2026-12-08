"""
ChecaYa! · asistente del fundo. Responde con los datos del pronóstico (nuestro modelo a 3 km + lluvia del GFS) y
ejecuta acciones: resumen, ficha de una estación, costos, órdenes (como BORRADOR, para que el profesional apruebe)
y el reporte del día.

Dos motores con las mismas herramientas:
  - Claude (si hay ANTHROPIC_API_KEY en el entorno o en ../estaciones_privado/.env): conversa y elige herramientas.
  - Local (sin clave, sin internet): entiende pedidos frecuentes en español. Así el jurado puede probarlo tal cual.
La clave nunca va en el código ni en el repositorio.
"""
import json
import os
import re
import unicodedata

import operaciones as OP

MODELO_IA = os.environ.get("CHECAYA_MODELO", "claude-opus-5-5")
MAX_VUELTAS = 6

SISTEMA = """Eres el asistente de ChecaYa!, una app para el Jefe de Fundo y el Supervisor de Riego de un fundo de arándano \
en el Callejón de Huaylas (Caraz y Yungay, Áncash). Ayudas a decidir hoy en la tarde si la aplicación de la madrugada \
de mañana (3:00 a 9:00, hasta 11:00 si llueve) va, se hace con cuidado o se reprograma, estación por estación.

Cómo trabajas:
- Toda cifra sale de tus herramientas. Humedad, temperatura y viento vienen del modelo de downscaling del equipo \
(celdas de 3 km); la lluvia es la del GFS en cada estación. No inventes datos ni horas.
- Tú propones; la decisión final es del profesional. Las órdenes que creas quedan como borrador hasta que el Jefe de \
Fundo las apruebe en la pantalla Órdenes. Dilo cuando crees una.
- Los costos son estimaciones con supuestos que el usuario puede cambiar en Perfil; preséntalos así.
- Umbrales del fundo: humedad sobre 75 % por 5 h seguidas frena la absorción del fertilizante; lluvia de 10 mm o más \
en el día puede partir la baya. Rojo de humedad: 5 h sobre 90 % (propuesta del equipo).
- Responde en español del Perú, breve y directo (2 a 5 frases o una lista corta), sin markdown de títulos. \
Usa *negrita* solo para la decisión."""


# --------------------------------------------------------------------------- herramientas
HERRAMIENTAS = [
    {"name": "resumen_dia", "description": "Semáforo de todas las estaciones para la madrugada objetivo: estado, decisión "
     "sugerida, mejor ventana, lluvia y humedad. Úsala primero para preguntas generales.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}, "strict": True},
    {"name": "consultar_estacion", "description": "Ficha de una estación: variables de 3 a 11 a. m. hora por hora, "
     "mejor ventana, confianza del modelo y altitud de su celda de 3 km.",
     "input_schema": {"type": "object", "properties": {"estacion": {"type": "string", "description": "Nombre o id de la estación"}},
                      "required": ["estacion"], "additionalProperties": False}, "strict": True},
    {"name": "estimar_costos", "description": "Compara reprogramar (cuadrilla extra) con aplicar igual (insumo en riesgo "
     "por humedad o lluvia), con los supuestos de costos del usuario. Estacion vacía = todo el fundo.",
     "input_schema": {"type": "object", "properties": {"estacion": {"type": "string", "description": "Nombre de la estación, o vacío"}},
                      "required": ["estacion"], "additionalProperties": False}, "strict": True},
    {"name": "proponer_orden", "description": "Crea una orden en BORRADOR para un área (sanidad, riego o rrhh). No se "
     "envía: el Jefe de Fundo la aprueba y la manda por WhatsApp desde la pantalla Órdenes.",
     "input_schema": {"type": "object", "properties": {
         "destino": {"type": "string", "enum": ["sanidad", "riego", "rrhh"]},
         "instruccion": {"type": "string", "description": "Instrucción concreta, con estación y horario"},
         "estacion": {"type": "string", "description": "Estación a la que aplica, o vacío"}},
         "required": ["destino", "instruccion", "estacion"], "additionalProperties": False}, "strict": True},
    {"name": "listar_ordenes", "description": "Órdenes del día y su estado (borrador, aprobada, enviada, confirmada, cerrada).",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}, "strict": True},
    {"name": "generar_reporte", "description": "Prepara el reporte del día (semáforo, costos, órdenes y espacio para la "
     "firma del Jefe de Fundo) para imprimir o guardar en PDF.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}, "strict": True},
]


class Contexto:
    def __init__(self, D, modo, costos, rol):
        self.D, self.modo, self.costos, self.rol = D, modo, costos, rol
        self.tarjetas = []

    def ejecutar(self, nombre, entrada):
        entrada = entrada or {}
        if nombre == "resumen_dia":
            r = OP.resumen(self.D)
            self.tarjetas.append({"tipo": "resumen", "conteo": r["conteo"], "dia": r["dia"],
                                  "estaciones": [{"nombre": e["nombre"], "estado": e["estado"], "ventana": OP.ficha(e)["mejor_ventana"]}
                                                 for e in self.D["estaciones"]]})
            return r
        if nombre == "consultar_estacion":
            e = OP.buscar_estacion(self.D, entrada.get("estacion", ""))
            if e is None:
                return {"error": "No encontré esa estación. Estaciones: " + ", ".join(x["nombre"] for x in self.D["estaciones"])}
            f = OP.ficha(e)
            self.tarjetas.append({"tipo": "estacion", "id": e["id"], "nombre": e["nombre"], "estado": e["estado"],
                                  "ventana": f["mejor_ventana"], "lluvia": f["lluvia_mm_dia"], "humedad": f["humedad_prom"],
                                  "viento": f["viento_max_kmh"], "dpv": f["dpv_hpa"], "tmin": f["temp_min_c"]})
            return f
        if nombre == "estimar_costos":
            e = OP.buscar_estacion(self.D, entrada.get("estacion", "")) if entrada.get("estacion") else None
            c = OP.estimar_costos(self.D, self.costos, e)
            self.tarjetas.append({"tipo": "costos", **{k: c[k] for k in ("filas", "total_reprogramar_soles",
                                  "total_insumo_en_riesgo_soles", "aplicadores_extra", "aplicadores_normales", "horas_utiles_promedio")}})
            return c
        if nombre == "proponer_orden":
            e = OP.buscar_estacion(self.D, entrada.get("estacion", "")) if entrada.get("estacion") else None
            o = OP.crear(self.modo, entrada.get("destino", "sanidad"), entrada.get("instruccion", ""), self.D["dia"],
                         e["nombre"] if e else None, origen="asistente", autor="Asistente ChecaYa!")
            self.tarjetas.append({"tipo": "orden", "orden": o})
            return {"orden_creada": o["id"], "estado": "borrador", "destino": o["destino_nombre"],
                    "nota": "Queda en borrador hasta que el Jefe de Fundo la apruebe en Órdenes."}
        if nombre == "listar_ordenes":
            ordenes = OP.listar(self.modo, self.D["dia"])
            self.tarjetas.append({"tipo": "ordenes", "ordenes": ordenes[:8]})
            return {"ordenes": [{k: o[k] for k in ("id", "destino_nombre", "estacion", "instruccion", "estado")} for o in ordenes]}
        if nombre == "generar_reporte":
            self.tarjetas.append({"tipo": "reporte", "dia": self.D["dia"]})
            return {"listo": True, "como": "Se abre en la tarjeta 'Ver reporte'; desde ahí se imprime o se guarda en PDF."}
        return {"error": f"Herramienta desconocida: {nombre}"}


# --------------------------------------------------------------------------- motor local (sin clave)
def _norm(t):
    t = unicodedata.normalize("NFKD", t.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


DEST_PALABRAS = {"sanidad": ("sanidad", "fitosanit", "aplicador", "aplicacion"),
                 "riego": ("riego", "fertiliz", "fertirriego"),
                 "rrhh": ("rrhh", "rr. hh", "recursos humanos", "logistica", "cuadrilla", "personal", "jornal")}


def _estacion_en(D, t):
    for e in D["estaciones"]:
        n = _norm(e["nombre"])
        if n in t or _norm(e["id"]) in t.split():
            return e
    m = re.search(r"estacion\s+([a-z0-9]+)\b", t)
    return OP.buscar_estacion(D, m.group(1)) if m else None


def _lista(nombres):
    return ", ".join(nombres[:-1]) + " y " + nombres[-1] if len(nombres) > 1 else (nombres[0] if nombres else "ninguna")


def responder_local(mensaje, ctx):
    D, t = ctx.D, _norm(mensaje)
    e = _estacion_en(D, t)
    quiere_orden = re.search(r"\b(avisa|avisale|avisar|ordena|orden|manda|mandale|envia|enviale|notifica|programa|pide)\b", t)
    if quiere_orden and not re.search(r"\b(ordenes|pendientes)\b", t):
        destino = next((k for k, pal in DEST_PALABRAS.items() if any(p in t for p in pal)), "sanidad")
        objetivo = [e] if e else [x for x in D["estaciones"] if x["estado"] != "ok"]
        if not objetivo:
            ctx.ejecutar("resumen_dia", {})
            return "Todas las estaciones están en verde: no hace falta una orden. Se mantiene el plan de madrugada."
        nombres = [x["nombre"] for x in objetivo]
        ventanas = [f"{x['nombre']} de {OP.ficha(x)['mejor_ventana']}" if OP.ficha(x)["mejor_ventana"]
                    else f"{x['nombre']} sin ventana buena" for x in objetivo]
        texto = {"sanidad": f"Reprogramar o ajustar la aplicación de madrugada en {_lista(nombres)}. "
                            f"Si se aplica, usar la mejor ventana: {'; '.join(ventanas)}",
                 "riego": f"Revisar el fertirriego en {_lista(nombres)}: con humedad alta la planta absorbe cerca de la mitad.",
                 "rrhh": f"Prever cuadrilla extra para cerrar la aplicación antes de las 11:00 en {_lista(nombres)}."}[destino]
        r = ctx.ejecutar("proponer_orden", {"destino": destino, "instruccion": texto, "estacion": e["nombre"] if e else ""})
        return (f"Dejé lista una orden para *{r['destino']}*. Está en *borrador*: revísala y apruébala en Órdenes; "
                "desde ahí sale por WhatsApp.")
    if re.search(r"cost|cuanto (sale|cuesta)|gasto|presupuesto|plata|soles|ahorr", t):
        c = ctx.ejecutar("estimar_costos", {"estacion": e["nombre"] if e else ""})
        if c["total_insumo_en_riesgo_soles"] == 0:
            return "Con el pronóstico de mañana no hay costo extra: todas las estaciones permiten aplicar en el turno normal."
        return (f"Reprogramar costaría ~*S/ {c['total_reprogramar_soles']:,}* en jornales "
                f"(+{c['aplicadores_extra']} aplicadores, {c['horas_utiles_promedio']} h útiles de 7). Aplicar igual pone en "
                f"riesgo ~*S/ {c['total_insumo_en_riesgo_soles']:,}* de insumo. Son estimaciones con tus supuestos de Perfil; "
                "la decisión es tuya.")
    if re.search(r"reporte|informe|pdf|imprim", t):
        ctx.ejecutar("generar_reporte", {})
        return "Tu reporte del día está listo: semáforo, costos estimados, órdenes y espacio para tu firma."
    if re.search(r"\b(ordenes|pendientes|aprobar|aprobadas|enviadas)\b", t):
        r = ctx.ejecutar("listar_ordenes", {})
        n = len(r["ordenes"])
        borr = sum(o["estado"] == "borrador" for o in r["ordenes"])
        if not n:
            return "Todavía no hay órdenes para este día. Pídeme, por ejemplo: «avisa a Sanidad»."
        total = "Hoy hay 1 orden" if n == 1 else f"Hoy hay {n} órdenes"
        pend = "" if not borr else ("; 1 espera tu aprobación" if borr == 1 else f"; {borr} esperan tu aprobación")
        return total + pend + "."
    if e is not None:
        f = ctx.ejecutar("consultar_estacion", {"estacion": e["nombre"]})
        v = f"mejor ventana de {f['mejor_ventana']}" if f["mejor_ventana"] else "sin una ventana buena antes de las 9"
        return (f"*{f['nombre']}: {f['decision_sugerida']}* ({v}). Humedad promedio {f['humedad_prom']} % "
                f"({f['humedad_detalle'].lower()}), lluvia {f['lluvia_mm_dia']} mm en el día, viento máx. "
                f"{f['viento_max_kmh']} km/h. Confianza del modelo: {f['confianza']}.")
    if re.search(r"hola|buenas|que puedes|ayuda|como funciona", t):
        return ("Hola. Puedo decirte si mañana se aplica en cada estación, comparar costos de reprogramar, dejar órdenes "
                "listas para Sanidad, Riego o RR. HH. y armar el reporte del día. ¿Por dónde empezamos?")
    r = ctx.ejecutar("resumen_dia", {})
    n = r["conteo"]
    rojas = [x["nombre"] for x in r["estaciones"] if x["estado_texto"] == "Crítico"]
    amb = [x["nombre"] for x in r["estaciones"] if x["estado_texto"] == "Moderado"]
    partes = []
    if n["ok"]:
        partes.append(f"se aplica en {n['ok']}")
    if amb:
        partes.append(f"con cuidado en {_lista(amb)}")
    if rojas:
        partes.append(f"*reprogramar en {_lista(rojas)}*")
    return f"Para la madrugada del {OP.fecha_txt(r['dia'])}: {'; '.join(partes)}. Toca una estación para ver su ventana, o pídeme los costos."


# --------------------------------------------------------------------------- motor Claude
def hay_claude():
    if os.environ.get("CHECAYA_IA", "").lower() == "local":
        return False
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def responder_claude(mensaje, historial, ctx):
    import anthropic
    cliente = anthropic.Anthropic(timeout=60.0)
    mensajes = [{"role": "user" if h.get("rol") == "user" else "assistant", "content": str(h.get("texto", ""))[:2000]}
                for h in historial[-10:] if h.get("texto")]
    while mensajes and mensajes[0]["role"] != "user":
        mensajes.pop(0)
    mensajes.append({"role": "user", "content": f"[Perfil: {ctx.rol}] {mensaje}"})
    for _ in range(MAX_VUELTAS):
        r = cliente.beta.messages.create(
            model=MODELO_IA, max_tokens=16000, system=SISTEMA, tools=HERRAMIENTAS, messages=mensajes,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"], extra_body={"fallbacks": "default"})
        if r.stop_reason == "refusal":
            raise RuntimeError("rechazo")
        if r.stop_reason == "pause_turn":
            mensajes.append({"role": "assistant", "content": r.content})
            continue
        usos = [b for b in r.content if b.type == "tool_use"]
        if r.stop_reason != "tool_use" or not usos:
            return "".join(b.text for b in r.content if b.type == "text").strip()
        mensajes.append({"role": "assistant", "content": r.content})
        resultados = []
        for b in usos:
            try:
                salida, error = ctx.ejecutar(b.name, b.input if isinstance(b.input, dict) else {}), False
            except Exception as ex:                                   # la herramienta falla: Claude lo ve y sigue
                salida, error = {"error": str(ex)}, True
            resultados.append({"type": "tool_result", "tool_use_id": b.id, "is_error": error,
                               "content": json.dumps(salida, ensure_ascii=False, default=str)})
        mensajes.append({"role": "user", "content": resultados})
    return "Llegué al límite de pasos; revisa las tarjetas de arriba."


def responder(mensaje, historial, D, modo, costos=None, rol="jefe"):
    ctx = Contexto(D, modo, costos, "Supervisor de Riego" if rol == "riego" else "Jefe de Fundo")
    mensaje = str(mensaje or "").strip()[:1500]
    if not mensaje:
        return {"texto": "Escríbeme qué necesitas.", "tarjetas": [], "motor": "local"}
    if hay_claude():
        try:
            texto = responder_claude(mensaje, historial or [], ctx)
            return {"texto": texto or "Listo.", "tarjetas": ctx.tarjetas, "motor": "claude"}
        except Exception as ex:                                       # sin internet, clave inválida, límite…
            ctx.tarjetas = []
            texto = responder_local(mensaje, ctx)
            return {"texto": texto, "tarjetas": ctx.tarjetas, "motor": "local",
                    "aviso": f"Claude no respondió ({type(ex).__name__}); contesté en modo local."}
    return {"texto": responder_local(mensaje, ctx), "tarjetas": ctx.tarjetas, "motor": "local"}
