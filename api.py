import json
import logging
import random
import threading
from collections import defaultdict
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from flask import Flask, request, jsonify, g, redirect, send_file, abort
from flask_cors import CORS

from auth_service import AuthService
from auth_store import ROLES_VALIDOS, cargar_usuarios
from horario_generator import HorarioGenerator
from prolog_manager import MAX_CLASES_POR_MATERIA_DIA, atom

app = Flask(__name__)
CORS(app, origins=["http://127.0.0.1:5500", "http://localhost:5500", "http://127.0.0.1:5000", "null"], supports_credentials=True)
# Punto 4: "null" permite abrir index.html con doble clic (origen file:// -> null).
# Es aceptable solo para uso local. En producción debe quitarse y restringirse a los
# orígenes reales del frontend.
logger = logging.getLogger(__name__)

# Lock global para serializar todo el ciclo de generación (punto 8).
# pyswip usa un único motor Prolog por proceso y no es thread-safe.
_generacion_lock = threading.Lock()

# Servicio de autenticación: usa el mismo motor Prolog y carga usuarios.json.
AUTH = AuthService()

# Último horario generado; se filtra por rol en /api/horario.
_ultimo_horario = []

DIAS = ["lunes", "martes", "miercoles", "jueves", "viernes"]

_EQUIPO_POR_MATERIA = {
    "programación": "computadoras",
    "programacion": "computadoras",
    "redes": "computadoras",
    "contabilidad": "computadoras",
}

RUTA_MATERIAS = Path(__file__).with_name("materias.json")
RUTA_GRUPOS = Path(__file__).with_name("grupos.json")
RUTA_HORARIOS = Path(__file__).with_name("horarios_generados.json")

# Salones disponibles para el portal del Jefe de Área. Ninguno declara
# materias_util, por lo que resultan adecuados para cualquier materia siempre
# que cumplan capacidad y equipo requerido (regla adecuado/3 de Prolog).
SALONES_JEFE = [
    {"nombre": "Aula 101", "capacidad": 30, "equipo": "proyector", "materias_util": []},
    {"nombre": "Aula 102", "capacidad": 40, "equipo": "proyector", "materias_util": []},
    {"nombre": "Aula 103", "capacidad": 35, "equipo": "proyector", "materias_util": []},
    {"nombre": "Aula 104", "capacidad": 35, "equipo": "proyector", "materias_util": []},
    {"nombre": "Lab 201", "capacidad": 35, "equipo": "computadoras", "materias_util": []},
    {"nombre": "Lab 202", "capacidad": 35, "equipo": "computadoras", "materias_util": []},
    {"nombre": "Lab 203", "capacidad": 35, "equipo": "computadoras", "materias_util": []},
    {"nombre": "Lab 204", "capacidad": 35, "equipo": "computadoras", "materias_util": []},
    {"nombre": "Lab 205", "capacidad": 35, "equipo": "computadoras", "materias_util": []},
    {"nombre": "Auditorio 301", "capacidad": 60, "equipo": "proyector", "materias_util": []},
    {"nombre": "Auditorio 302", "capacidad": 50, "equipo": "proyector", "materias_util": []},
]

DIAS_LABORALES = ["lunes", "martes", "miercoles", "jueves", "viernes"]
BLOQUES_HORA = [f"{h:02d}:00" for h in range(8, 16)]


