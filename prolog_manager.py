import logging
import os
import re
import threading
from typing import List, Dict

# En Windows, pyswip necesita saber dónde está SWI-Prolog (libswipl.dll).
# Debe definirse ANTES de importar pyswip.
if os.name == "nt" and "SWI_HOME_DIR" not in os.environ:
    _swipl = r"C:\Program Files\swipl"
    if os.path.isdir(_swipl):
        os.environ["SWI_HOME_DIR"] = _swipl

from pyswip import Prolog

logger = logging.getLogger(__name__)

# Días laborables y cupos máximos.
DIAS_LABORALES = ["lunes", "martes", "miercoles", "jueves", "viernes"]
MAX_CLASES_POR_MATERIA_DIA = 2
MAX_CLASES_PROFESOR_DIA = 4
MAX_HORAS_GRUPO_DIA = 6
LIMITE_INFERENCIAS = 2000000

# Predicados dinámicos (hechos y reglas que se cargan en tiempo de ejecución).
PREDICADOS_DINAMICOS = [
    "profesor/2",
    "disponible/3",
    "salon/3",
    "materia_util/2",
    "grupo/2",
    "grupo_materia/2",
    "requiere/2",
    "dia/1",
    "dia_ordenado_grupo/3",
    "siguiente_hora/2",
    "limite_horario/2",
    "hora_en_rango/1",
    "adecuado/3",
    "asignacion_valida/6",
    "ciclo_actual/1",
    "materia_semestre/2",
    "horas_semana_par/3",
    "asignacion_maestro/3",
    "sesiones_por_par/3",
    "generar_horario/1",
    "sesiones_requeridas/1",
    "bloques_requeridos/1",
    "contar_candidatos/2",
    "ordenar_por_restriccion/2",
    "asignar_una/5",
    "asignar_bloque_2h/6",
    "asignar_todas/3",
    "mejor_parcial/3",
    "empalme_acumulado/6",
    "cupo_dia_acumulado/5",
    "cupo_dia_profesor/4",
    "cupo_dia_grupo/4",
    "contar_materia_dia/4",
    "contar_profesor_dia/4",
    "contar_grupo_dia/4",
    "cupo_semana_acumulado/4",
]

# Predicados de autorización. Se declaran por separado (NO en PREDICADOS_DINAMICOS)
# para que la creación de un HorarioGenerator no borre usuarios ni sesiones activas:
# todos los PrologManager comparten un único motor pyswip por proceso.
PREDICADOS_AUTORIZACION = [
    "usuario_registrado/6",  # (Id, Usuario, Hash, Salt, Rol, Activo)
    "rol_permitido/2",       # (Rol, Portal)
    "sesion_activa/3",       # (Token, Id, Rol)
    "credencial_valida/4",   # (Usuario, HashCalculado, Id, Rol)
    "usuario_permitido/3",   # (Usuario, Id, Rol)
    "acceso_permitido/3",    # (Token, Portal, Rol)
    "token_valido/1",        # (Token)
    "sesion_id/2",           # (Token, Id)
    "sesion_rol/2",          # (Token, Rol)
]

# Reglas (no hechos de datos) que se recompilan al crear un AuthService.
# usuario_registrado/6 y sesion_activa/3 se gestionan explícitamente desde
# auth_service.py y por eso NO se incluyen aquí.
REGLAS_AUTORIZACION = [
    "rol_permitido/2",
    "credencial_valida/4",
    "usuario_permitido/3",
    "acceso_permitido/3",
    "token_valido/1",
    "sesion_id/2",
    "sesion_rol/2",
]


def atom(valor) -> str:
    """Convierte un valor a átomo Prolog seguro (con comillas simples)."""
    texto = str(valor).replace("\\", "\\\\").replace("'", "\\'")
    return f"'{texto}'"


