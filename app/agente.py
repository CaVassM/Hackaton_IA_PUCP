"""
ChecaYA · asistente del fundo. Responde con los datos del pronóstico (nuestro modelo a 3 km + lluvia del GFS) y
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

SISTEMA = """Eres el asistente de ChecaYA, una app para el Jefe de Fundo y el Supervisor de Riego de un fundo de arándano \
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
- Responde en español del Perú, muy breve (1 a 3 frases): las tarjetas muestran el detalle. Sin títulos ni listas \
largas. Usa *negrita* solo para la decisión o la cifra clave.
- Solo apruebas una orden si el profesional lo pide explícitamente."""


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
    {"name": "aprobar_orden", "description": "Aprueba una orden en borrador. Úsala SOLO si el profesional lo pide "
     "explícitamente (p. ej. «apruébala»). Después se envía por WhatsApp desde su tarjeta.",
     "input_schema": {"type": "object", "properties": {"id": {"type": "string", "description": "id de la orden"}},
                      "required": ["id"], "additionalProperties": False}, "strict": True},
    {"name": "listar_ordenes", "description": "Órdenes del día y su estado (borrador, aprobada, enviada, confirmada, cerrada).",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}, "strict": True},
    {"name": "generar_reporte", "description": "Prepara el reporte del día (semáforo, costos, órdenes y espacio para la "
     "firma del Jefe de Fundo) para imprimir o guardar en PDF.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}, "strict": True},
]


class Contexto:
    def __init__(self, D, modo, costos, rol):
        self.D, self.modo, self.costos, self.rol = D, modo, costos, rol
        self.tarjetas, self.sugerencias = [], []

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
            self.tarjetas.append(_tarjeta_estacion(e))
            return OP.ficha(e)
        if nombre == "estimar_costos":
            e = OP.buscar_estacion(self.D, entrada.get("estacion", "")) if entrada.get("estacion") else None
            c = OP.estimar_costos(self.D, self.costos, e)
            self.tarjetas.append({"tipo": "costos", **{k: c[k] for k in ("filas", "total_reprogramar_soles",
                                  "total_insumo_en_riesgo_soles", "aplicadores_extra", "aplicadores_normales", "horas_utiles_promedio")}})
            return c
        if nombre == "proponer_orden":
            e = OP.buscar_estacion(self.D, entrada.get("estacion", "")) if entrada.get("estacion") else None
            o = OP.crear(self.modo, entrada.get("destino", "sanidad"), entrada.get("instruccion", ""), self.D["dia"],
                         e["nombre"] if e else None, origen="asistente", autor="Asistente ChecaYA")
            self.tarjetas.append({"tipo": "orden", "orden": o})
            return {"orden_creada": o["id"], "estado": "borrador", "destino": o["destino_nombre"],
                    "nota": "Queda en borrador hasta que el Jefe de Fundo la apruebe en Órdenes."}
        if nombre == "aprobar_orden":
            o = OP.cambiar(self.modo, entrada.get("id", ""), "aprobada", self.rol)
            self.tarjetas.append({"tipo": "orden", "orden": o})
            return {"aprobada": o["id"], "destino": o["destino_nombre"]}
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
    t = unicodedata.normalize("NFKD", str(t).lower())
    return "".join(c for c in t if not unicodedata.combining(c))


DEST_PALABRAS = {"rrhh": ("rrhh", "rr. hh", "rr hh", "recursos humanos", "logistica", "cuadrilla", "personal", "gente",
                          "trabajadores", "jornal"),
                 "riego": ("riego", "regar", "fertiliz", "fertirriego", "abono"),
                 "sanidad": ("sanidad", "fitosanit", "aplicador", "fumig")}
# Cada intención con sus palabras (texto sin tildes). Gana la que más palabras encuentra.
INTENCIONES = {
    "saludo": r"^(hola|buenas|buenos dias|buenas tardes|buenas noches|hey|que tal)\b",
    "gracias": r"\b(gracias|grax|ok|okey|listo|perfecto|genial|excelente|chevere|de acuerdo|entendido)\b",
    "ayuda": r"que (puedes|sabes) hacer|ayuda|como funciona|que haces|para que sirves|como te uso",
    "aprobar": r"\b(aprueba|apruebala|apruebalas|aprobar|autoriza|autorizo|dale el visto|visto bueno)\b",
    "enviar": r"\b(whatsapp|wsp|wasap|whats|wpp)\b|\b(envia|enviala|mandala|manda|enviar|comparte|reenvia)\b",
    "costos": r"cost|cuanto (sale|cuesta|pierdo|perderia|gasto|me cuesta)|gasto|plata|soles|dinero|ahorr|pierdo|perdida|presupuesto|vale la pena",
    "cuadrilla": r"aplicadores|cuadrilla|\bgente\b|personal|trabajadores|jornal|operarios|mano de obra",
    "lluvia": r"llov|lluvia|llueve|precipit|aguacero|garua",
    "humedad": r"humed|neblina|niebla|rocio|mojad|\bhr\b",
    "viento": r"viento|ventea|deriva|rafaga",
    "temperatura": r"temperatura|frio|helada|calor|grados|termic",
    "ventana": r"a que hora|que hora|\bhora\b|horario|ventana|temprano|madrugada|cuando (aplico|aplicar|fumigo|empiezo)",
    "decision": r"conviene|se puede|puedo|aplico|aplicar|fumig|pulveriz|se aplica|sale la aplicacion|va la aplicacion|reprogram|que hago|que hacemos|mañana|manana|pronostico|como (esta|amanece|viene)",
    "riego": r"fertiliz|riego|regar|abono|fertirriego|nutrient",
    "confianza": r"confiable|confianza|acierta|precision|preciso|exact|seguro|que tan bueno|modelo|error",
    "reporte": r"reporte|informe|\bpdf\b|imprim|acta|resumen del dia",
    "ordenes": r"\bordenes\b|pendientes|estado de (la|las) orden|que (orden|ordenes) hay|seguimiento",
    "mapa": r"\bmapa\b|zona|zonas|donde (esta|hay)|satelit",
    "orden_nueva": r"\b(avisa|avisale|avisales|avisar|ordena|ordenale|notifica|programa|pide|pidele|dile|diles|coordina|solicita)\b",
}


def _estacion_en(D, t):
    for e in D["estaciones"]:
        n = _norm(e["nombre"])
        if n in t or _norm(e["id"]) in t.split():
            return e
    m = re.search(r"(?:estacion|est\.?|la|sector)\s+([a-z0-9])\b", t)
    return OP.buscar_estacion(D, "estación " + m.group(1)) if m else None


def _lista(nombres):
    return ", ".join(nombres[:-1]) + " y " + nombres[-1] if len(nombres) > 1 else (nombres[0] if nombres else "ninguna")


def _ventana_de(e):
    """«Estación A de 8 a 9 a. m.», «… a las 9 a. m.» o «… sin ventana segura», para el texto de una orden."""
    v = OP.ficha(e)["mejor_ventana"]
    if not v:
        return f"{e['nombre']} sin ventana segura" if e["estado"] == "cri" else f"{e['nombre']} sin ventana"
    return f"{e['nombre']} {v}" if v.startswith("a las") else f"{e['nombre']} de {v}"


def _intenciones(t):
    return [k for k, rx in INTENCIONES.items() if re.search(rx, t)]


def _barras(ctx, titulo, clave, unidad, filas):
    ctx.tarjetas.append({"tipo": "barras", "titulo": titulo, "clave": clave, "unidad": unidad, "filas": filas})


def _variable(ctx, clave, e):
    """Respuesta corta de una variable (todo el fundo o una estación) con su tarjeta de barras."""
    D = ctx.D
    lista = [e] if e else D["estaciones"]
    nom = {"lluvia": "Lluvia del día", "humedad": "Humedad promedio 3–9 a. m.", "viento": "Viento máximo", "temperatura": "Temperatura mínima"}[clave]
    uni = {"lluvia": "mm", "humedad": "%", "viento": "km/h", "temperatura": "°C"}[clave]
    filas = [{"nombre": x["nombre"], "id": x["id"], "valor": x["variables"][clave]["valor"], "estado": x["variables"][clave]["estado"]} for x in lista]
    if e:
        f = OP.ficha(e)
        _barras(ctx, nom, clave, uni, filas)
        ctx.tarjetas.append(_tarjeta_estacion(e))
        txt = {"lluvia": f"En *{e['nombre']}* se esperan *{f['lluvia_mm_dia']} mm* en el día." + (" Suficiente para mover el turno." if f["lluvia_estado"] != "ok" else " No frena la aplicación."),
               "humedad": f"En *{e['nombre']}*: *{f['humedad_prom']} %* de promedio. {f['humedad_detalle']}.",
               "viento": f"En *{e['nombre']}* el viento llega a *{f['viento_max_kmh']} km/h*." + (" Calmo: no hay deriva." if f["viento_max_kmh"] < 10 else " Ojo con la deriva al aplicar."),
               "temperatura": f"En *{e['nombre']}* la mínima de madrugada es *{f['temp_min_c']} °C*."}[clave]
        return txt
    _barras(ctx, nom, clave, uni, filas)
    vals = [r["valor"] for r in filas]
    mx = max(filas, key=lambda r: r["valor"])
    malas = [r["nombre"] for r in filas if r["estado"] not in ("ok", "na")]
    if clave == "lluvia":
        if not malas:
            return "No se espera lluvia que frene la aplicación en ninguna estación."
        return f"Sí: lluvia en {len(malas)} de {len(filas)} estaciones, hasta *{mx['valor']} mm* en {mx['nombre']}."
    if clave == "humedad":
        if not malas:
            return "Humedad bajo control en todas las estaciones: la planta absorbe bien."
        return f"Humedad alta sostenida en {len(malas)} de {len(filas)} estaciones (pico *{mx['valor']} %* en {mx['nombre']}). Con eso la planta absorbe cerca de la mitad del insumo."
    if clave == "viento":
        return f"Viento suave: máximo *{mx['valor']} km/h* ({mx['nombre']})." + (" Sin riesgo de deriva." if mx["valor"] < 10 else " Revisar deriva en esa estación.")
    mn = min(filas, key=lambda r: r["valor"])
    return f"Mínimas de *{mn['valor']} °C* ({mn['nombre']}) a *{max(vals)} °C*." + (" Riesgo de helada." if mn["valor"] <= 2 else " Sin riesgo de helada.")


def _tarjeta_estacion(e):
    f = OP.ficha(e)
    return {"tipo": "estacion", "id": e["id"], "nombre": e["nombre"], "estado": e["estado"], "ventana": f["mejor_ventana"],
            "lluvia": f["lluvia_mm_dia"], "humedad": f["humedad_prom"], "viento": f["viento_max_kmh"], "dpv": f["dpv_hpa"],
            "tmin": f["temp_min_c"], "barra": [{"h": b["h"], "e": b["e"]} for b in e["barra"]]}


def _estacion_previa(D, historial):
    for h in reversed(historial or []):
        e = _estacion_en(D, _norm(h.get("texto", "")))
        if e:
            return e
    return None


def _destino_en(t):
    return next((k for k, pal in DEST_PALABRAS.items() if any(p in t for p in pal)), None)


def responder_local(mensaje, ctx, historial=None):
    texto = _responder_local(mensaje, ctx, historial)
    return re.sub(r"\.(\*?)\.", r".\1", texto)              # «a. m.*.» → «a. m.*»


def _responder_local(mensaje, ctx, historial=None):
    D, t = ctx.D, _norm(mensaje)
    I = _intenciones(t)
    e = _estacion_en(D, t)
    destino = _destino_en(t)
    malas = [x for x in D["estaciones"] if x["estado"] != "ok"]
    ctx.sugerencias = []
    sug = lambda *x: ctx.sugerencias.extend(x)

    # Conversación
    if "saludo" in I and set(I) <= {"saludo", "gracias"}:
        sug("¿Se aplica mañana?", "¿Va a llover?", "¿Cuánto cuesta reprogramar?")
        return "¡Hola! Ya revisé el pronóstico de la madrugada. ¿Qué quieres decidir?"
    if "gracias" in I and set(I) <= {"gracias", "saludo"} and len(t.split()) <= 5:
        sug("Genera el reporte del día", "¿Qué órdenes hay pendientes?")
        return "Con gusto. Aquí estoy si cambia algo."
    if "ayuda" in I:
        sug("¿Se aplica mañana?", "Avisa a Sanidad", "¿Cuánto cuesta reprogramar?", "Genera el reporte del día")
        return ("Te digo si mañana se aplica, a qué hora y cuánto cuesta cada opción. También dejo órdenes para Sanidad, Riego "
                "o RR. HH., las apruebas y salen por WhatsApp.")

    # Acciones sobre órdenes
    if "aprobar" in I:
        ordenes = OP.listar(ctx.modo, D["dia"])
        cand = [o for o in ordenes if o["estado"] == "borrador" and (not destino or o["destino"] == destino)]
        if not cand:
            sug("Avisa a Sanidad", "¿Qué órdenes hay pendientes?")
            return "No hay órdenes por aprobar." + (" Pídeme una, por ejemplo «avisa a Sanidad»." if not ordenes else "")
        todas = re.search(r"\b(todas|todo|todos)\b", t)
        hechas = []
        for o in (cand if todas else cand[:1]):
            hechas.append(ctx.ejecutar("aprobar_orden", {"id": o["id"]}))
        sug("Envíala por WhatsApp", "¿Qué órdenes hay pendientes?")
        return (f"Aprobé {len(hechas)} órdenes." if len(hechas) > 1 else f"Aprobada la orden para *{hechas[0]['destino']}*.") + " Ahora envíala por WhatsApp."
    if "enviar" in I and ("orden_nueva" not in I or re.search(r"\b(la orden|las ordenes|el aviso|el resumen|el reporte)\b", t)) and not destino:
        if re.search(r"resumen|reporte|semaforo|pronostico|todo", t):
            ctx.tarjetas.append({"tipo": "whatsapp", "que": "resumen", "area": "sanidad"})
            return "Listo el resumen del día para WhatsApp. Elige a quién y se abre el chat."
        ordenes = OP.listar(ctx.modo, D["dia"])
        o = next((x for x in ordenes if x["estado"] == "aprobada"), None) or next((x for x in ordenes if x["estado"] == "borrador"), None)
        if not o:
            ctx.tarjetas.append({"tipo": "whatsapp", "que": "resumen", "area": "sanidad"})
            return "No hay órdenes para enviar; te dejo el resumen del día listo para WhatsApp."
        ctx.tarjetas.append({"tipo": "orden", "orden": o})
        return ("Aquí está: toca *Enviar por WhatsApp*." if o["estado"] == "aprobada"
                else "Esa orden aún no está aprobada. Apruébala y sale por WhatsApp.")
    if "orden_nueva" in I or ("enviar" in I and destino):
        destino = destino or "sanidad"
        objetivo = [e] if e else malas
        if not objetivo:
            ctx.ejecutar("resumen_dia", {})
            return "Todo está en verde: no hace falta una orden."
        nombres = [x["nombre"] for x in objetivo]
        ventanas = [_ventana_de(x) for x in objetivo]
        c = OP.estimar_costos(D, ctx.costos)
        extra = f" (+{c['aplicadores_extra']} aplicadores)" if c.get("aplicadores_extra") else ""
        texto = {"sanidad": f"Reprogramar o ajustar la aplicación de madrugada en {_lista(nombres)}. Si se aplica, usar la mejor ventana: {'; '.join(ventanas)}",
                 "riego": f"Revisar el fertirriego en {_lista(nombres)}: con humedad alta la planta absorbe cerca de la mitad. Evaluar reducir la dosis.",
                 "rrhh": f"Prever cuadrilla extra{extra} para cerrar la aplicación antes de las 11:00 en {_lista(nombres)}."}[destino]
        r = ctx.ejecutar("proponer_orden", {"destino": destino, "instruccion": texto, "estacion": e["nombre"] if e else ""})
        sug("Apruébala", "¿Cuánto cuesta reprogramar?")
        return f"Te dejé la orden para *{r['destino']}*. Revísala: con *Aprobar* queda lista para WhatsApp."

    if "reporte" in I:
        ctx.ejecutar("generar_reporte", {})
        sug("Envía el resumen por WhatsApp")
        return "Tu reporte del día está listo para firmar e imprimir."
    if "ordenes" in I:
        r = ctx.ejecutar("listar_ordenes", {})
        n, borr = len(r["ordenes"]), sum(o["estado"] == "borrador" for o in r["ordenes"])
        if not n:
            sug("Avisa a Sanidad", "Avisa a RR. HH.")
            return "Aún no hay órdenes para esta madrugada."
        sug(*(["Apruébalas todas"] if borr else []), "Genera el reporte del día")
        if n == 1:
            return "1 orden" + ("; *por aprobar*." if borr else ", ya aprobada.")
        return f"{n} órdenes" + (f"; *{borr} por aprobar*." if borr else ", todas aprobadas.")

    # Dinero y gente
    if "costos" in I or "cuadrilla" in I:
        c = ctx.ejecutar("estimar_costos", {"estacion": e["nombre"] if e else ""})
        if c["total_insumo_en_riesgo_soles"] == 0 and not c.get("aplicadores_extra"):
            return "Mañana no hay costo extra: se aplica en el turno normal."
        sug("Avisa a RR. HH.", "Ajustar mis costos")
        if "cuadrilla" in I and "costos" not in I:
            if c.get("aplicadores_extra"):
                return (f"Sí: con {c['horas_utiles_promedio']} h útiles de 7 necesitas *+{c['aplicadores_extra']} aplicadores* "
                        f"sobre tus {c['aplicadores_normales']} (~S/ {c['total_reprogramar_soles']:,}).")
            return "No hace falta gente extra: alcanzan las horas del turno."
        return (f"Reprogramar: ~*S/ {c['total_reprogramar_soles']:,}*. Aplicar igual: ~*S/ {c['total_insumo_en_riesgo_soles']:,}* "
                "de insumo en riesgo. Estimación con tus supuestos; decides tú.")

    # Variables, con memoria de la estación de la que se venía hablando
    sigue = re.match(r"^[¿¡\s]*(y|e)\b", t) or re.search(r"\b(ahi|alli|esa estacion|en esa)\b", t)
    e_ctx = e or (_estacion_previa(D, historial) if sigue else None)
    for clave in ("lluvia", "humedad", "viento", "temperatura"):
        if clave in I:
            sug(*(["¿A qué hora conviene en " + e_ctx["nombre"] + "?"] if e_ctx else ["¿Se aplica mañana?"]), "¿Cuánto cuesta reprogramar?")
            return _variable(ctx, clave, e_ctx)
    if "riego" in I:
        hum = [x for x in D["estaciones"] if x["variables"]["humedad"]["estado"] != "ok"]
        sug("Avisa a Riego")
        if not hum:
            return "Riego normal: la humedad no frena la absorción del fertilizante."
        _variable(ctx, "humedad", None)
        return f"Con humedad alta en {_lista([x['nombre'] for x in hum])}, la planta absorbe ~la mitad: *posterga o reduce el fertirriego* ahí."
    if "confianza" in I:
        ctx.tarjetas.append({"tipo": "confianza", "aciertos": 80, "aciertos_gfs": 70, "error_t": 1.4, "error_t_gfs": 1.5,
                             "estaciones": [{"nombre": x["nombre"], "nivel": x["confianza"]["nivel"]} for x in (([e] if e else D["estaciones"]))]})
        sug("¿Se aplica mañana?")
        return "En 12 meses acertó *8 de cada 10* alertas de humedad (el GFS, 7). Para mañana, las 21 redes del modelo coinciden."
    if "mapa" in I:
        ctx.tarjetas.append({"tipo": "enlace", "titulo": "Mapa de 3 km", "detalle": "Riesgo, humedad, viento y lluvia hora por hora", "href": "#/mapa"})
        return "Mira las zonas en el mapa de 3 km."
    if ("ventana" in I or "decision" in I) and e_ctx:
        f = ctx.ejecutar("consultar_estacion", {"estacion": e_ctx["nombre"]})
        sug(f"¿Va a llover en {e_ctx['nombre']}?", "Avisa a Sanidad")
        v = (f"mejor ventana *{f['mejor_ventana']}*" if f["mejor_ventana"]
             else "sin ventana segura" if f["estado"] == "cri" else "sin ventana buena antes de las 9")
        return f"*{f['nombre']}: {f['decision_sugerida']}*, {v}."
    if e is not None:
        ctx.ejecutar("consultar_estacion", {"estacion": e["nombre"]})
        f = OP.ficha(e)
        sug(f"¿Va a llover en {e['nombre']}?", "Avisa a Sanidad")
        return f"*{f['nombre']}: {f['decision_sugerida']}*" + (f", mejor ventana {f['mejor_ventana']}." if f["mejor_ventana"]
                                                              else ", sin ventana segura." if f["estado"] == "cri" else ".")

    # Por defecto: la decisión del día
    r = ctx.ejecutar("resumen_dia", {})
    n = r["conteo"]
    total = len(D["estaciones"])
    sug("¿Cuánto cuesta reprogramar?", "Avisa a Sanidad", "¿Va a llover?")
    if not malas:
        return f"*Se aplica en las {total} estaciones.* Turno normal de 3 a 9 a. m."
    if n["cri"] == total:
        return f"*Reprogramar en las {total} estaciones.* Te marco la mejor ventana de cada una."
    partes = [f"se aplica en {n['ok']}" if n["ok"] else "", f"con cuidado en {n['mod']}" if n["mod"] else "", f"*reprogramar en {n['cri']}*" if n["cri"] else ""]
    return "Mañana: " + ", ".join(p for p in partes if p) + "."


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
            return {"texto": texto or "Listo.", "tarjetas": ctx.tarjetas, "sugerencias": [], "motor": "claude"}
        except Exception as ex:                                       # sin internet, clave inválida, límite…
            ctx.tarjetas = []
            texto = responder_local(mensaje, ctx, historial)
            return {"texto": texto, "tarjetas": ctx.tarjetas, "sugerencias": ctx.sugerencias, "motor": "local",
                    "aviso": f"Claude no respondió ({type(ex).__name__}); contesté en modo local."}
    texto = responder_local(mensaje, ctx, historial)
    return {"texto": texto, "tarjetas": ctx.tarjetas, "sugerencias": ctx.sugerencias, "motor": "local"}
