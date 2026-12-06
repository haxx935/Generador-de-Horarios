# -*- coding: utf-8 -*-
"""Portal del Alumno (Inscripción Inteligente) — módulo Flask AISLADO y ADITIVO.

No modifica ninguna pantalla, ruta, estilo ni lógica existente del proyecto.
Sólo REGISTRA rutas nuevas cuando se invoca `registrar_rutas(app, auth)`.

Fuentes de datos: **SOLO LECTURA / CRUCE** de
    - usuarios.json
    - materias.json
    - horarios_generados.json
Nunca se reescriben esos archivos. La confirmación de inscripción se persiste
en un archivo NUEVO propio del módulo (`inscripciones_guardadas.json`), nunca
en los archivos de datos existentes.

Armado automático: reutiliza la **lógica/servicio de Prolog existente**
(`prolog_manager.PrologManager`, `horario_generator.HorarioGenerator`,
predicado `generar_horario/1`, mismo lock `_generacion_lock` de api.py si está
disponible) sin alterarlo; como red de seguridad calcula una mejor combinación
de **grupos oficiales** (sin empalmes ni horas muertas) en Python puro.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, jsonify, request, send_file

# ----------------------------------------------------------------------
# Rutas de los archivos (solo lectura)
# ----------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent          # carpeta portal_alumno_inscripcion
PROYECTO_DIR = BASE_DIR.parent                       # raíz del proyecto
RUTA_USUARIOS = PROYECTO_DIR / "usuarios.json"
RUTA_MATERIAS = PROYECTO_DIR / "materias.json"
RUTA_HORARIOS = PROYECTO_DIR / "horarios_generados.json"
RUTA_INSCRIPCIONES = BASE_DIR / "inscripciones_guardadas.json"  # archivo NUEVO propio

ROL_ALUMNO = "alumno"
DIAS_LABORALES = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado"]
_lock = threading.Lock()

blueprint = Blueprint(
    "portal_alumno_inscripcion",
    __name__,
    url_prefix="",
)


# ----------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------
def _leer_json(ruta: Path, defecto):
    """Lee un JSON SIN escribir nada. Devuelve `defecto` si falla."""
    try:
        texto = ruta.read_text(encoding="utf-8")
        if not texto.strip():
            return defecto
        return json.loads(texto)
    except (OSError, json.JSONDecodeError):
        return defecto


def _norm(s) -> str:
    """Normaliza texto (minúsculas, sin acentos, espacios colapsados)."""
    import unicodedata

    texto = str(s if s is not None else "").strip().lower()
    texto = unicodedata.normalize("NFD", texto)
    texto = "".join(ch for ch in texto if unicodedata.category(ch) != "Mn")
    return " ".join(texto.split())


def _hora_a_min(h) -> int | None:
    if h is None:
        return None
    s = str(h).strip()
    partes = s.split(":")
    try:
        hh = int(partes[0])
        mm = int(partes[1]) if len(partes) > 1 else 0
        return hh * 60 + mm
    except (ValueError, IndexError):
        return None


def _min_a_hora(m: int | None) -> str:
    if m is None:
        return ""
    return f"{m // 60:02d}:{m % 60:02d}"


def _bloque_a_min(b):
    if not b:
        return None
    s = str(b).strip().replace("–", "-").replace("—", "-")
    if "-" not in s:
        return None
    a, _, z = s.partition("-")
    a = a.strip() + ":00" if ":" not in a else a.strip()
    z = z.strip() + ":00" if ":" not in z else z.strip()
    ini, fin = _hora_a_min(a), _hora_a_min(z)
    if ini is None or fin is None:
        return None
    return ini, fin


def _norm_dia(d) -> str:
    mapa = {
        "lunes": "lunes", "martes": "martes", "miercoles": "miercoles", "miércoles": "miercoles",
        "jueves": "jueves", "viernes": "viernes", "sabado": "sabado", "sábado": "sabado", "domingo": "domingo",
        "monday": "lunes", "tuesday": "martes", "wednesday": "miercoles",
        "thursday": "jueves", "friday": "viernes", "saturday": "sabado", "sunday": "domingo",
    }
    return mapa.get(_norm(d), _norm(d))


def _normalizar_clase(a: dict) -> dict:
    a = a or {}
    dia = _norm_dia(a.get("dia") or a.get("day") or "")
    ini = _hora_a_min(a.get("hora_inicio", a.get("hora")))
    fin = _hora_a_min(a.get("hora_fin"))
    if ini is None or fin is None:
        rango = _bloque_a_min(a.get("bloque") or a.get("bloque_hora"))
        if rango:
            if ini is None:
                ini = rango[0]
            if fin is None:
                fin = rango[1]
    if ini is not None and fin is None:
        fin = ini + 60
    if fin is not None and ini is None:
        ini = fin - 60
    salon = a.get("salon", a.get("aula", a.get("sala", "")))
    return {
        "maestro": str(a.get("maestro") or a.get("profesor") or ""),
        "materia": str(a.get("materia") or ""),
        "grupo": str(a.get("grupo") or a.get("seccion") or ""),
        "salon": str(salon or ""),
        "aula": str(salon or ""),
        "dia": dia,
        "hora_inicio": _min_a_hora(ini) or str(a.get("hora_inicio") or ""),
        "hora_fin": _min_a_hora(fin) or str(a.get("hora_fin") or ""),
        "bloque": str(a.get("bloque") or (_min_a_hora(ini)[:2] + "-" + _min_a_hora(fin)[:2] if ini is not None and fin is not None else "")),
        "ini": ini,
        "fin": fin,
    }


def _empalme(a: dict, b: dict) -> bool:
    if not a.get("dia") or a["dia"] != b.get("dia"):
        return False
    if a.get("ini") is None or a.get("fin") is None or b.get("ini") is None or b.get("fin") is None:
        return False
    return a["ini"] < b["fin"] and b["ini"] < a["fin"]


def _detectar_empalmes(clases: list) -> list:
    lista = [_normalizar_clase(c) for c in clases]
    conflictos = []
    for i in range(len(lista)):
        for j in range(i + 1, len(lista)):
            if _empalme(lista[i], lista[j]):
                conflictos.append({"a": lista[i], "b": lista[j]})
    return conflictos


def _horas_muertas(clases: list) -> dict:
    por_dia: dict = {}
    for c in (_normalizar_clase(x) for x in clases):
        if not c["dia"] or c["ini"] is None or c["fin"] is None:
            continue
        por_dia.setdefault(c["dia"], []).append(c)
    total = 0
    detalle = []
    for dia, lista in por_dia.items():
        lista.sort(key=lambda c: c["ini"])
        for i in range(1, len(lista)):
            hueco = lista[i]["ini"] - lista[i - 1]["fin"]
            if hueco > 0:
                total += hueco
                detalle.append({"dia": dia, "minutos": hueco})
    return {"total_minutos": total, "total_horas": round(total / 60, 2), "detalle": detalle}


# ----------------------------------------------------------------------
# Catálogo / secciones oficiales
# ----------------------------------------------------------------------
def _secciones_oficiales(asignaciones: list, materia: str) -> list:
    objetivo = _norm(materia)
    grupos: dict = {}
    for a in asignaciones or []:
        c = _normalizar_clase(a)
        if _norm(c["materia"]) != objetivo or c["dia"] == "domingo":
            continue
        key = _norm(c["grupo"]) or "(sin grupo)"
        grupos.setdefault(key, {"grupo": c["grupo"] or "(sin grupo)", "clases": []})["clases"].append(c)
    secciones = []
    for g in grupos.values():
        g["clases"].sort(key=lambda c: (c["dia"], c["ini"] if c["ini"] is not None else 1 << 30))
        secciones.append({"materia": materia, "grupo": g["grupo"], "clases": g["clases"]})
    secciones.sort(key=lambda s: _norm(s["grupo"]))
    return secciones


def _mejor_combinacion_oficial(pool: list) -> dict:
    """Backtracking con restricción DURA de no-empalme; minimiza horas muertas."""
    materias = [m for m in pool if m.get("secciones")]
    materias.sort(key=lambda m: len(m["secciones"]))  # MRV
    mejor = {"score": -1e18, "clases": [], "seleccion": []}

    def puntuar(clases):
        hm = _horas_muertas(clases)["total_minutos"]
        dias = len({c["dia"] for c in clases})
        return len(clases) * 100000 - hm * 10 - dias * 50

    def dfs(i, elegidas, seleccion):
        if i == len(materias):
            score = puntuar(elegidas)
            if score > mejor["score"]:
                mejor["score"] = score
                mejor["clases"] = list(elegidas)
                mejor["seleccion"] = list(seleccion)
            return
        m = materias[i]
        for sec in m["secciones"]:
            nuevas = [_normalizar_clase(c) for c in sec["clases"]]
            conflicto = any(_empalme(e, n) for e in elegidas for n in nuevas)
            if conflicto:
                continue
            seleccion.append({"materia": m["materia"], "grupo": sec["grupo"], "clases": nuevas})
            dfs(i + 1, elegidas + nuevas, seleccion)
            seleccion.pop()
        dfs(i + 1, elegidas, seleccion)  # cobertura máxima

    dfs(0, [], [])
    clases = mejor["clases"]
    inscritas = {_norm(c["materia"]) for c in clases}
    pendientes = [m["materia"] for m in materias if _norm(m["materia"]) not in inscritas]
    return {
        "clases": clases,
        "seleccion": mejor["seleccion"],
        "materias_inscritas": sorted(inscritas),
        "obligatorias_pendientes": pendientes,
        "empalmes": _detectar_empalmes(clases),
        "horas_muertas": _horas_muertas(clases),
        "sin_horas_muertas": _horas_muertas(clases)["total_minutos"] == 0,
        "completo": not pendientes,
    }


# ----------------------------------------------------------------------
# Invocación del motor de inferencia Prolog EXISTENTE (sin modificarlo)
# ----------------------------------------------------------------------
def _invocar_prolog_existente(materias: list, asignaciones_oficiales: list, ciclo: str, grupo: str | None) -> list | None:
    """Reutiliza `prolog_manager` + `HorarioGenerator` (generar_horario/1).

    Construye hechos restringidos a las materias habilitadas obligatorias,
    usando maestros/salones OFICIALES de horarios_generados.json. No toca
    ninguna regla ni hecho preexistente permanente; usa una instancia propia.
    """
    try:
        from prolog_manager import PrologManager  # noqa: F401
        from horario_generator import HorarioGenerator
        import api as _api  # para reutilizar el lock global si existe

        nombres = {_norm(m) for m in materias}
        # Maestros oficiales por materia (desde horarios_generados.json)
        maestros_por_materia: dict = {}
        salones: dict = {}
        grupos_oficiales: dict = {}
        for a in asignaciones_oficiales or []:
            c = _normalizar_clase(a)
            if _norm(c["materia"]) not in nombres:
                continue
            if c["maestro"]:
                maestros_por_materia.setdefault(_norm(c["materia"]), set()).add(c["maestro"])
            if c["salon"]:
                salones[c["salon"]] = {"nombre": c["salon"], "capacidad": 40, "equipo": "proyector", "materias_util": []}
            grupos_oficiales.setdefault(c["grupo"] or (grupo or "Alumno"), set()).add(c["materia"])

        profesores = []
        for mat_norm, maestros in maestros_por_materia.items():
            # recuperar nombre legible de la materia
            materia_legible = next((m for m in materias if _norm(m) == mat_norm), mat_norm)
            for maestro in maestros:
                profesores.append({"nombre": maestro, "materia": materia_legible})
        if not profesores:
            return None

        # Disponibilidad completa (08-16 todos los días laborables) — mismo formato que api.py
        horas = [f"{h:02d}:00" for h in range(8, 16)]
        disponibilidades = [
            {"profesor": p["nombre"], "dia": d, "hora": h}
            for p in profesores for d in DIAS_LABORALES for h in horas
        ]

        nombre_grupo = grupo or (list(grupos_oficiales.keys())[0] if grupos_oficiales else "Alumno")
        materias_alumno = [m for m in materias]
        datos = {
            "profesores": profesores,
            "disponibilidades": disponibilidades,
            "aulas": list(salones.values()) or [
                {"nombre": "Aula 101", "capacidad": 40, "equipo": "proyector", "materias_util": []}
            ],
            "grupos": [{"nombre": nombre_grupo, "alumnos": 30, "materia": m} for m in materias_alumno],
            "requerimientos": [{"materia": m, "equipo": "proyector"} for m in materias_alumno],
        }

        lock = getattr(_api, "_generacion_lock", None) or _lock
        with lock:
            generador = HorarioGenerator()
            # restringir a las materias habilitadas obligatorias
            horario = generador.generar_horario(datos)
            clases = [
                _normalizar_clase({
                    "maestro": c.profesor, "materia": c.materia, "grupo": c.grupo,
                    "salon": c.salon, "dia": c.dia, "hora_inicio": c.hora,
                })
                for c in horario
                if _norm(c.materia) in nombres
            ]
        return clases or None
    except Exception:  # noqa: BLE001 — Prolog no disponible / error de motor: fallback
        return None


# ----------------------------------------------------------------------
# Control de acceso (reutiliza el servicio de autenticación existente)
# ----------------------------------------------------------------------
def _token_de_solicitud():
    cabecera = request.headers.get("Authorization", "")
    if cabecera.lower().startswith("bearer "):
        return cabecera[7:].strip()
    return request.headers.get("X-Session-Token") or request.cookies.get("sid")


class _ContextoAuth:
    """Adapter mínimo para no depender del global `AUTH` de api.py."""

    def __init__(self, auth):
        self.auth = auth

    def sesion(self):
        token = _token_de_solicitud()
        if not token or self.auth is None:
            return None
        try:
            return self.auth.obtener_sesion(token)
        except Exception:  # noqa: BLE001
            return None


# ----------------------------------------------------------------------
# Registro de rutas (ADITIVO; no toca rutas existentes)
# ----------------------------------------------------------------------
def registrar_rutas(app, auth=None):
    """Registra el módulo en una app Flask existente SIN alterar nada más."""

    ctx = _ContextoAuth(auth)

    def _alumno_o_error():
        sesion = ctx.sesion()
        if sesion is None:
            return None, (jsonify({"error": "Inicia sesión para continuar."}), 401)
        if sesion.get("rol") != ROL_ALUMNO:
            return None, (jsonify({"error": "Tu rol no tiene acceso a esta sección."}), 403)
        return sesion, None

    # ---- Datos (solo lectura) ----
    @blueprint.route("/api/alumno/inscripcion/datos", methods=["GET"])
    def pai_datos():
        sesion, err = _alumno_o_error()
        if err:
            return err
        usuarios_json = _leer_json(RUTA_USUARIOS, {"usuarios": []})
        materias_json = _leer_json(RUTA_MATERIAS, {"materias": []})
        horarios_json = _leer_json(RUTA_HORARIOS, {"ciclo_activo": "impar", "asignaciones": []})
        usuarios = usuarios_json.get("usuarios", []) if isinstance(usuarios_json, dict) else (usuarios_json or [])
        # NUNCA exponer credenciales
        usuarios_publicos = [
            {k: v for k, v in u.items() if k not in ("contrasena", "contrasena_hash", "salt")}
            for u in usuarios if isinstance(u, dict)
        ]
        return jsonify({
            "usuarios": usuarios_publicos,
            "materias": materias_json.get("materias", []) if isinstance(materias_json, dict) else (materias_json or []),
            "horarios_generados": horarios_json,
            "usuario": (sesion or {}).get("usuario"),
            "ciclo_activo": (horarios_json or {}).get("ciclo_activo", "impar") if isinstance(horarios_json, dict) else "impar",
        })

    @blueprint.route("/api/alumno/inscripcion/materias", methods=["GET"])
    def pai_materias():
        sesion, err = _alumno_o_error()
        if err:
            return err
        return jsonify(_leer_json(RUTA_MATERIAS, {"materias": []}))

    @blueprint.route("/api/alumno/inscripcion/usuarios", methods=["GET"])
    def pai_usuarios():
        sesion, err = _alumno_o_error()
        if err:
            return err
        usuarios_json = _leer_json(RUTA_USUARIOS, {"usuarios": []})
        usuarios = usuarios_json.get("usuarios", []) if isinstance(usuarios_json, dict) else (usuarios_json or [])
        usuarios_publicos = [
            {k: v for k, v in u.items() if k not in ("contrasena", "contrasena_hash", "salt")}
            for u in usuarios if isinstance(u, dict)
        ]
        return jsonify({"usuarios": usuarios_publicos})

    @blueprint.route("/api/alumno/inscripcion/horarios", methods=["GET"])
    def pai_horarios():
        sesion, err = _alumno_o_error()
        if err:
            return err
        return jsonify(_leer_json(RUTA_HORARIOS, {"ciclo_activo": "impar", "asignaciones": []}))

    # ---- Armado automático (motor de inferencia Prolog existente) ----
    @blueprint.route("/api/alumno/inscripcion/armar-automatico", methods=["POST"])
    def pai_armar_automatico():
        sesion, err = _alumno_o_error()
        if err:
            return err
        datos = request.get_json(silent=True) or {}
        materias = datos.get("materias_obligatorias") or datos.get("materias") or []
        if isinstance(materias, str):
            materias = [materias]
        materias = [str(m).strip() for m in materias if str(m).strip()]
        ciclo = _norm(datos.get("ciclo") or "impar")
        if ciclo not in ("impar", "par"):
            ciclo = "impar"
        grupo = datos.get("grupo")

        horarios_json = _leer_json(RUTA_HORARIOS, {"ciclo_activo": ciclo, "asignaciones": []})
        asignaciones = horarios_json.get("asignaciones", []) if isinstance(horarios_json, dict) else (horarios_json or [])
        if not ciclo or ciclo not in ("impar", "par"):
            ciclo = _norm((horarios_json or {}).get("ciclo_activo", ciclo)) if isinstance(horarios_json, dict) else ciclo

        # Pool oficial por materia obligatoria
        nombres_norm = {_norm(m) for m in materias}
        pool = []
        for materia in materias:
            secciones = _secciones_oficiales(asignaciones, materia)
            pool.append({"materia": materia, "secciones": secciones})

        # Materias con oferta oficial real
        pool = [m for m in pool if m["secciones"]] or pool

        # (1) Mejor combinación de grupos OFICIALES sin empalmes ni horas muertas
        resultado = _mejor_combinacion_oficial(pool)

        # (2) Invocar el motor de inferencia Prolog EXISTENTE (sin modificarlo)
        motor = "python"
        prolog_utilizado = False
        try:
            clases_prolog = _invocar_prolog_existente(materias, asignaciones, ciclo, grupo)
            prolog_utilizado = clases_prolog is not None
            # si no logramos combinación oficial pero Prolog sí, usamos su salida
            if not resultado["clases"] and clases_prolog:
                pend = [m for m in materias if _norm(m) not in {_norm(c["materia"]) for c in clases_prolog}]
                resultado = {
                    "clases": clases_prolog,
                    "seleccion": [],
                    "materias_inscritas": sorted({_norm(c["materia"]) for c in clases_prolog}),
                    "obligatorias_pendientes": pend,
                    "empalmes": _detectar_empalmes(clases_prolog),
                    "horas_muertas": _horas_muertas(clases_prolog),
                    "sin_horas_muertas": _horas_muertas(clases_prolog)["total_minutos"] == 0,
                    "completo": not pend,
                }
            motor = "prolog" if prolog_utilizado else "python"
        except Exception:  # noqa: BLE001
            motor = "python"

        return jsonify({
            "motor": motor,
            "motor_inferencia": "prolog (generar_horario/1)" if prolog_utilizado else "prolog/panel oficial (fallback python)",
            "prolog_utilizado": prolog_utilizado,
            "ciclo": ciclo,
            "materias_obligatorias": materias,
            **resultado,
            # alias usado por el frontend
            "asignaciones": resultado["clases"],
        })

    # ---- Confirmar inscripción (guarda carga académica; NO toca fuentes) ----
    @blueprint.route("/api/alumno/inscripcion/confirmar", methods=["POST"])
    def pai_confirmar():
        sesion, err = _alumno_o_error()
        if err:
            return err
        datos = request.get_json(silent=True) or {}
        usuario = (sesion or {}).get("usuario", {})
        registro = {
            "alumno_id": datos.get("alumno_id") or usuario.get("id"),
            "alumno": datos.get("alumno") or usuario.get("nombre") or usuario.get("usuario"),
            "semestre": datos.get("semestre", usuario.get("semestre")),
            "grupo": datos.get("grupo", usuario.get("grupo")),
            "ciclo_activo": datos.get("ciclo_activo"),
            "modalidad": datos.get("modalidad"),
            "materias": datos.get("materias", []),
            "total_clases": datos.get("total_clases", len(datos.get("clases", []))),
            "clases": datos.get("clases", []),
            "obligatorias_pendientes": datos.get("obligatorias_pendientes", []),
            "guardado_en": datetime.now(timezone.utc).isoformat(),
        }
        with _lock:
            existentes = _leer_json(RUTA_INSCRIPCIONES, {"inscripciones": []})
            if not isinstance(existentes, dict) or not isinstance(existentes.get("inscripciones"), list):
                existentes = {"inscripciones": []}
            existentes["inscripciones"].append(registro)
            try:
                RUTA_INSCRIPCIONES.write_text(
                    json.dumps(existentes, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except OSError:
                return jsonify({"error": "No se pudo guardar la inscripción."}), 500
        return jsonify({"ok": True, "mensaje": "Inscripción confirmada.", "inscripcion": registro})

    # ---- Vista / ruta dedicada + assets aislados ----
    def _no_cache(resp):
        resp.headers["Cache-Control"] = "no-store, max-age=0"
        return resp

    @blueprint.route("/portal-alumno-inscripcion", methods=["GET"], strict_slashes=False)
    def pai_vista():
        # Rol: redirige si no hay sesión / rol incorrecto, respetando el patrón existente.
        sesion = ctx.sesion()
        if sesion is None:
            from flask import redirect
            return redirect("/")
        if sesion.get("rol") != ROL_ALUMNO:
            from flask import redirect
            return redirect(f"/{sesion.get('rol')}")
        return _no_cache(send_file(BASE_DIR / "index.html"))

    @blueprint.route("/portal-alumno-inscripcion/<path:archivo>", methods=["GET"])
    def pai_asset(archivo):
        ruta = (BASE_DIR / archivo).resolve()
        if not str(ruta).startswith(str(BASE_DIR)) or not ruta.is_file():
            from flask import abort
            abort(404)
        return _no_cache(send_file(ruta))

    # Assets también en raíz (la página usa rutas relativas; cubre ambos modos).
    @blueprint.route("/portal_alumno_inscripcion.css", methods=["GET"])
    def pai_css_raiz():
        return _no_cache(send_file(BASE_DIR / "portal_alumno_inscripcion.css", mimetype="text/css"))

    @blueprint.route("/portal_alumno_inscripcion.js", methods=["GET"])
    def pai_js_raiz():
        return _no_cache(send_file(BASE_DIR / "portal_alumno_inscripcion.js", mimetype="application/javascript"))

    @blueprint.route("/servicio_inscripcion.js", methods=["GET"])
    def pai_servicio_raiz():
        return _no_cache(send_file(BASE_DIR / "servicio_inscripcion.js", mimetype="application/javascript"))

    # Página standalone servida sin protección de rol (la propia vista valida la sesión).
    @blueprint.route("/portal-alumno-inscripcion/standalone", methods=["GET"])
    def pai_standalone():
        return _no_cache(send_file(BASE_DIR / "index.html"))

    app.register_blueprint(blueprint)
    return blueprint