class PrologManager:
    _lock = threading.Lock()

    def __init__(self):
        self.prolog = Prolog()
        self._reglas_definidas = False
        self._reglas_autorizacion_definidas = False
        self._preparar_base()

    # ------------------------------------------------------------------
    # Preparación
    # ------------------------------------------------------------------
    def _preparar_base(self):
        """Declara predicados dinámicos y borra datos/reglas previas.

        pyswip comparte un único motor Prolog por proceso; sin esta limpieza
        dos instancias duplicarían hechos y reglas.
        """
        for pred in PREDICADOS_DINAMICOS:
            list(self.prolog.query(f"dynamic({pred})"))
            nombre, aridad = pred.split("/")
            variables = ", ".join(["_"] * int(aridad))
            list(self.prolog.query(f"retractall({nombre}({variables}))"))

    def asegurar_reglas_definidas(self):
        """Asegura que las reglas lógicas estén definidas en Prolog."""
        if not self._reglas_definidas:
            self._definir_reglas()
            self._reglas_definidas = True

    def asegurar_reglas_autorizacion(self):
        """Declara y compila las reglas declarativas de acceso y sesión.

        Estas reglas viven en el mismo motor Prolog que el generador de horarios.
        Se declaran una sola vez por instancia; los hechos de usuario/sesión se
        cargan desde ``auth_service.py`` y no se confunden con los hechos del
        horario.
        """
        with PrologManager._lock:
            if not self._reglas_autorizacion_definidas:
                for pred in PREDICADOS_AUTORIZACION:
                    list(self.prolog.query(f"dynamic({pred})"))
                self._definir_reglas_autorizacion()
                self._reglas_autorizacion_definidas = True

    def _definir_reglas_autorizacion(self):
        """Reglas Prolog para credenciales, roles permitidos y sesiones activas."""
        logger.info("--- DECLARACIÓN DE REGLAS DE AUTORIZACIÓN ---")

        # Evita reglas duplicadas si se crea más de un AuthService en el proceso.
        for pred in REGLAS_AUTORIZACION:
            nombre, aridad = pred.split("/")
            variables = ", ".join(["_"] * int(aridad))
            list(self.prolog.query(f"retractall({nombre}({variables}))"))

        # Un rol sólo puede entrar a su propio portal.
        self.prolog.assertz(r"rol_permitido(jefe, jefe)")
        self.prolog.assertz(r"rol_permitido(maestro, maestro)")
        self.prolog.assertz(r"rol_permitido(alumno, alumno)")

        # La contraseña se valida en Python por ser PBKDF2; Prolog comprueba
        # que el hash calculado coincide con el guardado y que el usuario está activo.
        self.prolog.assertz(
            r"credencial_valida(Usuario, HashCalculado, Id, Rol) :- "
            r"usuario_registrado(Id, Usuario, HashGuardado, _, Rol, true), "
            r"HashGuardado == HashCalculado"
        )

        # Regla de compatibilidad para registros heredados con contraseña en texto plano.
        self.prolog.assertz(
            r"usuario_permitido(Usuario, Id, Rol) :- "
            r"usuario_registrado(Id, Usuario, _, _, Rol, true), "
            r"rol_permitido(Rol, _)"
        )

        # Una sesión sólo es válida si tiene token activo Y un rol autorizado.
        self.prolog.assertz(
            r"acceso_permitido(Token, Portal, Rol) :- "
            r"sesion_activa(Token, _, Rol), "
            r"rol_permitido(Rol, Portal)"
        )
        self.prolog.assertz(r"token_valido(Token) :- sesion_activa(Token, _, _)")
        self.prolog.assertz(r"sesion_id(Token, Id) :- sesion_activa(Token, Id, _)")
        self.prolog.assertz(r"sesion_rol(Token, Rol) :- sesion_activa(Token, _, Rol)")

        logger.info("Reglas de autorización compiladas correctamente")

    def _definir_reglas(self):
        """Define todas las reglas lógicas del sistema de horarios en Prolog.

        La búsqueda del horario vive ahora íntegramente en Prolog:
        - generar_horario/1 es el punto de entrada.
        - Las sesiones se construyen una a una con backtracking.
        - El acumulado viaja como argumento de lista (no assertz/retractall
          durante la búsqueda).

        Nota: los strings pasados a assertz NO llevan punto final (.) porque
        pyswip ya envuelve el término en assertz(...).
        """
        logger.info("--- DECLARACIÓN DE REGLAS LÓGICAS ---")

        # 1. Adecuación de salón (restricción dura).
        self.prolog.assertz(
            r"adecuado(Salon, Alumnos, Materia) :- "
            r"salon(Salon, Capacidad, EquipoSalon), "
            r"requiere(Materia, EquipoRequerido), "
            r"(\+ materia_util(Salon, _) ; materia_util(Salon, Materia)), "
            r"Capacidad >= Alumnos, "
            r"EquipoSalon = EquipoRequerido"
        )

        # 2. Días laborables, pares de horas consecutivas y límite horario entrada/salida.
        for d in DIAS_LABORALES:
            self.prolog.assertz(f"dia({atom(d)})")
        self.prolog.assertz(
            r"siguiente_hora(H1, H2) :- "
            r"(   limite_horario(7, _) "
            r"->  member(H1-H2, ['07:00'-'08:00', '09:00'-'10:00', '11:00'-'12:00', "
            r"                   '08:00'-'09:00', '10:00'-'11:00', '12:00'-'13:00']) "
            r";   member(H1-H2, ['08:00'-'09:00', '10:00'-'11:00', '12:00'-'13:00', '14:00'-'15:00', "
            r"                   '07:00'-'08:00', '09:00'-'10:00', '11:00'-'12:00', '13:00'-'14:00']) "
            r")"
        )
        self.prolog.assertz(
            r"hora_en_rango(Hora) :- "
            r"(   limite_horario(Entrada, Salida) "
            r"->  sub_atom(Hora, 0, 2, _, HStr), atom_number(HStr, H), H >= Entrada, H < Salida "
            r";   true "
            r")"
        )

        # 3. Empalme contra el acumulado (lista de sesiones ya asignadas).
        self.prolog.assertz(
            r"empalme_acumulado(Prof, Grupo, Salon, Dia, Hora, Acumulado) :- "
            r"member(sesion(Prof, _, _, _, Dia, Hora), Acumulado)"
        )
        self.prolog.assertz(
            r"empalme_acumulado(Prof, Grupo, Salon, Dia, Hora, Acumulado) :- "
            r"member(sesion(_, _, Grupo, _, Dia, Hora), Acumulado)"
        )
        self.prolog.assertz(
            r"empalme_acumulado(Prof, Grupo, Salon, Dia, Hora, Acumulado) :- "
            r"member(sesion(_, _, _, Salon, Dia, Hora), Acumulado)"
        )

        # 4. Cupos diarios acumulados (materia/grupo, profesor y grupo por día).
        self.prolog.assertz(r"contar_materia_dia([], _, _, 0)")
        self.prolog.assertz(
            r"contar_materia_dia([sesion(_, M, G, _, D, _)|Resto], G, D-M, Total) :- !, "
            r"contar_materia_dia(Resto, G, D-M, Sub), Total is Sub + 1"
        )
        self.prolog.assertz(
            r"contar_materia_dia([_|Resto], G, D-M, Total) :- "
            r"contar_materia_dia(Resto, G, D-M, Total)"
        )
        self.prolog.assertz(
            r"cupo_dia_acumulado(Grupo, Dia, Materia, Max, Acumulado) :- "
            r"contar_materia_dia(Acumulado, Grupo, Dia-Materia, N), "
            r"N < Max"
        )

        self.prolog.assertz(r"contar_profesor_dia([], _, _, 0)")
        self.prolog.assertz(
            r"contar_profesor_dia([sesion(P, _, _, _, D, _)|Resto], P, D, Total) :- !, "
            r"contar_profesor_dia(Resto, P, D, Sub), Total is Sub + 1"
        )
        self.prolog.assertz(
            r"contar_profesor_dia([_|Resto], P, D, Total) :- "
            r"contar_profesor_dia(Resto, P, D, Total)"
        )
        self.prolog.assertz(
            r"cupo_dia_profesor(Prof, Dia, HorasNuevas, Acumulado) :- "
            r"contar_profesor_dia(Acumulado, Prof, Dia, N), "
            f"N + HorasNuevas =< {MAX_CLASES_PROFESOR_DIA}"
        )

        self.prolog.assertz(r"contar_grupo_dia([], _, _, 0)")
        self.prolog.assertz(
            r"contar_grupo_dia([sesion(_, _, G, _, D, _)|Resto], G, D, Total) :- !, "
            r"contar_grupo_dia(Resto, G, D, Sub), Total is Sub + 1"
        )
        self.prolog.assertz(
            r"contar_grupo_dia([_|Resto], G, D, Total) :- "
            r"contar_grupo_dia(Resto, G, D, Total)"
        )
        self.prolog.assertz(
            r"cupo_dia_grupo(Grupo, Dia, HorasNuevas, Acumulado) :- "
            r"contar_grupo_dia(Acumulado, Grupo, Dia, N), "
            f"N + HorasNuevas =< {MAX_HORAS_GRUPO_DIA}"
        )

        # Días ordenados de menor a mayor carga para el grupo (equilibra lunes-viernes).
        self.prolog.assertz(
            r"dia_ordenado_grupo(Grupo, Acumulado, Dia) :- "
            r"findall(Carga-D, (dia(D), contar_grupo_dia(Acumulado, Grupo, D, Carga)), Pares), "
            r"keysort(Pares, Ordenados), "
            r"member(_-Dia, Ordenados)"
        )

        # 5. Contar candidatos de un bloque/sesión (heurística MRV + grado del profesor).
        self.prolog.assertz(
            r"contar_candidatos(bloque(Prof, Materia, Grupo, _), Score) :- !, "
            r"findall(_, (dia(Dia), siguiente_hora(H1, H2), disponible(Prof, Dia, H1), disponible(Prof, Dia, H2), grupo(Grupo, Alumnos), adecuado(Salon, Alumnos, Materia)), C), "
            r"length(C, Cand), "
            r"findall(_, (grupo_materia(G2, M2), (asignacion_maestro(G2, M2, Prof) -> true ; profesor(Prof, M2))), CargaP), "
            r"length(CargaP, NumPares), "
            r"Score is Cand - NumPares * 100"
        )
        self.prolog.assertz(
            r"contar_candidatos(sesion(Prof, Materia, Grupo, _, _, _), N) :- "
            r"findall(_, (dia(Dia), disponible(Prof, Dia, Hora), grupo(Grupo, Alumnos), adecuado(Salon, Alumnos, Materia)), C), "
            r"length(C, N)"
        )
        self.prolog.assertz(
            r"ordenar_por_restriccion(Sesiones, Ordenadas) :- "
            r"maplist(contar_candidatos, Sesiones, Conteos), "
            r"pairs_keys_values(Pares, Conteos, Sesiones), "
            r"keysort(Pares, OrdenadasPares), "
            r"pairs_values(OrdenadasPares, Ordenadas)"
        )

        # 6. Asignar un bloque consecutivo de 2 horas (mínimo 2 horas por clase).
        self.prolog.assertz(
            r"asignar_bloque_2h(Prof, Materia, Grupo, Acumulado, "
            r"sesion(Prof, Materia, Grupo, Salon, Dia, H1), "
            r"sesion(Prof, Materia, Grupo, Salon, Dia, H2)) :- "
            r"dia_ordenado_grupo(Grupo, Acumulado, Dia), "
            r"cupo_dia_profesor(Prof, Dia, 2, Acumulado), "
            r"cupo_dia_grupo(Grupo, Dia, 2, Acumulado), "
            r"contar_materia_dia(Acumulado, Grupo, Dia-Materia, NM), NM =:= 0, "
            r"siguiente_hora(H1, H2), "
            r"hora_en_rango(H1), "
            r"hora_en_rango(H2), "
            r"disponible(Prof, Dia, H1), "
            r"disponible(Prof, Dia, H2), "
            r"\+ member(sesion(Prof, _, _, _, Dia, H1), Acumulado), "
            r"\+ member(sesion(Prof, _, _, _, Dia, H2), Acumulado), "
            r"\+ member(sesion(_, _, Grupo, _, Dia, H1), Acumulado), "
            r"\+ member(sesion(_, _, Grupo, _, Dia, H2), Acumulado), "
            r"grupo(Grupo, Alumnos), "
            r"once((adecuado(Salon, Alumnos, Materia), "
            r"\+ member(sesion(_, _, _, Salon, Dia, H1), Acumulado), "
            r"\+ member(sesion(_, _, _, Salon, Dia, H2), Acumulado)))"
        )

        # 6b. Asignar una sesión individual (respaldo si algún par tiene 1 hora impar).
        self.prolog.assertz(
            r"asignar_una(Prof, Materia, Grupo, Acumulado, sesion(Prof, Materia, Grupo, Salon, Dia, Hora)) :- "
            r"dia(Dia), "
            r"disponible(Prof, Dia, Hora), "
            r"hora_en_rango(Hora), "
            r"grupo(Grupo, Alumnos), "
            r"adecuado(Salon, Alumnos, Materia), "
            r"\+ empalme_acumulado(Prof, Grupo, Salon, Dia, Hora, Acumulado), "
            f"cupo_dia_acumulado(Grupo, Dia, Materia, {MAX_CLASES_POR_MATERIA_DIA}, Acumulado), "
            r"cupo_dia_profesor(Prof, Dia, 1, Acumulado), "
            r"cupo_dia_grupo(Grupo, Dia, 1, Acumulado)"
        )

        # 7. Asignar todos los bloques recursivamente con backtracking y acumulado por lista.
        self.prolog.assertz(
            r"asignar_todas([], Horario, Horario)"
        )
        self.prolog.assertz(
            r"asignar_todas([bloque(Prof, Materia, Grupo, 2)|Resto], Acumulado, Horario) :- !, "
            r"asignar_bloque_2h(Prof, Materia, Grupo, Acumulado, S1, S2), "
            r"asignar_todas(Resto, [S2, S1|Acumulado], Horario)"
        )
        self.prolog.assertz(
            r"asignar_todas([bloque(Prof, Materia, Grupo, 1)|Resto], Acumulado, Horario) :- !, "
            r"asignar_una(Prof, Materia, Grupo, Acumulado, S1), "
            r"asignar_todas(Resto, [S1|Acumulado], Horario)"
        )

        # 8. Mejor solución parcial (determinista con -> para evitar 2^N ramas).
        self.prolog.assertz(
            r"mejor_parcial([], Acumulado, Acumulado) :- !"
        )
        self.prolog.assertz(
            r"mejor_parcial([bloque(Prof, Materia, Grupo, 2)|Resto], Acumulado, Mejor) :- !, "
            r"(   once(asignar_bloque_2h(Prof, Materia, Grupo, Acumulado, S1, S2)) "
            r"->  mejor_parcial(Resto, [S2, S1|Acumulado], Mejor) "
            r";   mejor_parcial(Resto, Acumulado, Mejor) "
            r")"
        )
        self.prolog.assertz(
            r"mejor_parcial([bloque(Prof, Materia, Grupo, 1)|Resto], Acumulado, Mejor) :- !, "
            r"(   once(asignar_una(Prof, Materia, Grupo, Acumulado, S1)) "
            r"->  mejor_parcial(Resto, [S1|Acumulado], Mejor) "
            r";   mejor_parcial(Resto, Acumulado, Mejor) "
            r")"
        )

        # 9. Sesiones por par grupo-materia (usa horas_semana_par/3 si existe, 4 por defecto).
        self.prolog.assertz(
            r"sesiones_por_par(Grupo, Materia, N) :- "
            r"( horas_semana_par(Grupo, Materia, N) -> true ; N = 4 )"
        )

        # 10. Predicado principal: generar_horario(Horario).
        # Concepto: REGLA + CUT (!)
        # Descripción: define el objetivo raíz de la CONSULTA desde Python. El cut evita
        # explorar ramas alternativas inútiles cuando ya se tomó una decisión.
        self.prolog.assertz(
            r"generar_horario(Horario) :- "
            r"bloques_requeridos(Bloques), "
            r"ordenar_por_restriccion(Bloques, BloquesOrd), "
            r"(   call_with_inference_limit(once(asignar_todas(BloquesOrd, [], Horario)), "
            f"{LIMITE_INFERENCIAS}, Resultado), "
            r"    Resultado \== inference_limit_exceeded -> ! "
            r";   mejor_parcial(BloquesOrd, [], Horario), ! "
            r")"
        )

        # 11. Bloques requeridos: divide N horas semanales en bloques de 2h (+ 1h si es impar).
        self.prolog.assertz(
            r"bloques_requeridos(Bloques) :- "
            r"findall(bloque(Prof, Materia, Grupo, Dur), "
            r"(   grupo_materia(Grupo, Materia), "
            r"    (   asignacion_maestro(Grupo, Materia, Prof) -> true "
            r"    ;   profesor(Prof, Materia) "
            r"    ), "
            r"    sesiones_por_par(Grupo, Materia, N), "
            r"    Num2 is N // 2, Resto1 is N mod 2, "
            r"    (   between(1, Num2, _), Dur = 2 "
            r"    ;   Resto1 =:= 1, Dur = 1 "
            r"    ) "
            r"), Bloques)"
        )

        # Compatibilidad con sesiones_requeridas/1.
        self.prolog.assertz(
            r"sesiones_requeridas(Sesiones) :- "
            r"findall(sesion(Prof, Materia, Grupo, _, _, _), "
            r"(   grupo_materia(Grupo, Materia), "
            r"    (   asignacion_maestro(Grupo, Materia, Prof) -> true "
            r"    ;   profesor(Prof, Materia) "
            r"    ), "
            r"    sesiones_por_par(Grupo, Materia, N), "
            r"    between(1, N, _) "
            r"), Sesiones)"
        )

        logger.info("Reglas compiladas correctamente")

    # ------------------------------------------------------------------
    # Consultas
    # ------------------------------------------------------------------
    def generar_horario_prolog(self) -> List[Dict]:
        """Llama UNA vez a generar_horario/1 y devuelve la lista de sesiones asignadas.

        Cada elemento es un dict con claves: Prof, Materia, Grupo, Salon, Dia, Hora.
        """
        with self._lock:
            list(self.prolog.query("retractall(clase_registrada(_, _, _, _, _, _))"))
            resultados = list(self.prolog.query(
                "generar_horario(Horario), "
                "findall([P, M, G, S, D, H], member(sesion(P, M, G, S, D, H), Horario), Filas)"
            ))
            if not resultados:
                return []

            filas_term = resultados[0]["Filas"]
            asignaciones: List[Dict] = []
            for fila in self._iterar_lista_prolog(filas_term):
                args = list(fila) if isinstance(fila, (list, tuple)) else self._args_de_termino(fila)
                if len(args) >= 6:
                    asignaciones.append({
                        "Prof": str(args[0]),
                        "Materia": str(args[1]),
                        "Grupo": str(args[2]),
                        "Salon": str(args[3]),
                        "Dia": str(args[4]),
                        "Hora": str(args[5]),
                    })
            return asignaciones

    # --- utilidades internas para leer términos de pyswip -------------
    @staticmethod
    def _iterar_lista_prolog(term):
        """Itera sobre una lista de Prolog devuelta por pyswip.

        Maneja listas nativas de Python, términos encadenados
        .(Cabeza, Cola), vacías [] y strings 'sesion(...)'.
        """
        if isinstance(term, list):
            for elemento in term:
                yield elemento
            return

        functor = getattr(term, "functor", None)
        args = getattr(term, "args", None)

        if functor == "[]" or (isinstance(term, str) and term == "[]"):
            return
        if functor == "." and args and len(args) == 2:
            cabeza, cola = args
            yield cabeza
            yield from PrologManager._iterar_lista_prolog(cola)
        else:
            yield term

    @staticmethod
    def _args_de_termino(term):
        """Devuelve los argumentos de un término compuesto, o [] si no tiene.

        pyswip puede devolver términos como strings planos (p. ej.
        \"sesion('Prof', 'FUND,Y ARQ. DE COMP. EN LA NUB', ...)\"); respeta
        átomos entre comillas simples al separar por comas.
        """
        if isinstance(term, str):
            m = re.match(r"\w+\((.*)\)\s*$", term.strip(), re.DOTALL)
            if not m:
                return []
            cuerpo = m.group(1)
            args = []
            buf = []
            en_comillas = False
            escape = False
            profundidad = 0
            i = 0
            while i < len(cuerpo):
                ch = cuerpo[i]
                if escape:
                    buf.append(ch)
                    escape = False
                elif en_comillas:
                    if ch == "\\":
                        escape = True
                    elif ch == "'":
                        if i + 1 < len(cuerpo) and cuerpo[i + 1] == "'":
                            buf.append("'")
                            i += 1
                        else:
                            en_comillas = False
                    else:
                        buf.append(ch)
                else:
                    if ch == "'":
                        en_comillas = True
                    elif ch in "([":
                        profundidad += 1
                        buf.append(ch)
                    elif ch in ")]":
                        profundidad = max(0, profundidad - 1)
                        buf.append(ch)
                    elif ch == "," and profundidad == 0:
                        args.append("".join(buf).strip())
                        buf = []
                    else:
                        buf.append(ch)
                i += 1
            args.append("".join(buf).strip())
            return args
        args = getattr(term, "args", None)
        if args is None:
            return []
        return list(args)