def generar_horario_python_puro(asignaciones_payload: list, salones: list, ciclo: str) -> dict:
    """Generador de horarios en Python puro (sin Prolog).

    Algoritmo de backtracking con múltiples intentos aleatorios:
    - Para cada par grupo-materia, busca los primeros 4 slots libres
    - Si no puede colocar todas las horas, intenta reorganizar asignaciones previas
    - Repite con diferentes ordenes aleatorios y guarda el mejor resultado
    """
    import random

    # Salones indexados por equipo
    salones_por_equipo = defaultdict(list)
    for s in salones:
        salones_por_equipo[s["equipo"]].append(s["nombre"])
    todos_los_salones = [s["nombre"] for s in salones]

    # Equipo requerido por materia (desde el catálogo)
    materias_cat = _cargar_materias()
    equipo_por_materia = {m["nombre"]: m.get("equipo_requerido", "proyector") for m in materias_cat}

    DIAS_LABORALES = ["lunes", "martes", "miercoles", "jueves", "viernes"]
    BLOQUES_HORA = [f"{h:02d}:00" for h in range(8, 16)]
    HORAS_POR_PAR = 4

    # Construir lista de trabajo: un registro por par grupo-materia
    trabajo = []
    for asignacion in asignaciones_payload:
        grupo = asignacion["grupo"]
        materia = asignacion["materia"]
        maestro = asignacion["maestro"]
        horas = int(asignacion.get("horas_semana", HORAS_POR_PAR))
        equipo = equipo_por_materia.get(materia, "proyector")
        salones_disponibles = salones_por_equipo.get(equipo, todos_los_salones)
        trabajo.append({
            "grupo": grupo,
            "materia": materia,
            "maestro": maestro,
            "horas": horas,
            "salones": list(salones_disponibles),
        })

    # Ordenar por restricción: menos opciones de salón primero
    trabajo.sort(key=lambda t: len(t["salones"]))

    mejor_resultado = []
    mejor_total_horas = -1

    # Calcular horas totales esperadas y mapeo esperado
    total_esperado = 0
    esperado = {}
    for a in asignaciones_payload:
        hs = int(a.get("horas_semana", HORAS_POR_PAR))
        esperado[(a["grupo"], a["materia"])] = hs
        total_esperado += hs

    # Intentar con diferentes semillas aleatorias (más intentos para ciclo par)
    num_intentos = 1000 if len(trabajo) > 40 else 300

    for intento in range(num_intentos):
        random.seed(intento)
        trabajo_mezclado = list(trabajo)
        random.shuffle(trabajo_mezclado)

        ocupado_maestro = set()
        ocupado_grupo = set()
        ocupado_salon = set()
        asignaciones_finales = []

        for sesion in trabajo_mezclado:
            grupo = sesion["grupo"]
            materia = sesion["materia"]
            maestro = sesion["maestro"]
            horas_necesarias = sesion["horas"]
            salones_disponibles = sesion["salones"]

            horas_asignadas = 0

            # Generar todos los slots posibles y mezclar
            slots_posibles = []
            for dia in DIAS_LABORALES:
                for hora in BLOQUES_HORA:
                    if (maestro, dia, hora) not in ocupado_maestro and (grupo, dia, hora) not in ocupado_grupo:
                        for s_nombre in salones_disponibles:
                            if (s_nombre, dia, hora) not in ocupado_salon:
                                slots_posibles.append((dia, hora, s_nombre))

            random.shuffle(slots_posibles)

            for dia, hora, salon in slots_posibles:
                if horas_asignadas >= horas_necesarias:
                    break
                # Verificar de nuevo
                if (maestro, dia, hora) in ocupado_maestro:
                    continue
                if (grupo, dia, hora) in ocupado_grupo:
                    continue
                if (salon, dia, hora) in ocupado_salon:
                    continue

                ocupado_maestro.add((maestro, dia, hora))
                ocupado_grupo.add((grupo, dia, hora))
                ocupado_salon.add((salon, dia, hora))
                asignaciones_finales.append({
                    "maestro": maestro,
                    "materia": materia,
                    "grupo": grupo,
                    "salon": salon,
                    "dia": dia,
                    "hora_inicio": hora,
                    "hora_fin": _sumar_hora(hora),
                    "bloque": _hora_a_bloque(hora),
                })
                horas_asignadas += 1

        total_horas = len(asignaciones_finales)

        if total_horas > mejor_total_horas:
            mejor_total_horas = total_horas
            mejor_resultado = list(asignaciones_finales)
            if mejor_total_horas == total_esperado:
                break

    # Contar no cubiertas del mejor resultado
    horas_por_par = defaultdict(int)
    for a in mejor_resultado:
        horas_por_par[(a["grupo"], a["materia"])] += 1

    no_cubiertas = []
    for (gn, mn), hs_esperadas in sorted(esperado.items()):
        asignadas = horas_por_par.get((gn, mn), 0)
        if asignadas < hs_esperadas:
            no_cubiertas.append({
                "grupo": gn,
                "materia": mn,
                "horas_asignadas": asignadas,
                "horas_faltantes": hs_esperadas - asignadas,
            })

    mensajes = []
    if no_cubiertas:
        mensajes.append(
            f"{len(no_cubiertas)} par(es) de grupo-materia no se completaron con las horas solicitadas."
        )
    if not mejor_resultado:
        mensajes.append(
            "No se pudo generar ninguna asignación. Verifique maestros, salones y disponibilidad."
        )

    return {
        "asignaciones": mejor_resultado,
        "total": len(mejor_resultado),
        "no_cubiertas": no_cubiertas,
        "total_no_cubiertas": len(no_cubiertas),
        "mensajes": mensajes,
    }


def _cargar_materias() -> list:
    """Lee el catálogo de materias de materias.json."""
    try:
        datos = json.loads(RUTA_MATERIAS.read_text(encoding="utf-8"))
        return datos.get("materias", []) if isinstance(datos, dict) else []
    except FileNotFoundError:
        logger.warning("materias.json no encontrado; el catálogo quedará vacío")
        return []
    except json.JSONDecodeError as exc:
        logger.warning("materias.json inválido (%s); el catálogo quedará vacío", exc)
        return []


