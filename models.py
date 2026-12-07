from typing import List

from prolog_manager import atom

# PROGRAMACIÓN LÓGICA:
# - to_prolog_fact / to_prolog_materia_util producen strings de HECHOS (facts)
#   Prolog (profesor/2, disponible/3, salon/3, requiere/2, materia_util/2).
#   Son cláusulas atómicas que Python inserta en la KB con assertz; no definen reglas.


class Profesor:
    def __init__(self, nombre: str, materia: str):
        self.nombre = nombre
        self.materia = materia

    def to_prolog_fact(self) -> str:
        return f"profesor({atom(self.nombre)}, {atom(self.materia)})"


class Disponibilidad:
    def __init__(self, profesor: str, dia: str, hora: str):
        self.profesor = profesor
        self.dia = dia
        self.hora = hora

    def to_prolog_fact(self) -> str:
        return f"disponible({atom(self.profesor)}, {atom(self.dia)}, {atom(self.hora)})"


class Salon:
    def __init__(self, nombre: str, capacidad: int, equipo: str, materias_util=None):
        self.nombre = nombre
        self.capacidad = capacidad
        self.equipo = equipo
        self.materias_util = materias_util or []

    def to_prolog_fact(self) -> str:
        return f"salon({atom(self.nombre)}, {self.capacidad}, {atom(self.equipo)})"

    def to_prolog_materia_util(self) -> List[str]:
        return [
            f"materia_util({atom(self.nombre)}, {atom(m)})"
            for m in self.materias_util
        ]


class Grupo:
    def __init__(self, nombre: str, alumnos: int, materia: str):
        self.nombre = nombre
        self.alumnos = alumnos
        self.materia = materia


class Requerimiento:
    def __init__(self, materia: str, equipo: str):
        self.materia = materia
        self.equipo = equipo

    def to_prolog_fact(self) -> str:
        return f"requiere({atom(self.materia)}, {atom(self.equipo)})"
class Clase:
    def __init__(self, profesor: str, materia: str, grupo: str, salon: str, dia: str, hora: str):
        self.profesor = profesor
        self.materia = materia
        self.grupo = grupo
        self.salon = salon
        self.dia = dia
        self.hora = hora