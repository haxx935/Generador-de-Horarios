# Portal del Alumno (Inscripción Inteligente)

Sección/pantalla **aislada y aditiva** para el sistema **Generador Inteligente de Horarios**.
**No modifica** ningún archivo, ruta, estilo global ni lógica de las pantallas existentes
(`index.html`, `app.js`, `style.css`, `api.py`, `prolog_manager.py`, `auth_service.py`, …).

## Stack detectado (ya presente en el proyecto)

- **Frontend**: HTML + **JavaScript vanilla** (sin framework de componentes), servido como estático.
- **CSS**: **CSS plano**, variables CSS de `:root`, clases reutilizables (`panel`, `btn`, `btn-primary`,
  `btn-success`, `btn-secondary`, `btn-accion-principal`, `materia-card`, `materia-asignada`,
  `materia-estado`, `estado-*`, `materia-grid`, `chip-semestre`, `tab-btn`, `tabs`, `tab-content`,
  `tabla-horario`, `clase`, `badge`, `perfil-card`, `texto-suave`, `field-label`, `checkbox-item`, …).
  **No** se usa Tailwind/Bootstrap/React/Vue. **No** se modifica `style.css`.
- **Backend**: **Flask 3** (+ `flask-cors`), sesión por token en `sessionStorage` + cookie `HttpOnly`
  (`sid`), `Authorization: Bearer`, `POST /api/login`, `POST /api/login-demo`, `GET /api/session`,
  `GET /api/horario`, `requiere_sesion`, rol `alumno`.
- **Motor de inferencia**: **SWI-Prolog vía pyswip**, `prolog_manager.PrologManager`,
  predicado **`generar_horario/1`**, `horario_generator.HorarioGenerator`, lock `_generacion_lock`.
- **Datos (estructura idéntica)**:
  - `usuarios.json` → `{usuarios:[{id,usuario,nombre,rol,activo,semestre,grupo,materias_aprobadas,kardex,…}]}`
  - `materias.json` → `{materias:[{clave,nombre,codigo,semestre,equipo_requerido,prerrequisito,…}]}`
  - `horarios_generados.json` → `{ciclo_activo,asignaciones:[{maestro,materia,grupo,salon,dia,hora_inicio,hora_fin,bloque,…}]}`
  - ciclo `impar`/`par`; días `lunes…viernes`(+`sabado`); bloques `07-08…17-18`.

## Contenido del módulo

| Archivo | Papel |
|---|---|
| `index.html` | Vista standalone aislada. Reutiliza `../style.css` + `portal_alumno_inscripcion.css`. |
| `servicio_inscripcion.js` | **Capa pura (sin DOM/red)**: lee y cruza (solo lectura) usuarios/materias/horario; historial académico; cadena de prerrequisitos; ciclo Impar/Par; catálogo habilitadas/bloqueadas; grupos oficiales; **empalmes**; **horas muertas**; **armado automático** (backtracking, sin empalmes, sin horas muertas); validación. Expone `window.PAIServicio`. |
| `portal_alumno_inscripcion.js` | **Componente de vista** (vanilla JS). Renderiza encabezado, catálogo, tabs, vista previa semanal y confirmación; sesión; invoca motor Prolog; guarda inscripción. Expone `window.PortalAlumnoInscripcion`. |
| `portal_alumno_inscripcion.css` | Estilos **namespaced** bajo `#portal-alumno-inscripcion`; no toca nada global. |
| `portal_alumno_inscripcion.py` | **Flask blueprint aditivo** `registrar_rutas(app, auth)`. Sólo lectura; reutiliza motor Prolog existente; nunca reescribe `usuarios.json`/`materias.json`/`horarios_generados.json`. |
| `app.py` | **Lanzador aislado**: importa la app Flask existente y registra el módulo **sin tocar `api.py`**. |
| `__init__.py` | Exporta `registrar_rutas`, `blueprint`. |

## Cómo integrar la ruta (sin romper lo existente)

### Opción 1 — Lanzador aislado (no edita `api.py`)

```bash
python portal_alumno_inscripcion/app.py
# abrir http://127.0.0.1:5000/portal-alumno-inscripcion
# iniciar sesión como rol "alumno" (demo: usuario `alumno` / contraseña `alumno123`,
# o botón "Alumno" en /api/login-demo)
```

### Opción 2 — Registrar el módulo en tu propia app Flask

```python
from portal_alumno_inscripcion.portal_alumno_inscripcion import registrar_rutas
registrar_rutas(app, AUTH)   # AUTH = servicio de autenticación existente
```

### Opción 3 — Vista standalone (sin tocar nada)