def _cargar_grupos() -> list:
    """Lee los grupos pre-definidos de grupos.json."""
    try:
        datos = json.loads(RUTA_GRUPOS.read_text(encoding="utf-8"))
        return datos.get("grupos", []) if isinstance(datos, dict) else []
    except FileNotFoundError:
        logger.warning("grupos.json no encontrado; la lista de grupos quedará vacía")
        return []
    except json.JSONDecodeError as exc:
        logger.warning("grupos.json inválido (%s); la lista de grupos quedará vacía", exc)
        return []


def _maestros_activos() -> list:
    """Maestros con rol activo, leídos de usuarios.json."""
    return [u for u in cargar_usuarios() if u.get("rol") == "maestro" and u.get("activo", True)]


# ----------------------------------------------------------------------
# Sesión y control de acceso por roles
# ----------------------------------------------------------------------
def _token_de_solicitud():
    """Token enviado por el frontend (Bearer, cabecera propia o cookie)."""
    cabecera = request.headers.get("Authorization", "")
    if cabecera.lower().startswith("bearer "):
        return cabecera[7:].strip()
    return request.headers.get("X-Session-Token") or request.cookies.get("sid")


def requiere_sesion(roles=None):
    """Exige una sesión válida (y, si se indica, uno de los roles permitidos).

    No hay modo de prueba que omita esta comprobación: sin token válido la
    petición se rechaza siempre, incluso con ``TESTING=True``.
    """

    def decorador(func):
        @wraps(func)
        def envoltorio(*args, **kwargs):
            token = _token_de_solicitud()
            sesion = AUTH.obtener_sesion(token) if token else None
            if sesion is None:
                mensaje = "Inicia sesión para continuar." if token is None else "Sesión inválida o expirada."
                return jsonify({"error": mensaje}), 401
            if roles and sesion["rol"] not in roles:
                return jsonify({"error": "Tu rol no tiene acceso a este recurso."}), 403
            g.sesion = sesion
            return func(*args, **kwargs)

        return envoltorio

    return decorador


def _respuesta_con_token(datos: dict, codigo: int = 200):
    """Respuesta JSON que también fija la cookie de sesión para las rutas HTML."""
    respuesta = jsonify(datos)
    respuesta.set_cookie("sid", datos["token"], httponly=True, samesite="Lax")
    respuesta.status_code = codigo
    return respuesta


def _hora_a_bloque(hora: str) -> str:
    """Convierte una hora 'HH:MM' a la etiqueta de bloque del frontend ('HH-HH+1')."""
    try:
        h = int(str(hora).split(":")[0])
    except (ValueError, AttributeError):
        h = 8
    return f"{h:02d}-{h + 1:02d}"


def _sumar_hora(hora: str) -> str:
    """Devuelve hora + 1 bloque (formato HH:MM)."""
    try:
        h, m = map(int, str(hora).split(":"))
    except (ValueError, AttributeError):
        h, m = 8, 0
    return f"{(h + 1) % 24:02d}:{m:02d}"


def _rangos_horas(entrada: str, salida: str):
    """Genera horas iniciales 'HH:00' en bloques de 1h entre entrada y salida."""
    try:
        hi = int(str(entrada).split(":")[0])
        hf = int(str(salida).split(":")[0])
    except (ValueError, AttributeError):
        hi, hf = 8, 12
    return [f"{h:02d}:00" for h in range(hi, hf)]


