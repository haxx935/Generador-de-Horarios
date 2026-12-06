# -*- coding: utf-8 -*-
"""Lanzador AISLADO del Portal del Alumno (Inscripción Inteligente).

No modifica `api.py`. Reutiliza la app Flask + servicio de autenticación
existentes y REGISTRA (de forma aditiva) las rutas nuevas del módulo.

Ejecutar desde la raíz del proyecto:

    python portal_alumno_inscripcion/app.py
    # o:  python -m portal_alumno_inscripcion.app

Luego abrir:  http://127.0.0.1:5000/portal-alumno-inscripcion
(iniciar sesión como rol 'alumno'; p. ej. usuario `alumno` / `alumno123`).

Alternativa sin tocar nada: `python api.py` y abrir la vista standalone en
    http://127.0.0.1:5000/static/...   (no) — usar el lanzador de arriba,
o integrar en tu propia app:

    from portal_alumno_inscripcion.portal_alumno_inscripcion import registrar_rutas
    registrar_rutas(app, AUTH)
"""

import sys
from pathlib import Path

# Permitir ejecutar como script suelto desde cualquier cwd.
PROYECTO_DIR = Path(__file__).resolve().parent.parent
if str(PROYECTO_DIR) not in sys.path:
    sys.path.insert(0, str(PROYECTO_DIR))

from api import AUTH, app  # noqa: E402
from portal_alumno_inscripcion.portal_alumno_inscripcion import registrar_rutas  # noqa: E402

# Registro ADITIVO de rutas nuevas; nada existente se toca.
registrar_rutas(app, AUTH)

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
