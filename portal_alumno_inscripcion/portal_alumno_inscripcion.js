/* =====================================================================
 * Portal del Alumno (Inscripción Inteligente)
 * portal_alumno_inscripcion.js — Componente de vista (vanilla JS, aislado)
 *
 * NO depende de app.js ni modifica ninguna pantalla existente. Lee y cruza
 * (SOLO LECTURA) usuarios.json + materias.json + horarios_generados.json,
 * reutiliza la sesión existente (GET /api/session) y la misma línea gráfica
 * (clases del proyecto: panel, btn, materia-card, tabla-horario, estado...).
 *
 * Secciones:
 *   1. Encabezado del alumno (nombre/matrícula, semestre, ciclo activo)
 *   2. Panel de catálogo: Habilitadas (verde) / Bloqueadas (gris + candado)
 *   3. Selector de modalidad: Armado Automático / Elección Manual
 *      - A: "Armar mi mejor horario" -> motor de inferencia Prolog existente
 *           (POST /api/alumno/inscripcion/armar-automatico, con respaldo local)
 *      - B: selección manual de grupos/días + validación en tiempo real
 *   4. Vista previa semanal (Lunes–Sábado por bloques) + "Confirmar Inscripción"
 * ===================================================================== */
(function () {
  "use strict";

  var S = window.PAIServicio;
  var API_BASE = (window.PORTAL_ALUMNO_INSCRIPCION_API_BASE || "http://127.0.0.1:5000").replace(/\/+$/, "");
  var API_TIMEOUT_MS = 15000;
  var STORAGE_KEY = "portal_alumno_inscripcion";

  /* ---------------- Estado del componente ---------------- */
  var estado = {
    sesion: null,            // usuario autenticado (rol 'alumno')
    usuario: null,           // perfil completo del alumno
    usuarios: [],            // contenido de usuarios.json (solo lectura)
    materias: [],            // catálogo materias.json .materias
    asignaciones: [],        // horarios_generados.json .asignaciones (grupos oficiales)
    ciclo_activo: "impar",   // horarios_generados.json .ciclo_activo
    catalogo: null,          // {ciclo_activo, semestre_actual, habilitadas, bloqueadas}
    modalidad: "automatica", // 'automatica' | 'manual'
    clasesSeleccionadas: [], // clases elegidas (auto o manual)
    seleccionManual: {},     // key clase -> true
    origenSeleccion: null,   // 'automatico' | 'manual'
    obligatoriasPendientes: [],
    empalmes: [],
    avisoManual: [],
    inscripcionConfirmada: null,
    cargando: true,
    error: null
  };

  /* ---------------- Helpers DOM ---------------- */
  function $(id) { return document.getElementById(id); }
  function esc(t) {
    return S.str(t).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function capitalizar(t) { return S.capitalizar(t); }

  /* ---------------- Red (con timeout + token, igual que app.js) ---------------- */
  function esBackend() {
    var puerto = String(window.location.port || (window.location.protocol === "https:" ? "443" : "80"));
    return ["127.0.0.1", "localhost"].includes(window.location.hostname) && puerto === "5000";
  }
  function tokenSesion() {
    try { return window.sessionStorage.getItem("sid") || ""; } catch (_) { return ""; }
  }
  function apiUrl(ruta) {
    // Cuando la página se sirve desde Flask (mismo origen) usamos ruta relativa.
    if (esBackend()) return ruta;
    return API_BASE + ruta;
  }
  async function fetchConTimeout(url, opciones) {
    opciones = opciones || {};
    var controller = new AbortController();
    var t = setTimeout(function () { controller.abort(); }, API_TIMEOUT_MS);
    var headers = Object.assign({}, opciones.headers || {});
    var token = tokenSesion();
    if (token && !esBackend()) headers["Authorization"] = "Bearer " + token;
    try {
      var resp = await fetch(url, Object.assign({}, opciones, { headers: headers, credentials: "include", signal: controller.signal }));
      return resp;
    } finally { clearTimeout(t); }
  }
  async function llamadaApi(ruta, opciones) {
    var resp = await fetchConTimeout(apiUrl(ruta), opciones);
    var datos = {};
    try { datos = await resp.json(); } catch (_) { datos = {}; }
    if (!resp.ok) {
      var err = new Error(datos.error || ("HTTP " + resp.status));
      err.estado = resp.status;
      throw err;
    }
    return datos;
  }

  /* Carga un JSON de solo lectura probando varias rutas + fallback inyectado. */
  async function cargarJson(nombreArchivo, rutasCandidatas, claveFallback) {
    // 1) datos inyectados manualmente (sin backend)
    var inyectado = window.PORTAL_ALUMNO_INSCRIPCION_DATOS;
    if (inyectado && claveFallback && inyectado[claveFallback] != null) return inyectado[claveFallback];
    var candidatas = rutasCandidatas || [];
    for (var i = 0; i < candidatas.length; i++) {
      try {
        var resp = await fetchConTimeout(candidatas[i], {});
        if (resp.ok) return await resp.json();
      } catch (_) { /* siguiente candidata */ }
    }
    return null;
  }

  /* ---------------- Carga de datos (solo lectura) ---------------- */
  async function cargarSesion() {
    // Inyección manual para modo sin backend (desarrollo/tests). NO se usa para saltar roles en Flask.
    if (window.PORTAL_ALUMNO_INSCRIPCION_SESION) return window.PORTAL_ALUMNO_INSCRIPCION_SESION;
    try {
      var datos = await llamadaApi("/api/session", {});
      return datos && datos.autenticado ? datos.usuario : null;
    } catch (_) { return null; }
  }

  async function cargarDatosFuentes() {
    // 1) Endpoint aislado de solo lectura (módulo aditivo), si está registrado.
    try {
      var combo = await llamadaApi("/api/alumno/inscripcion/datos", {});
      if (combo && (combo.materias || combo.horarios_generados || combo.usuarios)) {
        return {
          usuarios: combo.usuarios || [],
          materias: (combo.materias && (combo.materias.materias || combo.materias)) || [],
          horarios_generados: combo.horarios_generados || {},
          usuario_sesion: combo.usuario || null
        };
      }
    } catch (_) { /* endpoint no disponible: caemos a los JSON existentes */ }

    // 2) Leer los JSON existentes directamente (SOLO LECTURA), con múltiples rutas.
    var base = esBackend() ? "" : API_BASE;
    var raiz = window.location.protocol === "file:" ? "../" : "";
    var padre = "../";
    var resultados = await Promise.all([
      cargarJson("usuarios.json", [
        base + "/api/alumno/inscripcion/usuarios", base + "/usuarios.json",
        raiz + "usuarios.json", padre + "usuarios.json", "usuarios.json"
      ], "usuarios"),
      cargarJson("materias.json", [
        base + "/api/alumno/inscripcion/materias", base + "/materias.json",
        raiz + "materias.json", padre + "materias.json", "materias.json"
      ], "materias"),
      cargarJson("horarios_generados.json", [
        base + "/api/alumno/inscripcion/horarios", base + "/horarios_generados.json",
        base + "/api/horario", raiz + "horarios_generados.json", padre + "horarios_generados.json", "horarios_generados.json"
      ], "horarios_generados")
    ]);
    var usuariosJson = resultados[0];
    var materiasJson = resultados[1];
    var horariosJson = resultados[2];

    var usuarios = usuariosJson && Array.isArray(usuariosJson.usuarios) ? usuariosJson.usuarios
      : (Array.isArray(usuariosJson) ? usuariosJson : []);
    var materias = materiasJson && Array.isArray(materiasJson.materias) ? materiasJson.materias
      : (Array.isArray(materiasJson) ? materiasJson : []);
    return { usuarios: usuarios, materias: materias, horarios_generados: horariosJson || {} };
  }

  /* Combina perfil de sesión con el registro completo de usuarios.json (solo lectura). */
  function resolverUsuario(sesion, usuarios) {
    var base = Object.assign({}, sesion || {});
    var id = S.str(base.id || base.usuario || "");
    var nombreUsuario = S.str(base.usuario || "");
    var registro = (usuarios || []).find(function (u) {
      return (id && S.str(u.id) === id) || (nombreUsuario && S.normalizar(u.usuario) === S.normalizar(nombreUsuario));
    });
    if (registro) base = Object.assign({}, registro, base); // la sesión tiene prioridad
    return base;
  }

  /* ---------------- Inicialización ---------------- */
  async function iniciar() {
    render();
    try {
      var sesion = await cargarSesion();
      var fuentes = await cargarDatosFuentes();

      estado.sesion = sesion;
      estado.usuarios = fuentes.usuarios;
      estado.materias = fuentes.materias;

      var hg = S.normalizarHorarioGenerado(fuentes.horarios_generados);
      // /api/horario devuelve {asignaciones, usuario} si caímos a esa fuente.
      if (!hg.asignaciones.length && fuentes.horarios_generados && Array.isArray(fuentes.horarios_generados.asignaciones)) {
        hg.asignaciones = fuentes.horarios_generados.asignaciones;
      }
      estado.asignaciones = hg.asignaciones;
      estado.ciclo_activo = S.normalizarCiclo(hg.ciclo_activo || estado.ciclo_activo);

      var sesionUsuario = sesion || fuentes.usuario_sesion || null;
      // Inyección manual de sesión (modo sin backend / tests): tiene prioridad.
      if (window.PORTAL_ALUMNO_INSCRIPCION_SESION) sesionUsuario = window.PORTAL_ALUMNO_INSCRIPCION_SESION;
      estado.usuario = resolverUsuario(sesionUsuario, estado.usuarios);
      // Standalone sin backend de autenticación: tomar el primer alumno de usuarios.json.
      if (!estado.sesion && !window.PORTAL_ALUMNO_INSCRIPCION_SESION && !esBackend() && !S.normalizar(estado.usuario.rol || "")) {
        var primerAlumno = (estado.usuarios || []).find(function (u) { return S.normalizar(u.rol || u.role || "") === S.ROL_ALUMNO; });
        if (primerAlumno) estado.usuario = Object.assign({}, primerAlumno);
      }

      reconstruirCatalogo();
      estado.cargando = false;
      estado.error = null;
      restaurarInscripcionGuardada();
      render();
    } catch (err) {
      estado.cargando = false;
      estado.error = err && err.message ? err.message : "No se pudieron cargar los datos.";
      render();
    }
  }

  function reconstruirCatalogo() {
    var ofertadas = S.materiasOfertadas(estado.asignaciones);
    estado.catalogo = S.construirCatalogo(estado.usuario, estado.materias, estado.ciclo_activo, ofertadas);
  }

  /* ---------------- Rol / acceso ---------------- */
  function rolActual() {
    var u = estado.usuario || estado.sesion || {};
    return S.normalizar(u.rol || u.role || "");
  }
  function esAlumno() { return rolActual() === S.ROL_ALUMNO; }

  /* ---------------- Catálogo ---------------- */
  function materiaCardHtml(m, habilitada) {
    var clave = m.clave || m.codigo || "";
    var fuenteTxt = m.fuente === "semestre_actual" ? "Semestre actual"
      : (m.fuente === "materia_adeudada" ? "Adeudada de semestre anterior"
        : (m.fuente === "oferta_abierta" ? "Oferta abierta" : ""));
    var sem = m.semestre != null ? (m.semestre + "°") : "";
    var ciclo = m.ciclo ? S.etiquetaCiclo(m.ciclo) : "";
    var preqs = (m.prerrequisitos || []).map(capitalizar).join(", ");
    var chipFuente = fuenteTxt ? '<span class="chip-semestre">' + esc(fuenteTxt) + '</span>' : "";
    var chipSem = sem ? '<span class="chip-semestre">' + esc(sem) + (ciclo ? " · " + esc(ciclo) : "") + '</span>' : "";

    if (habilitada) {
      var avisoOferta = m.aviso_oferta ? '<span class="materia-ayuda texto-suave" role="note">⚠ ' + esc(m.aviso_oferta) + '</span>' : "";
      return (
        '<article class="materia-card materia-habilitada materia-asignada" role="listitem" data-materia="' + esc(S.normalizar(m.nombre)) + '">' +
          '<div class="materia-info">' +
            '<span class="materia-codigo">' + esc(clave || "—") + '</span>' +
            '<span class="materia-nombre">' + esc(m.nombre) + '</span>' +
            '<span class="materia-meta">' + chipSem + chipFuente + '</span>' +
            (preqs ? '<span class="materia-ayuda texto-suave">Prerrequisito: ' + esc(preqs) + '</span>' : "") +
            avisoOferta +
          '</div>' +
          '<div class="materia-estado-col"><span class="materia-estado estado-habilitada" title="Materia habilitada">🔓 Habilitada</span>' + (m.obligatoria ? '<span class="materia-estado estado-pendiente">Obligatoria</span>' : '') + '</div>' +
        '</article>'
      );
    }
    // BLOQUEADA
    var faltan = (m.faltantes || []).map(capitalizar);
    var mensaje = faltan.length ? ("Requiere aprobar " + faltan.join(" y ")) : "Prerrequisito no aprobado";
    return (
      '<article class="materia-card materia-bloqueada" role="listitem" aria-disabled="true" data-materia="' + esc(S.normalizar(m.nombre)) + '" title="' + esc(mensaje) + '">' +
        '<div class="materia-info">' +
          '<span class="materia-codigo">' + esc(clave || "—") + '</span>' +
          '<span class="materia-nombre">' + esc(m.nombre) + '</span>' +
          '<span class="materia-meta">' + chipSem + chipFuente + '</span>' +
          '<span class="materia-ayuda materia-ayuda-bloqueada" role="note">🔒 ' + esc(mensaje) + '</span>' +
          (preqs ? '<span class="materia-ayuda texto-suave">Prerrequisito en cadena: ' + esc(preqs) + '</span>' : "") +
        '</div>' +
        '<div class="materia-estado-col"><span class="materia-estado estado-bloqueada" title="' + esc(mensaje) + '">🔒 Bloqueada</span></div>' +
      '</article>'
    );
  }

  /* ---------------- Modalidad manual ---------------- */
  function seccionesParaMateria(nombre) { return S.seccionesOficiales(estado.asignaciones, nombre); }

  function clasesDeMateriaOficial(nombre) {
    return estado.asignaciones.map(S.normalizarClase).filter(function (c) {
      return S.normalizar(c.materia) === S.normalizar(nombre) && c.dia !== "domingo";
    });
  }

  function manualMateriaHtml(m) {
    var secciones = seccionesParaMateria(m.nombre);
    var idBase = "man-" + S.normalizar(m.nombre).replace(/[^a-z0-9]+/g, "-");
    var cuerpo;
    if (secciones.length === 0) {
      cuerpo = '<p class="texto-suave">Sin grupo oficial disponible en el horario publicado para esta materia.</p>';
    } else {
      cuerpo = secciones.map(function (sec, si) {
        var clasesHtml = sec.clases.map(function (c) {
          var key = S.claseKey(c);
          var checked = estado.seleccionManual[key] ? "checked" : "";
          var conflicto = tieneConflictoConSeleccion(key, c);
          var hora = (c.hora_inicio && c.hora_fin) ? (c.hora_inicio + "–" + c.hora_fin) : (c.bloque || "");
          return (
            '<label class="checkbox-item clase-check' + (conflicto ? " clase-conflicto" : "") + '" data-clase-key="' + esc(key) + '"' + (conflicto ? ' aria-invalid="true"' : '') + '>' +
              '<input type="checkbox" class="chk-clase" value="' + esc(key) + '" ' + checked + ' ' +
                'data-materia="' + esc(m.nombre) + '" data-grupo="' + esc(c.grupo) + '" data-dia="' + esc(c.dia) + '"> ' +
              '<span><strong>' + esc(S.nombreDia(c.dia)) + '</strong> ' + esc(hora) +
                (c.salon ? ' · ' + esc(c.salon) : "") + (c.maestro ? ' · ' + esc(c.maestro) : "") + '</span>' +
              (conflicto ? ' <span class="error-msg" role="alert">Cruce de horario</span>' : "") +
            '</label>'
          );
        }).join("");
        return (
          '<div class="seccion-oficial" data-seccion="' + si + '">' +
            '<div class="seccion-header"><strong>Grupo ' + esc(sec.grupo) + '</strong>' +
            '<span class="texto-suave">' + sec.clases.length + ' sesión(es)</span></div>' +
            '<div class="seccion-clases">' + clasesHtml + '</div>' +
          '</div>'
        );
      }).join("");
    }
    return (
      '<details class="materia-manual" data-materia="' + esc(S.normalizar(m.nombre)) + '">' +
        '<summary>' +
          '<span class="materia-nombre">' + esc(m.nombre) + '</span> ' +
          (m.clave ? '<span class="materia-codigo">' + esc(m.clave) + '</span>' : "") +
          (m.obligatoria ? '<span class="materia-estado estado-pendiente">Obligatoria</span>' : '<span class="materia-estado estado-asignado">Opcional</span>') +
          '<span class="materia-estado estado-habilitada">🔓</span>' +
        '</summary>' +
        '<div class="materia-manual-body" id="' + idBase + '">' + cuerpo + '</div>' +
      '</details>'
    );
  }

  function tieneConflictoConSeleccion(key, clase) {
    var otras = clasesSeleccionadasActuales().filter(function (c) { return S.claseKey(c) !== key; });
    return S.conflictosCon(otras, [clase]).length > 0;
  }

  function clasesSeleccionadasActuales() {
    if (estado.modalidad === "manual") {
      return Object.keys(estado.seleccionManual)
        .filter(function (k) { return estado.seleccionManual[k]; })
        .map(claseDesdeKey)
        .filter(Boolean);
    }
    return estado.clasesSeleccionadas;
  }

  /* Reconstruye la clase a partir de su key buscándola en las clases oficiales. */
  function claseDesdeKey(key) {
    var todas = estado.asignaciones.map(S.normalizarClase);
    for (var i = 0; i < todas.length; i++) {
      if (S.claseKey(todas[i]) === key) return todas[i];
    }
    // fallback: no encontrada (no debería ocurrir); reconstruir mínima desde key
    return null;
  }

  /* ---------------- Retícula semanal ---------------- */
  function construirReticula(clases) {
    var dias = S.DIAS_SEMANA.slice();
    var bloques = S.BLOQUES.slice();
    // Ampliar bloques si los datos traen horas fuera de rango.
    clases.forEach(function (c) {
      var n = S.normalizarClase(c);
      if (n.ini == null) return;
      var hIni = Math.floor(n.ini / 60);
      var hFin = Math.ceil((n.fin == null ? n.ini + 60 : n.fin) / 60);
      for (var h = hIni; h < hFin; h++) {
        var etiqueta = (h < 10 ? "0" + h : "" + h) + "-" + ((h + 1) < 10 ? "0" + (h + 1) : "" + (h + 1));
        if (!bloques.some(function (b) { return b.etiqueta === etiqueta; })) bloques.push({ etiqueta: etiqueta, ini: h, fin: h + 1 });
      }
    });
    bloques.sort(function (a, b) { return a.ini - b.ini; });

    // celdas por dia+bloque; marca conflictos
    var conflictosKeys = {};
    S.detectarEmpalmes(clases).forEach(function (par) {
      conflictosKeys[S.claseKey(par.a)] = true;
      conflictosKeys[S.claseKey(par.b)] = true;
    });

    function etiquetaBloque(n) {
      if (n.ini == null) return null;
      var hIni = Math.floor(n.ini / 60);
      return (hIni < 10 ? "0" + hIni : "" + hIni) + "-" + ((hIni + 1) < 10 ? "0" + (hIni + 1) : "" + (hIni + 1));
    }

    var porCelda = {}; // dia|bloque -> [clases]
    clases.map(S.normalizarClase).forEach(function (c) {
      if (!dias.includes(c.dia)) return;
      // una clase puede abarcar varios bloques
      var hIni = c.ini == null ? null : Math.floor(c.ini / 60);
      var hFin = c.fin == null ? (hIni == null ? null : hIni + 1) : Math.ceil(c.fin / 60);
      if (hIni == null) {
        var bl = c.bloque || "";
        var k0 = c.dia + "|" + bl;
        (porCelda[k0] = porCelda[k0] || []).push(c);
        return;
      }
      for (var h = hIni; h < hFin; h++) {
        var etiqueta = (h < 10 ? "0" + h : "" + h) + "-" + ((h + 1) < 10 ? "0" + (h + 1) : "" + (h + 1));
        var k = c.dia + "|" + etiqueta;
        (porCelda[k] = porCelda[k] || []).push(c);
      }
    });

    var conflictoClase = function (c) { return conflictosKeys[S.claseKey(c)]; };

    var html = '<table class="tabla-reticula"><thead><tr><th scope="col">Hora \\ Día</th>' +
      dias.map(function (d) { return '<th scope="col">' + esc(S.nombreDia(d)) + '</th>'; }).join("") +
      '</tr></thead><tbody>';

    bloques.forEach(function (b) {
      html += '<tr><th scope="row">' + esc(b.etiqueta) + '</th>';
      dias.forEach(function (d) {
        var celdas = porCelda[d + "|" + b.etiqueta] || [];
        if (celdas.length > 0) {
          // evitar duplicar la misma clase en varios bloques si solo queremos mostrar en el inicial... mostramos en cada bloque que ocupa
          var inner = celdas.map(function (c) {
            return '<div class="clase' + (conflictoClase(c) ? " clase-conflicto" : "") + '" title="' + esc(S.describirClase(c)) + '">' +
              '<strong>' + esc(capitalizar(c.materia)) + '</strong>' +
              (c.grupo ? '<small>' + esc(c.grupo) + '</small>' : "") +
              (c.salon ? '<small>' + esc(c.salon) + '</small>' : "") +
              (c.maestro ? '<small>' + esc(capitalizar(c.maestro)) + '</small>' : "") +
              '</div>';
          }).join("");
          html += '<td>' + inner + '</td>';
        } else {
          html += '<td class="empty">-</td>';
        }
      });
      html += '</tr>';
    });
    html += '</tbody></table>';
    return html;
  }

  /* ---------------- Encabezado ---------------- */
  function encabezadoHtml() {
    var u = estado.usuario || {};
    var nombre = u.nombre || u.usuario || "—";
    var matricula = u.matricula || u.id || u.usuario || "—";
    var sem = S.semestreUsuario(u);
    var grupo = u.grupo || "—";
    var ciclo = S.etiquetaCiclo(estado.ciclo_activo);
    return (
      '<div class="perfil-card encabezado-alumno">' +
        '<div class="encabezado-grid">' +
          '<div><p class="field-label">Alumno</p><p class="encabezado-nombre">' + esc(nombre) + '</p></div>' +
          '<div><p class="field-label">Matrícula</p><p>' + esc(matricula) + '</p></div>' +
          '<div><p class="field-label">Grupo</p><p>' + esc(grupo) + '</p></div>' +
          '<div><p class="field-label">Semestre actual</p><p>' + (sem != null ? esc(sem) + '°' : '—') + '</p></div>' +
          '<div><p class="field-label">Ciclo escolar activo</p><p><span class="badge badge-ciclo" data-ciclo="' + esc(estado.ciclo_activo) + '">' + esc(ciclo) + '</span></p></div>' +
        '</div>' +
      '</div>'
    );
  }

  /* ---------------- Resumen de validación ---------------- */
  function validacion() {
    var habilitadas = (estado.catalogo ? estado.catalogo.habilitadas : []);
    var obligatorias = habilitadas.filter(function (m) { return m.obligatoria; });
    var materiasConGrupo = S.materiasOfertadas(estado.asignaciones);
    var sel = clasesSeleccionadasActuales();
    return S.validarSeleccion(sel, obligatorias, materiasConGrupo);
  }

  /* ---------------- Render principal ---------------- */
  function render() {
    var root = $("portal-alumno-inscripcion");
    if (!root) return;

    // Estados: cargando / error / sin sesión / rol no alumno
    if (estado.cargando) {
      root.innerHTML = panelShell('<p class="estado cargando" role="status">Cargando tu información académica…</p>');
      return;
    }
    if (estado.error) {
      root.innerHTML = panelShell('<p class="estado error" role="alert">' + esc(estado.error) + '</p>' +
        '<p class="texto-suave">Verifica que el servidor esté activo y que los archivos usuarios.json, materias.json y horarios_generados.json sean válidos.</p>');
      return;
    }
    // Acceso: usuario autenticado (o inyectado) con rol "Alumno".
    var autenticado = !!estado.sesion || !!window.PORTAL_ALUMNO_INSCRIPCION_SESION;
    if (!autenticado && !esAlumno()) {
      root.innerHTML = panelShell(
        '<h2>Portal del Alumno (Inscripción Inteligente)</h2>' +
        '<p class="texto-suave">Debes iniciar sesión con una cuenta de <strong>Alumno</strong> para acceder a esta sección.</p>' +
        '<div class="acciones-group"><a class="btn btn-primary" href="' + rutaLogin() + '">Iniciar sesión</a></div>');
      return;
    }
    if (!esAlumno()) {
      root.innerHTML = panelShell(
        '<h2>Portal del Alumno (Inscripción Inteligente)</h2>' +
        '<p class="texto-suave">Esta sección es exclusiva para el rol <strong>Alumno</strong>. Tu rol actual no tiene acceso.</p>' +
        '<div class="acciones-group"><a class="btn btn-secondary" href="' + rutaPortalPropio() + '">Volver a mi portal</a></div>');
      return;
    }

    var cat = estado.catalogo || { habilitadas: [], bloqueadas: [] };
    var val = validacion();

    var html = '';
    html += panelShell(
      '<div class="pai-encabezado">' +
        '<div><h2>Portal del Alumno (Inscripción Inteligente)</h2>' +
        '<p class="texto-suave">Inscripción inteligente de carga académica. Datos de solo lectura cruzados entre ' +
        '<code>usuarios.json</code>, <code>materias.json</code> y <code>horarios_generados.json</code>.</p></div>' +
        '<a class="btn btn-secondary btn-sm" href="' + rutaPortalPropio() + '">Volver al portal del alumno</a>' +
      '</div>' +
      encabezadoHtml(), "panel-encabezado"
    );

    // --- Panel de catálogo ---
    html += '<section class="panel" aria-labelledby="titulo-catalogo">' +
      '<div class="materias-header">' +
        '<h2 id="titulo-catalogo">Catálogo de materias</h2>' +
        '<span class="texto-suave">Ciclo activo: <strong>' + esc(S.etiquetaCiclo(estado.ciclo_activo)) + '</strong> · Semestre ' + (cat.semestre_actual != null ? esc(cat.semestre_actual) + '°' : '—') + '</span>' +
      '</div>' +
      '<p class="texto-suave">' +
        '<span class="materia-estado estado-habilitada">🔓 Habilitadas</span> ' + cat.habilitadas.length +
        ' · <span class="materia-estado estado-bloqueada">🔒 Bloqueadas</span> ' + cat.bloqueadas.length + '</p>' +
      '<div class="catalogo-columnas">' +
        '<div class="catalogo-col">' +
          '<h3 class="catalogo-titulo catalogo-titulo-hab">✔ Materias habilitadas</h3>' +
          '<div class="materias-grid" role="list">' +
            (cat.habilitadas.length ? cat.habilitadas.map(function (m) { return materiaCardHtml(m, true); }).join("") : '<p class="texto-suave">No hay materias habilitadas para el ciclo activo.</p>') +
          '</div>' +
        '</div>' +
        '<div class="catalogo-col">' +
          '<h3 class="catalogo-titulo catalogo-titulo-bloq">🔒 Materias bloqueadas</h3>' +
          '<div class="materias-grid" role="list">' +
            (cat.bloqueadas.length ? cat.bloqueadas.map(function (m) { return materiaCardHtml(m, false); }).join("") : '<p class="texto-suave">No hay materias bloqueadas.</p>') +
          '</div>' +
        '</div>' +
      '</div>' +
    '</section>';

    // --- Selector de modalidad ---
    var activaAuto = estado.modalidad === "automatica";
    html += '<section class="panel" aria-labelledby="titulo-modalidad">' +
      '<h2 id="titulo-modalidad">Modalidad de armado</h2>' +
      '<div class="tabs" role="tablist" aria-label="Modalidad de armado">' +
        '<button type="button" class="tab-btn' + (activaAuto ? " active" : "") + '" role="tab" aria-selected="' + activaAuto + '" data-modalidad="automatica" id="tab-automatica">Armado Automático</button>' +
        '<button type="button" class="tab-btn' + (!activaAuto ? " active" : "") + '" role="tab" aria-selected="' + !activaAuto + '" data-modalidad="manual" id="tab-manual">Elección Manual</button>' +
      '</div>' +

      // Opción A
      '<div class="tab-content' + (activaAuto ? " active" : "") + '" id="contenido-automatica" role="tabpanel" aria-labelledby="tab-automatica">' +
        '<p class="texto-suave">El motor de inferencia (Prolog existente) arma tu mejor horario con tus materias habilitadas obligatorias, sin empalmes ni horas muertas, usando únicamente grupos oficiales.</p>' +
        '<div class="acciones-group">' +
          '<button type="button" id="btn-armar-automatico" class="btn btn-primary btn-accion-principal">Armar mi mejor horario</button>' +
        '</div>' +
        '<p id="estado-automatico" class="estado" role="status" aria-live="polite"></p>' +
      '</div>' +

      // Opción B
      '<div class="tab-content' + (!activaAuto ? " active" : "") + '" id="contenido-manual" role="tabpanel" aria-labelledby="tab-manual">' +
        '<p class="texto-suave">Despliega cada materia y selecciona grupos y días. Validación en tiempo real contra cruces de horario.</p>' +
        '<div class="manual-lista">' +
          (cat.habilitadas.length ? cat.habilitadas.map(manualMateriaHtml).join("") : '<p class="texto-suave">No hay materias habilitadas.</p>') +
        '</div>' +
        '<div id="validacion-manual" class="panel panel-aviso" aria-live="polite"></div>' +
      '</div>' +
    '</section>';

    // --- Vista previa + confirmación ---
    var seleccionadas = clasesSeleccionadasActuales();
    html += '<section class="panel" aria-labelledby="titulo-previa">' +
      '<div class="materias-header">' +
        '<h2 id="titulo-previa">Vista previa de horario semanal</h2>' +
        '<span class="texto-suave">' + seleccionadas.length + ' sesión(es) · ' + countMaterias(seleccionadas) + ' materia(s)</span>' +
      '</div>' +
      renderResumenValidacion(val) +
      '<div class="tabla-horario">' + construirReticula(seleccionadas) + '</div>' +
      '<div class="acciones-group acciones-confirmar" style="margin-top:1.25rem;">' +
        '<button type="button" id="btn-confirmar-inscripcion" class="btn btn-success btn-accion-principal"' + (seleccionadas.length === 0 ? " disabled" : "") + '>Confirmar Inscripción</button>' +
      '</div>' +
      '<p id="estado-confirmacion" class="estado" role="status" aria-live="polite"></p>' +
      renderInscripcionGuardada() +
    '</section>';

    root.innerHTML = html;
    cablearEventos();
    renderValidacionManual();
    restaurarEstadoConfirmacion();
  }

  function panelShell(contenido, extraClass) {
    return '<section class="panel ' + (extraClass || "") + '">' + contenido + '</section>';
  }

  function rutaLogin() { return esBackend() ? "/" : "../index.html#/login"; }
  function rutaPortalPropio() {
    if (rolActual() && rolActual() !== S.ROL_ALUMNO) {
      var mapa = { jefe: "/jefe", maestro: "/maestro", alumno: "/alumno" };
      var r = mapa[rolActual()] || "/" + rolActual();
      return esBackend() ? r : ("../index.html#" + r);
    }
    return esBackend() ? "/alumno" : "../index.html#/alumno";
  }
  // (standalone sin Flask: el rol se toma del registro del alumno en usuarios.json)

  function countMaterias(clases) {
    var set = {};
    clases.forEach(function (c) { set[S.normalizar(S.normalizarClase(c).materia)] = true; });
    return Object.keys(set).length;
  }

  function renderResumenValidacion(val) {
    var partes = [];
    if (val.empalmes.length > 0) {
      partes.push('<div class="estado error" role="alert"><strong>⚠ Empalmes detectados (' + val.empalmes.length + '):</strong><ul>' +
        val.empalmes.slice(0, 5).map(function (e) { return '<li>' + esc(e.mensaje) + '</li>'; }).join("") +
        (val.empalmes.length > 5 ? '<li>…</li>' : "") + '</ul></div>');
    } else {
      partes.push('<div class="estado exito">✓ Sin empalmes de horario.</div>');
    }
    var hm = val.horas_muertas || { total_minutos: 0 };
    if (hm.total_minutos > 0) {
      partes.push('<div class="estado" style="color:var(--color-warning)">ℹ ' + hm.total_minutos + ' min de horas muertas entre clases (' + hm.total_horas + ' h).</div>');
    } else {
      partes.push('<div class="estado exito">✓ Sin horas muertas.</div>');
    }
    if (val.obligatorias_pendientes.length > 0) {
      partes.push('<div class="estado" style="color:var(--color-warning)"><strong>Materias obligatorias sin inscribir:</strong> ' + esc(val.obligatorias_pendientes.join(", ")) + '</div>');
    }
    return partes.join("");
  }

  function renderValidacionManual() {
    var cont = $("validacion-manual");
    if (!cont) return;
    if (estado.modalidad !== "manual") { cont.innerHTML = ""; return; }
    var val = validacion();
    cont.innerHTML = renderResumenValidacion(val);
  }

  function renderInscripcionGuardada() {
    if (!estado.inscripcionConfirmada) return "";
    var c = estado.inscripcionConfirmada;
    return '<div class="resumen"><strong>✓ Inscripción confirmada</strong> (' + esc(c.guardado_en || "") + '). ' +
      (c.total_clases || 0) + ' sesión(es), ' + (c.materias || []).length + ' materia(s): ' + esc((c.materias || []).join(", ")) + '</div>';
  }

  function restaurarEstadoConfirmacion() {
    var el = $("estado-confirmacion");
    // se conserva el mensaje generado tras confirmar dentro de estadoConfirmadoMensaje
    if (el && estado._mensajeConfirmacion) { el.textContent = estado._mensajeConfirmacion; el.className = "estado exito"; }
  }

  /* ---------------- Eventos ---------------- */
  function cablearEventos() {
    var root = $("portal-alumno-inscripcion");

    // Tabs
    root.querySelectorAll("[data-modalidad]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        estado.modalidad = btn.dataset.modalidad;
        render();
      });
    });

    // Armado automático
    var btnAuto = $("btn-armar-automatico");
    if (btnAuto) btnAuto.addEventListener("click", armarAutomatico);

    // Selección manual
    root.querySelectorAll(".chk-clase").forEach(function (chk) {
      chk.addEventListener("change", function () {
        var key = chk.value;
        if (chk.checked) estado.seleccionManual[key] = true;
        else delete estado.seleccionManual[key];
        estado.origenSeleccion = "manual";
        estado.inscripcionConfirmada = null;
        render();
      });
    });

    // Confirmar
    var btnConf = $("btn-confirmar-inscripcion");
    if (btnConf) btnConf.addEventListener("click", confirmarInscripcion);
  }

  /* ---------------- Opción A: Armado automático ---------------- */
  async function armarAutomatico() {
    var btn = $("btn-armar-automatico");
    var estadoEl = $("estado-automatico");
    var cat = estado.catalogo || { habilitadas: [] };
    var obligatorias = cat.habilitadas.filter(function (m) { return m.obligatoria; });
    var pool = S.construirPoolObligatorias(cat.habilitadas, estado.asignaciones, true);
    // si no hay obligatorias con oferta, usar todas las habilitadas con oferta
    if (pool.length === 0) pool = S.construirPoolObligatorias(cat.habilitadas, estado.asignaciones, false);

    if (btn) { btn.disabled = true; btn.textContent = "Armando…"; }
    if (estadoEl) { estadoEl.textContent = "Consultando el motor de inferencia (Prolog)…"; estadoEl.className = "estado cargando"; }

    try {
      var resultado = await invocarMotorProlog(obligatorias, pool);
      estado.clasesSeleccionadas = (resultado.clases || []).map(S.normalizarClase);
      estado.seleccionManual = {};
      estado.origenSeleccion = "automatico";
      estado.inscripcionConfirmada = null;
      estado._mensajeConfirmacion = null;

      render();
      var est = $("estado-automatico");
      if (est) {
        var pend = resultado.obligatorias_pendientes || [];
        var hm = resultado.horas_muertas || { total_minutos: 0 };
        var msg = (resultado.motor ? "Motor: " + resultado.motor + ". " : "") +
          "Horario armado con " + (resultado.clases || []).length + " sesión(es). " +
          (pend.length ? "Obligatorias sin colocar: " + pend.join(", ") + "." : "Todas las obligatorias inscritas.") +
          (resultado.empalmes && resultado.empalmes.length ? " ¡Atención: hay empalmes!" : " Sin empalmes.") +
          (hm.total_minutos === 0 ? " Sin horas muertas." : " Horas muertas: " + hm.total_minutos + " min.");
        est.textContent = msg;
        est.className = "estado " + (pend.length || (resultado.empalmes && resultado.empalmes.length) ? "error" : "exito");
      }
    } catch (err) {
      render();
      var est2 = $("estado-automatico");
      if (est2) { est2.textContent = "No se pudo armar el horario: " + (err.message || err); est2.className = "estado error"; }
    } finally {
      var btn2 = $("btn-armar-automatico");
      if (btn2) { btn2.disabled = false; btn2.textContent = "Armar mi mejor horario"; }
    }
  }

  /* Invoca el motor de inferencia existente; respaldo local garantizado. */
  async function invocarMotorProlog(obligatorias, pool) {
    var nombres = obligatorias.map(function (m) { return m.nombre; });

    // 1) Servicio aislado que reutiliza el motor Prolog existente del proyecto.
    try {
      var resp = await llamadaApi("/api/alumno/inscripcion/armar-automatico", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          materias: nombres,
          materias_obligatorias: nombres,
          ciclo: estado.ciclo_activo,
          grupo: (estado.usuario && estado.usuario.grupo) || null
        })
      });
      if (resp && Array.isArray(resp.clases) && resp.clases.length) return normalizarResultadoMotor(resp, pool);
      if (resp && Array.isArray(resp.asignaciones) && resp.asignaciones.length) {
        return normalizarResultadoMotor(Object.assign({}, resp, { clases: resp.asignaciones }), pool);
      }
      // si responde vacío, caemos al local
    } catch (_) { /* servicio no disponible -> local */ }

    // 2) Servicio Prolog existente del proyecto (POST /api/jefe/generar), si la sesión lo permite.
    try {
      var asignacionesPayload = construirAsignacionesProlog(pool);
      if (asignacionesPayload.length) {
        var resp2 = await llamadaApi("/api/jefe/generar", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ciclo: estado.ciclo_activo, asignaciones: asignacionesPayload })
        });
        var clases2 = (resp2.asignaciones || []).map(S.normalizarClase).filter(function (c) {
          return nombres.some(function (n) { return S.normalizar(n) === S.normalizar(c.materia); });
        });
        if (clases2.length) {
          var pend2 = nombres.filter(function (n) { return !clases2.some(function (c) { return S.normalizar(c.materia) === S.normalizar(n); }); });
          return {
            motor: "prolog (POST /api/jefe/generar)",
            clases: clases2,
            seleccion: [],
            obligatorias_pendientes: pend2,
            empalmes: S.detectarEmpalmes(clases2),
            horas_muertas: S.calcularHorasMuertas(clases2)
          };
        }
      }
    } catch (_) { /* rol insuficiente / no disponible -> local */ }

    // 3) Motor local equivalente (backtracking sin empalmes + mínimas horas muertas).
    var local = S.armarAutomatico(pool);
    return Object.assign({ motor: "local" }, local);
  }

  function normalizarResultadoMotor(resp, pool) {
    var clases = (resp.clases || resp.asignaciones || []).map(S.normalizarClase);
    var empalmes = resp.empalmes || S.detectarEmpalmes(clases);
    var hm = resp.horas_muertas || S.calcularHorasMuertas(clases);
    return {
      motor: resp.motor || resp.motor_inferencia || "prolog",
      clases: clases,
      seleccion: resp.seleccion || [],
      obligatorias_pendientes: resp.obligatorias_pendientes || resp.materias_pendientes || [],
      empalmes: empalmes,
      horas_muertas: hm
    };
  }

  /* Construye payload para el endpoint Prolog existente a partir del pool oficial. */
  function construirAsignacionesProlog(pool) {
    var asignaciones = [];
    var vistos = {};
    pool.forEach(function (m) {
      m.secciones.forEach(function (sec) {
        var clave = S.normalizar(m.materia) + "||" + S.normalizar(sec.grupo);
        if (vistos[clave]) return;
        vistos[clave] = true;
        var maestro = (sec.clases[0] && sec.clases[0].maestro) || "";
        if (!maestro) return;
        asignaciones.push({ grupo: sec.grupo, materia: m.materia, maestro: maestro, horas_semana: 4, alumnos: 30 });
      });
    });
    return asignaciones;
  }

  /* ---------------- Confirmar inscripción ---------------- */
  function confirmarInscripcion() {
    var el = $("estado-confirmacion");
    var seleccionadas = clasesSeleccionadasActuales();
    var val = validacion();

    if (seleccionadas.length === 0) {
      if (el) { el.textContent = "No hay materias seleccionadas para inscribir."; el.className = "estado error"; }
      return;
    }

    // 1) Nunca permitir empalmes.
    if (val.empalmes.length > 0) {
      if (el) {
        el.innerHTML = '<strong>No se puede confirmar: hay ' + val.empalmes.length + ' empalme(s) de horario.</strong><ul>' +
          val.empalmes.slice(0, 5).map(function (e) { return '<li>' + esc(e.mensaje) + '</li>'; }).join("") + '</ul>';
        el.className = "estado error";
      }
      return;
    }

    // 2) Advertir antes de confirmar si deja obligatorias desbloqueadas sin inscribir.
    if (val.obligatorias_pendientes.length > 0) {
      var msg = "Advertencia: dejas sin inscribir materias obligatorias desbloqueadas:\n\n" +
        val.obligatorias_pendientes.map(function (m) { return "• " + m; }).join("\n") +
        "\n\n¿Deseas confirmar la inscripción de todas formas?";
      var seguir = true;
      try { seguir = window.confirm(msg); } catch (_) { seguir = true; }
      if (!seguir) {
        if (el) { el.textContent = "Inscripción no confirmada. Completa las materias obligatorias."; el.className = "estado error"; }
        return;
      }
    }

    var materias = [];
    seleccionadas.forEach(function (c) { var n = S.normalizarClase(c).materia; if (materias.indexOf(n) === -1) materias.push(n); });

    var registro = {
      alumno_id: (estado.usuario && (estado.usuario.id || estado.usuario.usuario)) || null,
      alumno: (estado.usuario && (estado.usuario.nombre || estado.usuario.usuario)) || null,
      semestre: S.semestreUsuario(estado.usuario || {}),
      grupo: (estado.usuario && estado.usuario.grupo) || null,
      ciclo_activo: estado.ciclo_activo,
      modalidad: estado.origenSeleccion || estado.modalidad,
      materias: materias,
      total_clases: seleccionadas.length,
      clases: seleccionadas.map(S.normalizarClase),
      obligatorias_pendientes: val.obligatorias_pendientes,
      empalmes: [],
      horas_muertas: val.horas_muertas,
      guardado_en: new Date().toISOString()
    };

    // Guardar localmente (la fuente de datos es de solo lectura).
    try {
      window.localStorage.setItem(STORAGE_KEY + "_" + (registro.alumno_id || "anon"), JSON.stringify(registro));
    } catch (_) { /* almacenamiento no disponible */ }

    estado.inscripcionConfirmada = registro;
    estado._mensajeConfirmacion = "Inscripción confirmada: " + materias.length + " materia(s), " + seleccionadas.length + " sesión(es).";

    // Persistir vía servicio aislado si está disponible (no bloquea la UI).
    llamadaApi("/api/alumno/inscripcion/confirmar", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(registro)
    }).then(function () { /* ok */ }).catch(function () { /* solo local */ });

    render();
  }

  function restaurarInscripcionGuardada() {
    try {
      var id = (estado.usuario && (estado.usuario.id || estado.usuario.usuario)) || "anon";
      var raw = window.localStorage.getItem(STORAGE_KEY + "_" + id);
      if (raw) estado.inscripcionConfirmada = JSON.parse(raw);
    } catch (_) { /* ignore */ }
  }

  /* ---------------- Arranque ---------------- */
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", iniciar);
  } else {
    iniciar();
  }

  // Exponer para integración/depuración (no altera nada global existente).
  window.PortalAlumnoInscripcion = {
    iniciar: iniciar,
    estado: estado,
    armarAutomatico: armarAutomatico,
    confirmarInscripcion: confirmarInscripcion
  };
})();