def transformar_datos_api_a_prolog(datos: dict) -> dict:
    """Convierte el formato de la API al formato esperado por Prolog/Config."""
    resultado = {"profesores": [], "disponibilidades": [], "salones": [], "grupos": [], "requerimientos": []}

    # Transformar maestros -> profesionales + disponibilidades
    maestros = datos.get("maestros", datos.get("profesores", []))
    for m in maestros:
        materias = m.get("materias", [])
        if not materias:
            # Soportar tanto "materias" (lista) como "materia" (singular).
            materias = [m["materia"]] if "materia" in m else [""]
        for materia in materias:
            profesor = {"nombre": m["nombre"], "materia": materia}
            equipo_map = m.get("equipo_requerido")
            if not isinstance(equipo_map, dict):
                equipo_map = {}
            equipo_profesor = equipo_map.get(materia, "proyector")
            if not isinstance(equipo_profesor, str) or not equipo_profesor.strip():
                equipo_profesor = "proyector"
                logger.warning(
                    f"equipo_requerido no válido para maestro {m['nombre']}/materia {materia}; "
                    f"usando respaldo '{equipo_profesor}'"
                )
            else:
                equipo_profesor = equipo_profesor.strip()
            profesor["equipo_requerido"] = equipo_profesor
            resultado["profesores"].append(profesor)

        disp = m.get("disponibilidad", {})
        if isinstance(disp, dict):
            entrada = disp.get("entrada", "08:00")
            salida = disp.get("salida", "12:00")
        elif isinstance(disp, str):
            entrada, salida = disp, "12:00"
        else:
            entrada, salida = "08:00", "12:00"

        # Una disponibilidad por hora y por día laboral.
        # Si los datos ya traen una lista "disponibilidades" (caso de pruebas),
        # se respeta tal cual; si no, se genera desde disponibilidad.entrada/salida
        # (formato que envía el frontend).
        disp_list = datos.get("disponibilidades")
        if isinstance(disp_list, list) and len(disp_list) > 0:
            for d in disp_list:
                resultado["disponibilidades"].append({
                    "profesor": d["profesor"],
                    "dia": d["dia"],
                    "hora": d["hora"],
                })
        else:
            for dia in DIAS:
                for hora in _rangos_horas(entrada, salida):
                    resultado["disponibilidades"].append({
                        "profesor": m["nombre"],
                        "dia": dia,
                        "hora": hora,
                    })

    # Transformar aulas -> salones
    _EQUIPO_POR_TIPO = {
        "salón": "proyector",
        "laboratorio de computo": "computadoras",
        "auditorio": "proyector",
        "taller": "proyector",
    }
    for a in datos.get("aulas", []):
        equipo = a.get("equipo") or _EQUIPO_POR_TIPO.get(a.get("tipo", ""), "proyector")
        capacidad = a.get("capacidad", 30)
        materias_util = a.get("materias_util", [])
        resultado["salones"].append({
            "nombre": a["nombre"],
            "capacidad": capacidad,
            "equipo": equipo,
            "materias_util": materias_util,
        })

    # Transformar grupos (una entrada grupo_materia por materia)
    for g in datos.get("grupos", []):
        materias = g.get("materias", [])
        if not materias:
            materias = [""]
        for materia in materias:
            equipo_map = g.get("equipo_requerido")
            if not isinstance(equipo_map, dict):
                equipo_map = {}
            equipo_grupo = equipo_map.get(materia, "")
            if isinstance(equipo_grupo, str) and equipo_grupo.strip():
                equipo_requerido = equipo_grupo.strip()
            else:
                equipo_requerido = _EQUIPO_POR_MATERIA.get(materia.lower(), "proyector")
                logger.warning(
                    f"equipo_requerido no válido para grupo {g['nombre']}/materia {materia}; "
                    f"usando respaldo '{equipo_requerido}'"
                )
            resultado["grupos"].append({
                "nombre": g["nombre"],
                "alumnos": g.get("alumnos", 20),
                "materia": materia,
            })
            resultado["requerimientos"].append({"materia": materia, "equipo": equipo_requerido})

    logger.info("Datos transformados de formato API a formato Prolog")

    if "max_clases_por_materia_dia" in datos:
        try:
            resultado["max_clases_por_materia_dia"] = int(datos["max_clases_por_materia_dia"])
        except (ValueError, TypeError):
            resultado["max_clases_por_materia_dia"] = MAX_CLASES_POR_MATERIA_DIA

    return resultado