Abrir `portal_alumno_inscripcion/index.html` (file:// o Live Server).
Si no hay backend de autenticación, se usa el primer `alumno` de `usuarios.json`;
también se puede inyectar (desarrollo/tests):

```html
<script>
  window.PORTAL_ALUMNO_INSCRIPCION_SESION = { rol: "alumno", nombre: "...", semestre: 5, grupo: "IS-5A", materias_aprobadas: [], kardex: [] };
  window.PORTAL_ALUMNO_INSCRIPCION_DATOS  = { usuarios: [...], materias: [...], horarios_generados: { ciclo_activo: "impar", asignaciones: [...] } };
</script>
```

## Acceso por rol

Sólo se renderiza para usuario **autenticado con rol `alumno`**.
El backend reutiliza `AUTH.obtener_sesion`; las rutas de datos exigen rol `alumno`
(`401` sin sesión, `403` rol incorrecto). La vista `/portal-alumno-inscripcion`
redirige a `/` (sin sesión) o al portal del propio rol, igual que el patrón existente.

## Rutas nuevas (todas aditivas; ninguna existente se altera)

| Ruta | Método | Descripción |
|---|---|---|
| `/portal-alumno-inscripcion` | GET | Sirve la vista (rol `alumno`). |
| `/portal-alumno-inscripcion/<archivo>` | GET | Assets del módulo. |
| `/portal_alumno_inscripcion.css` · `/portal_alumno_inscripcion.js` · `/servicio_inscripcion.js` | GET | Assets (rutas relativas de la página). |
| `/api/alumno/inscripcion/datos` | GET | **Solo lectura**: `usuarios` (sin credenciales) + `materias` + `horarios_generados` + `usuario` + `ciclo_activo`. |
| `/api/alumno/inscripcion/materias` | GET | `materias.json` (solo lectura). |
| `/api/alumno/inscripcion/usuarios` | GET | `usuarios.json` sin `contrasena*`/`salt`. |
| `/api/alumno/inscripcion/horarios` | GET | `horarios_generados.json` (solo lectura). |
| `/api/alumno/inscripcion/armar-automatico` | POST | `{materias\|materias_obligatorias, ciclo, grupo}` → mejor combinación de **grupos oficiales** sin empalmes ni horas muertas. **Reutiliza el motor Prolog existente** (`generar_horario/1` + `_generacion_lock`) + respaldo Python; `motor`, `prolog_utilizado`. |
| `/api/alumno/inscripcion/confirmar` | POST | Guarda la carga académica. **No toca las fuentes**; escribe `inscripciones_guardadas.json` (archivo nuevo del módulo) + siempre `localStorage`. |

## Funcionalidad

1. **Encabezado del alumno**: nombre, matrícula (`matricula`/`id`/`usuario`), semestre actual, grupo,
   **ciclo escolar activo** (`Impar`/`Par`, de `horarios_generados.ciclo_activo`).
2. **Catálogo (estados visuales)**:
   - **Habilitadas** (verde, 🔓): materias de su semestre actual **+** adeudadas de semestres
     anteriores que coincidan con el ciclo activo **+** oferta abierta por otras áreas.
   - **Bloqueadas** (gris, 🔒, `aria-disabled`, no seleccionable): materias de su semestre cuyo
     prerrequisito en la cadena no aparece como aprobado en `usuarios.json`; etiqueta/tooltip
     *"Requiere aprobar X"* (`materias_aprobadas` + `kardex` aprobadas, excluye reprobadas/adeudadas).
3. **Modalidad** (tabs `.tabs`/`.tab-btn`):
   - **Armado Automático**: botón principal **"Armar mi mejor horario"** → invoca el **motor Prolog
     existente** (o envía las materias habilitadas obligatorias al motor de inferencia); renderiza
     la mejor combinación de grupos oficiales **sin empalmes ni horas muertas**. Respaldo local.
   - **Elección Manual**: `<details>` por materia; selección de grupo oficial y días/horas;
     **validación en tiempo real**; **impide/alerta** cruces; **advierte antes de confirmar**
     si deja materias obligatorias desbloqueadas sin inscribir.
4. **Vista previa semanal + confirmación**: cuadrícula **Lunes–Sábado por bloques de hora**
   (`.tabla-horario`/`.clase`); se actualiza con ambos modos; **"Confirmar Inscripción"**
   (`btn-success`) guarda la carga; conflictos marcados; resumen de empalmes/horas muertas.
5. **Responsive**: CSS grid + `@media (max-width: 768px)`, consistente con el proyecto.

## Detalles de lógica (reutiliza la estructura existente)

- Ciclo: `materia.ciclo` explícito o paridad de `semestre` (impar→Impar, par→Par); activo =
  `horarios_generados.ciclo_activo`.
- Prerrequisito: `prerrequisito`/`prerequisitos` (string | lista | objeto | null); **cadena recursiva**;
  aprobada si aparece (nombre/clave/código normalizado) en `materias_aprobadas` o `kardex` con
  calificación ≥ 6 / `AC`/`AP`, y no en `materias_reprobadas`/`materias_adeudadas`.
- Grupos oficiales: `horarios_generados.asignaciones`, agrupadas por `materia` + `grupo`;
  `salon`/`aula`; `dia` normalizado; horas `hora_inicio`/`hora_fin` o `bloque`.
- **Empalme**: mismo día + solape `[ini,fin)`.
- **Horas muertas**: minutos de hueco entre clases del mismo día.
- **Armado automático**: backtracking MRV sobre secciones oficiales por materia; restricción dura
  no-empalme; puntúa cobertura + mínimas horas muertas + mínimos días; `obligatorias_pendientes`.