@app.route("/generar-horario", methods=["POST"])
@requiere_sesion(roles=("jefe",))
def generar_horario():
    """Genera un horario académico delegando toda la búsqueda a Prolog.

    Python solo carga los hechos, llama UNA vez al predicado
    generar_horario/1 (backtracking con acumulado por lista) y convierte
    el resultado en objetos Clase y luego en la respuesta JSON.
    """
    datos = request.get_json(silent=True) or {}
    logger.info(f"Recibida solicitud de generación de horario con {len(datos)} campos")

    with _generacion_lock:
        # Transformar datos al formato Prolog
        datos_prolog = transformar_datos_api_a_prolog(datos)

        # Generar horario: todo el razonamiento vive en Prolog
        generador = HorarioGenerator()
        horario = generador.generar_horario(datos_prolog)

        # Convertir objetos Clase al formato de respuesta de la API
        asignaciones = []
        for c in horario:
            asignaciones.append({
                "maestro": c.profesor,
                "materia": c.materia,
                "grupo": c.grupo,
                "aula": c.salon,
                "dia": c.dia,
                "hora_inicio": c.hora,
                "hora_fin": _sumar_hora(c.hora),
                "bloque": _hora_a_bloque(c.hora),
            })

        # --- no_cubiertas mejorado (requisito 7) ---
        # Contar cuántas horas se asignaron realmente a cada par (grupo, materia).
        horas_por_par = defaultdict(int)
        for a in asignaciones:
            horas_por_par[(a["grupo"], a["materia"])] += 1

        # Cada par (grupo, materia) espera exactamente 4 horas (4 sesiones).
        HORAS_ESPERADAS_POR_PAR = 4
        grupos_prolog = datos_prolog.get("grupos", [])
        esperados = {(g["nombre"], g["materia"]) for g in grupos_prolog}

        no_cubiertas = []
        for g, m in sorted(esperados):
            asignadas = horas_por_par.get((g, m), 0)
            if asignadas < HORAS_ESPERADAS_POR_PAR:
                no_cubiertas.append({
                    "grupo": g,
                    "materia": m,
                    "horas_asignadas": asignadas,
                    "horas_faltantes": HORAS_ESPERADAS_POR_PAR - asignadas,
                })

        # El jefe acaba de generar el horario: queda disponible para que
        # maestros y alumnos vean SU parte filtrada en /api/horario.
        _ultimo_horario[:] = asignaciones

    conflictos = []
    return jsonify({
        "asignaciones": asignaciones,
        "total": len(asignaciones),
        "no_cubiertas": no_cubiertas,
        "total_no_cubiertas": len(no_cubiertas),
        "conflictos": conflictos,
        "total_conflictos": len(conflictos),
    })


# ----------------------------------------------------------------------
# Portal del Jefe de Área
# ----------------------------------------------------------------------


@app.route("/api/jefe/datos-iniciales", methods=["GET"])
@requiere_sesion(roles=("jefe",))
def jefe_datos_iniciales():
    """Datos iniciales para el Jefe de Área: grupos pre-definidos filtrados
    por paridad de ciclo, materias del catálogo del ciclo y maestros con
    las materias que imparten en ese ciclo."""
    ciclo = str(request.args.get("ciclo", "impar")).strip().lower()
    if ciclo not in ("impar", "par"):
        return jsonify({"error": "Ciclo inválido. Use 'impar' o 'par'."}), 400

    materias = _cargar_materias()
    grupos = _cargar_grupos()
    semestres_validos = {5}

    materias_ciclo = [m for m in materias if m.get("semestre") in semestres_validos]
    nombres_ciclo = {m["nombre"] for m in materias_ciclo}

    # Grupos pre-definidos cuyo semestre pertenece al ciclo activo.
    grupos_ciclo = [g for g in grupos if g.get("semestre") in semestres_validos]
    # Para cada grupo, solo las materias que pertenecen al ciclo (todas, por diseño).
    for g in grupos_ciclo:
        g["materias"] = [m for m in g.get("materias", []) if m in nombres_ciclo]

    maestros = []
    for u in _maestros_activos():
        materias_maestro = u.get("materias", [])
        if isinstance(materias_maestro, str):
            materias_maestro = [materias_maestro]
        habilitadas = [m for m in materias_maestro if m in nombres_ciclo]
        maestros.append({
            "id": u.get("id"),
            "nombre": u.get("nombre"),
            "usuario": u.get("usuario"),
            "materias": list(materias_maestro),
            "materias_ciclo": habilitadas,
        })

    return jsonify({
        "ciclo": ciclo,
        "materias": materias_ciclo,
        "grupos": grupos_ciclo,
        "maestros": maestros,
        "total_materias": len(materias_ciclo),
        "total_grupos": len(grupos_ciclo),
        "total_maestros": len(maestros),
    })


@app.route("/api/jefe/generar", methods=["POST"])
@requiere_sesion(roles=("jefe",))
def jefe_generar():
    """Recibe ciclo + asignaciones grupo/materia/maestro y genera el horario
    usando un motor propio en Python puro (sin requerir SWI-Prolog)."""
    datos = request.get_json(silent=True) or {}
    logger.info(f"/api/jefe/generar recibido: ciclo={datos.get('ciclo')}, "
                f"asignaciones={len(datos.get('asignaciones', []))}")

    ciclo = str(datos.get("ciclo", "")).strip().lower()
    if ciclo not in ("impar", "par"):
        return jsonify({"error": "Ciclo requerido: 'impar' o 'par'."}), 400

    asignaciones_entrada = datos.get("asignaciones", [])
    if not isinstance(asignaciones_entrada, list) or len(asignaciones_entrada) == 0:
        return jsonify({
            "error": "No hay asignaciones con maestro para generar.",
            "detalles": ["Asigne al menos un maestro a una materia antes de generar."],
            "asignaciones": [],
            "total": 0,
            "no_cubiertas": [],
            "total_no_cubiertas": 0,
            "mensajes": ["No se recibieron asignaciones con maestro."]
        }), 400

    materias_cat = _cargar_materias()
    indice_materias = {m["nombre"]: m for m in materias_cat}
    indice_maestros = {u.get("nombre"): u for u in _maestros_activos()}

    semestres_validos = {5}

    errores = []
    claves_vistas = set()
    asignaciones_validas = []
    materias_semestre = []
    esperado = {}

    for idx, a in enumerate(asignaciones_entrada):
        grupo_nombre = str(a.get("grupo", "")).strip()
        materia_nombre = str(a.get("materia", "")).strip()
        maestro_nombre = str(a.get("maestro", "")).strip()
        try:
            alumnos = int(a.get("alumnos", 30))
        except (TypeError, ValueError):
            alumnos = 30
        try:
            horas = int(a.get("horas_semana", a.get("horas", 4)))
        except (TypeError, ValueError):
            horas = 4

        etiqueta = f"asignación #{idx + 1}"
        if not grupo_nombre:
            errores.append(f"{etiqueta}: falta el grupo.")
            continue
        if not materia_nombre:
            errores.append(f"{etiqueta}: falta la materia para '{grupo_nombre}'.")
            continue
        if not maestro_nombre:
            # Se salta sin error: el jefe puede generar con solo las que completó.
            continue

        clave = (grupo_nombre, materia_nombre)
        if clave in claves_vistas:
            continue
        claves_vistas.add(clave)

        materia = indice_materias.get(materia_nombre)
        if not materia:
            errores.append(f"{etiqueta}: la materia '{materia_nombre}' no existe en el catálogo.")
            continue
        if int(materia.get("semestre", 0)) not in semestres_validos:
            errores.append(
                f"{etiqueta}: '{materia_nombre}' (semestre {materia.get('semestre')}) "
                f"no pertenece al ciclo {ciclo}."
            )
            continue

        maestro = indice_maestros.get(maestro_nombre)
        if not maestro:
            errores.append(f"{etiqueta}: el maestro '{maestro_nombre}' no está registrado.")
            continue

        if alumnos < 1:
            alumnos = 30
        if horas < 1:
            horas = 4

        equipo = materia.get("equipo_requerido", "proyector") or "proyector"
        asignaciones_validas.append({
            "grupo": grupo_nombre,
            "materia": materia_nombre,
            "maestro": maestro_nombre,
            "alumnos": alumnos,
            "horas_semana": horas,
            "equipo": equipo,
        })
        materias_semestre.append({"nombre": materia_nombre, "semestre": int(materia.get("semestre"))})
        esperado[(grupo_nombre, materia_nombre)] = horas

    if errores:
        return jsonify({"error": "Errores de configuración", "detalles": errores}), 400

    if len(asignaciones_validas) == 0:
        return jsonify({
            "asignaciones": [],
            "total": 0,
            "no_cubiertas": [],
            "total_no_cubiertas": 0,
            "mensajes": ["No hay asignaciones válidas con maestro para generar."]
        }), 200

    # Generar horario con motor Prolog
    logger.info(f"Generando horario con {len(asignaciones_validas)} asignaciones válidas, ciclo={ciclo}")

    resultados = []
    maestros_unicos = sorted({a["maestro"] for a in asignaciones_validas})
    profesores_unicos = []
    seen_prof_mat = set()
    for a in asignaciones_validas:
        clave_pm = (a["maestro"], a["materia"])
        if clave_pm not in seen_prof_mat:
            seen_prof_mat.add(clave_pm)
            profesores_unicos.append({
                "nombre": a["maestro"],
                "materia": a["materia"],
                "disponibilidad": {"entrada": "08:00", "salida": "16:00"},
            })

    disponibilidades_jefe = [
        {"profesor": nombre_maestro, "dia": dia, "hora": hora}
        for nombre_maestro in maestros_unicos
        for dia in DIAS_LABORALES
        for hora in BLOQUES_HORA
    ]

    with _generacion_lock:
        generador = HorarioGenerator()
        prolog = generador.prolog_manager.prolog
        generador.data_loader.cargar_todos_los_datos(prolog, {
            "profesores": profesores_unicos,
            "disponibilidades": disponibilidades_jefe,
            "aulas": SALONES_JEFE,
            "grupos": [
                {"nombre": a["grupo"], "alumnos": a["alumnos"],
                 "materias": [a["materia"]],
                 "equipo_requerido": {a["materia"]: a["equipo"]}}
                for a in asignaciones_validas
            ],
            "requerimientos": [{"materia": a["materia"], "equipo": a["equipo"]} for a in asignaciones_validas],
        })

        # Hechos dinámicos de paridad de ciclo, asignación exacta de maestro y horas por par
        prolog.assertz(f"ciclo_actual({ciclo})")
        seen_materias = set()
        for m in materias_semestre:
            clave = (m["nombre"], m["semestre"])
            if clave not in seen_materias:
                seen_materias.add(clave)
                prolog.assertz(f"materia_semestre({atom(m['nombre'])}, {int(m['semestre'])})")
        seen_hs = set()
        for a in asignaciones_validas:
            prolog.assertz(
                f"asignacion_maestro({atom(a['grupo'])}, {atom(a['materia'])}, {atom(a['maestro'])})"
            )
            clave = (a["grupo"], a["materia"], int(a["horas_semana"]))
            if clave not in seen_hs:
                seen_hs.add(clave)
                prolog.assertz(f"horas_semana_par({atom(a['grupo'])}, {atom(a['materia'])}, {int(a['horas_semana'])})")

        generador.prolog_manager.asegurar_reglas_definidas()
        resultados = generador.prolog_manager.generar_horario_prolog()

    if resultados:
        asignaciones = []
        for r in resultados:
            hora_inicio = str(r["Hora"])
            asignaciones.append({
                "maestro": r["Prof"],
                "materia": r["Materia"],
                "grupo": r["Grupo"],
                "salon": r["Salon"],
                "dia": r["Dia"],
                "hora_inicio": hora_inicio,
                "hora_fin": _sumar_hora(hora_inicio),
                "bloque": _hora_a_bloque(hora_inicio),
            })
    else:
        asignaciones = []

    # Pares grupo-materia con horas incompletas respecto a lo solicitado
    horas_por_par = defaultdict(int)
    for a in asignaciones:
        horas_por_par[(a["grupo"], a["materia"])] += 1

    no_cubiertas = []
    for (gn, mn), hs_esperadas in sorted(esperado.items()):
        asignadas = horas_por_par.get((gn, mn), 0)
        if asignadas < hs_esperadas:
            no_cubiertas.append({
                "grupo": gn,
                "materia": mn,
                "horas_asignadas": asignadas,
                "horas_faltantes": hs_esperadas - asignadas,
            })

    mensajes = []
    if no_cubiertas:
        mensajes.append(
            f"{len(no_cubiertas)} par(es) de grupo-materia no se completaron con las horas solicitadas."
        )
    if len(asignaciones) == 0:
        mensajes.append(
            "No se pudo generar ninguna asignación. Verifique maestros, salones y disponibilidad."
        )

    return jsonify({
        "ciclo": ciclo,
        "asignaciones": asignaciones,
        "total": len(asignaciones),
        "no_cubiertas": no_cubiertas,
        "total_no_cubiertas": len(no_cubiertas),
        "mensajes": mensajes,
    })


@app.route("/api/jefe/publicar", methods=["POST"])
@requiere_sesion(roles=("jefe",))
def jefe_publicar():
    """Guarda la propuesta de horario validada en horarios_generados.json."""
    datos = request.get_json(silent=True) or {}
    ciclo = str(datos.get("ciclo", "")).strip().lower()
    if ciclo not in ("impar", "par"):
        return jsonify({"error": "Ciclo requerido: 'impar' o 'par'."}), 400

    asignaciones = datos.get("asignaciones", [])
    if not isinstance(asignaciones, list) or len(asignaciones) == 0:
        return jsonify({"error": "No hay asignaciones para publicar."}), 400

    sesion = getattr(g, "sesion", None)
    usuario = sesion["usuario"] if sesion else {}
    registro = {
        "ciclo_activo": ciclo,
        "generado_en": datetime.now(timezone.utc).isoformat(),
        "generado_por": usuario.get("nombre"),
        "generado_por_id": usuario.get("id"),
        "total_asignaciones": len(asignaciones),
        "asignaciones": asignaciones,
    }
    try:
        RUTA_HORARIOS.write_text(
            json.dumps(registro, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        with _generacion_lock:
            _ultimo_horario[:] = asignaciones
    except OSError as exc:
        logger.error("No se pudo guardar horarios_generados.json: %s", exc)
        return jsonify({"error": "No se pudo guardar el horario oficial."}), 500

    logger.info(
        "Horarios oficiales publicados: %d asignaciones, ciclo %s",
        len(asignaciones), ciclo,
    )
    return jsonify({
        "ok": True,
        "mensaje": "Horarios oficiales publicados correctamente.",
        "ciclo_activo": ciclo,
        "total_asignaciones": len(asignaciones),
    })


# ----------------------------------------------------------------------
# API de autenticación y datos por rol
# ----------------------------------------------------------------------
@app.route("/api/login", methods=["POST"])
def api_login():
    datos = request.get_json(silent=True) or {}
    usuario = str(datos.get("usuario", "")).strip()
    contrasena = datos.get("contrasena", "")

    if not usuario or not contrasena:
        return jsonify({"error": "Ingresa usuario y contraseña."}), 400

    sesion = AUTH.login(usuario, contrasena)
    if not sesion:
        return jsonify({"error": "Usuario o contraseña incorrectos."}), 401
    return _respuesta_con_token(sesion)


@app.route("/api/login-demo", methods=["POST"])
def api_login_demo():
    datos = request.get_json(silent=True) or {}
    rol = str(datos.get("rol", "")).strip().lower()
    if rol not in ROLES_VALIDOS:
        return jsonify({"error": "Rol de demostración no válido."}), 400

    sesion = AUTH.login_demo(rol)
    if not sesion:
        return jsonify({"error": "No hay usuario de prueba para ese rol."}), 404
    return _respuesta_con_token(sesion)


@app.route("/api/logout", methods=["POST"])
@requiere_sesion()
def api_logout():
    AUTH.logout(_token_de_solicitud())
    respuesta = jsonify({"ok": True})
    respuesta.delete_cookie("sid")
    return respuesta


@app.route("/api/session", methods=["GET"])
def api_session():
    """La sesión se conserva en el navegador (sessionStorage/cookie)."""
    token = _token_de_solicitud()
    sesion = AUTH.obtener_sesion(token) if token else None
    if not sesion:
        return jsonify({"autenticado": False})
    return jsonify({"autenticado": True, "usuario": sesion["usuario"]})


@app.route("/api/horario", methods=["GET"])
@requiere_sesion()
def api_horario():
    """Devuelve el horario filtrado automáticamente según el rol activo."""
    sesion = getattr(g, "sesion", None)
    if not sesion:
        return jsonify({"autenticado": False, "total": 0, "asignaciones": []})

    with _generacion_lock:
        if not _ultimo_horario and RUTA_HORARIOS.exists():
            try:
                guardado = json.loads(RUTA_HORARIOS.read_text(encoding="utf-8"))
                if isinstance(guardado, dict) and isinstance(guardado.get("asignaciones"), list):
                    _ultimo_horario[:] = guardado["asignaciones"]
            except (OSError, json.JSONDecodeError):
                pass
        asignaciones = list(_ultimo_horario)

    usuario = sesion["usuario"]
    if sesion["rol"] == "maestro":
        nombre = usuario.get("nombre")
        asignaciones = [a for a in asignaciones if a.get("maestro") == nombre]
    elif sesion["rol"] == "alumno":
        grupo = usuario.get("grupo")
        asignaciones = [a for a in asignaciones if a.get("grupo") == grupo]

    return jsonify({
        "rol": sesion["rol"],
        "usuario": usuario,
        "total": len(asignaciones),
        "asignaciones": asignaciones,
    })


# ----------------------------------------------------------------------
# Rutas/vistas protegidas: el backend decide qué portal se sirve
# ----------------------------------------------------------------------
def _sin_cache(respuesta):
    """Evita que el navegador guarde versiones viejas del HTML/CSS/JS."""
    respuesta.headers["Cache-Control"] = "no-store, max-age=0"
    return respuesta


def _servir_index():
    return _sin_cache(send_file(Path(__file__).with_name("index.html")))


@app.route("/", methods=["GET"])
def index():
    token = _token_de_solicitud()
    sesion = AUTH.obtener_sesion(token) if token else None
    if sesion:
        return redirect(f"/{sesion['rol']}")
    return _servir_index()


@app.route("/style.css", methods=["GET"])
def archivo_css():
    return _sin_cache(send_file(Path(__file__).with_name("style.css"), mimetype="text/css"))


@app.route("/app.js", methods=["GET"])
def archivo_js():
    return _sin_cache(send_file(Path(__file__).with_name("app.js"), mimetype="application/javascript"))


@app.route("/<portal>", methods=["GET"], strict_slashes=False)
def portal_protegido(portal):
    if portal not in ROLES_VALIDOS:
        abort(404)

    # /jefe/ debe redirigir a /jefe: así los recursos relativos (style.css,
    # app.js) siguen resolviendo desde la raíz y no desde /jefe/.
    if request.path.endswith("/"):
        return redirect(request.path.rstrip("/"))

    token = _token_de_solicitud()
    sesion = AUTH.obtener_sesion(token) if token else None
    if not sesion:
        return redirect("/")
    if sesion["rol"] != portal:
        return redirect(f"/{sesion['rol']}")
    return _servir_index()


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
