/* =====================================================================
 * Portal del Alumno (Inscripción Inteligente)
 * servicio_inscripcion.js — Capa de datos + lógica de negocio (PURA, sin DOM)
 *
 * Lee y cruza (SOLO LECTURA) la información existente del proyecto:
 *   - usuarios.json            -> historial académico del alumno
 *   - materias.json            -> catálogo, prerrequisitos (cadena), ciclo
 *   - horarios_generados.json  -> grupos oficiales, días, horas, aulas
 *
 * No modifica ninguna estructura ni archivo existente. Todas las funciones
 * de este módulo son puras (no tocan el DOM ni la red). La carga de red vive
 * en portal_alumno_inscripcion.js.
 *
 * Respeta exactamente la misma estructura de datos que usa el resto del
 * proyecto (claves: clave, nombre, codigo, semestre, equipo_requerido,
 * prerrequisito; maestro, materia, grupo, salon/aula, dia, hora_inicio,
 * hora_fin, bloque; usuario, nombre, rol, semestre, grupo, materias_aprobadas,
 * kardex, ...).
 * ===================================================================== */
(function (global) {
  "use strict";

  /* ---------------- Constantes del dominio ---------------- */
  var DIAS_BASE = ["lunes", "martes", "miercoles", "jueves", "viernes"];
  var DIAS_SEMANA = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado"];
  var NOMBRE_DIA = {
    lunes: "Lunes",
    martes: "Martes",
    miercoles: "Miércoles",
    jueves: "Jueves",
    viernes: "Viernes",
    sabado: "Sábado",
    domingo: "Domingo"
  };
  /* Mismos bloques que app.js (07-18). Se amplía si los datos traen horas fuera. */
  var BLOQUES = [
    { etiqueta: "07-08", ini: 7, fin: 8 },
    { etiqueta: "08-09", ini: 8, fin: 9 },
    { etiqueta: "09-10", ini: 9, fin: 10 },
    { etiqueta: "10-11", ini: 10, fin: 11 },
    { etiqueta: "11-12", ini: 11, fin: 12 },
    { etiqueta: "12-13", ini: 12, fin: 13 },
    { etiqueta: "13-14", ini: 13, fin: 14 },
    { etiqueta: "14-15", ini: 14, fin: 15 },
    { etiqueta: "15-16", ini: 15, fin: 16 },
    { etiqueta: "16-17", ini: 16, fin: 17 },
    { etiqueta: "17-18", ini: 17, fin: 18 }
  ];
  var MIN_APROBADO = 6; // calificación mínima para considerar una materia aprobada
  var ROL_ALUMNO = "alumno";
  var CICLO_IMPAR = "impar";
  var CICLO_PAR = "par";

  /* ---------------- Utilidades de texto ---------------- */
  function str(v) { return v == null ? "" : String(v); }

  function normalizar(s) {
    return str(s)
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "") // quitar acentos
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
  }

  function normalizarDia(d) {
    var n = normalizar(d);
    var mapa = {
      "lunes": "lunes",
      "martes": "martes",
      "miercoles": "miercoles",
      "miércoles": "miercoles",
      "jueves": "jueves",
      "viernes": "viernes",
      "sabado": "sabado",
      "sábado": "sabado",
      "domingo": "domingo",
      // Variantes en inglés por robustez
      "monday": "lunes", "tuesday": "martes", "wednesday": "miercoles",
      "thursday": "jueves", "friday": "viernes", "saturday": "sabado", "sunday": "domingo"
    };
    return mapa[n] || n;
  }

  function capitalizar(t) {
    var s = str(t);
    return s.charAt(0).toUpperCase() + s.slice(1);
  }

  function nombreDia(d) { return NOMBRE_DIA[normalizarDia(d)] || capitalizar(d); }

  /* ---------------- Horas ---------------- */
  function horaAMinutos(h) {
    // "HH:MM" -> minutos. También acepta "HH" y "HHMM".
    var s = str(h).trim();
    if (!s) return null;
    var m = s.match(/^(\d{1,2}):(\d{2})/);
    if (m) return parseInt(m[1], 10) * 60 + parseInt(m[2], 10);
    var m2 = s.match(/^(\d{1,2})$/);
    if (m2) return parseInt(m2[1], 10) * 60;
    return null;
  }

  function minutosAHora(min) {
    if (min == null) return "";
    var h = Math.floor(min / 60);
    var m = min % 60;
    return (h < 10 ? "0" + h : "" + h) + ":" + (m < 10 ? "0" + m : "" + m);
  }

  /* Extrae [ini,fin) en minutos de un bloque "HH-HH" / "HH:MM-HH:MM". */
  function bloqueAMinutos(bloque) {
    var s = str(bloque).trim();
    if (!s) return null;
    var m = s.match(/^(\d{1,2}(?::\d{2})?)\s*[-–—]\s*(\d{1,2}(?::\d{2})?)$/);
    if (!m) return null;
    var ini = horaAMinutos(m[1].length <= 2 ? m[1] + ":00" : m[1]);
    var fin = horaAMinutos(m[2].length <= 2 ? m[2] + ":00" : m[2]);
    if (ini == null || fin == null) return null;
    return { ini: ini, fin: fin };
  }

  /* ---------------- Normalización de clase / asignación ---------------- */
  function normalizarClase(a) {
    a = a || {};
    var dia = normalizarDia(a.dia || a.day || "");
    var ini = horaAMinutos(a.hora_inicio != null ? a.hora_inicio : a.hora);
    var fin = horaAMinutos(a.hora_fin);
    var rangoBloque = null;
    if (ini == null || fin == null) {
      rangoBloque = bloqueAMinutos(a.bloque || a.bloque_hora || "");
    }
    if (ini == null && rangoBloque) ini = rangoBloque.ini;
    if (fin == null && rangoBloque) fin = rangoBloque.fin;
    if (ini != null && fin == null) fin = ini + 60;
    if (fin != null && ini == null) ini = fin - 60;
    var salon = a.salon != null ? a.salon : (a.aula != null ? a.aula : (a.sala != null ? a.sala : ""));
    return {
      maestro: str(a.maestro || a.profesor || ""),
      materia: str(a.materia || ""),
      grupo: str(a.grupo || a.seccion || ""),
      salon: str(salon),
      aula: str(salon),
      dia: dia,
      hora_inicio: ini != null ? minutosAHora(ini) : str(a.hora_inicio || ""),
      hora_fin: fin != null ? minutosAHora(fin) : str(a.hora_fin || ""),
      bloque: str(a.bloque || (ini != null && fin != null ? minutosAHora(ini).slice(0, 2) + "-" + minutosAHora(fin).slice(0, 2) : "")),
      ini: ini,
      fin: fin
    };
  }

  /* Identificador estable de una clase concreta. */
  function claseKey(c) {
    var n = normalizarClase(c);
    return [normalizar(n.materia), normalizar(n.grupo), n.dia, n.ini, n.fin, normalizar(n.salon), normalizar(n.maestro)].join("|");
  }

  /* ---------------- Materia ---------------- */
  function nombreMateria(m) { return str((m && (m.nombre || m.name)) || ""); }
  function claveMateria(m) { return str((m && (m.clave || m.key)) || ""); }
  function codigoMateria(m) { return str((m && (m.codigo || m.code)) || ""); }

  function semestreMateria(m) {
    if (!m) return null;
    var s = m.semestre != null ? m.semestre : (m.semester != null ? m.semester : null);
    if (s == null) return null;
    if (Array.isArray(s)) return null; // lista "semestres" no determina un único semestre
    var n = parseInt(s, 10);
    return isNaN(n) ? null : n;
  }

  /* Ciclo (Impar/Par) de una materia. Campo explícito `ciclo`/`cycle` si existe;
   * si no, paridad del semestre. Devuelve "impar"|"par"|null. */
  function cicloMateria(m) {
    if (!m) return null;
    var explicito = m.ciclo != null ? m.ciclo : (m.cycle != null ? m.cycle : null);
    if (explicito != null) {
      var n = normalizar(explicito);
      if (n === CICLO_IMPAR || n === "odd" || n === "i") return CICLO_IMPAR;
      if (n === CICLO_PAR || n === "even" || n === "p") return CICLO_PAR;
    }
    var sem = semestreMateria(m);
    if (sem != null) return (sem % 2 === 1) ? CICLO_IMPAR : CICLO_PAR;
    return null;
  }

  function normalizarCiclo(c) {
    var n = normalizar(c);
    if (n === CICLO_PAR || n === "even" || n === "p" || n.indexOf("par") === 0) return CICLO_PAR;
    if (n === CICLO_IMPAR || n === "odd" || n === "i" || n.indexOf("impar") === 0) return CICLO_IMPAR;
    return CICLO_IMPAR; // por defecto
  }

  function etiquetaCiclo(ciclo) { return normalizarCiclo(ciclo) === CICLO_PAR ? "Par" : "Impar"; }

  /* ---------------- Prerrequisitos (cadena) ---------------- */
  function prerrequisitosCrudos(m) {
    if (!m) return [];
    var campos = ["prerrequisito", "prerequisito", "prerrequisitos", "prerequisitos", "requiere", "prereq", "cadena"];
    var lista = [];
    for (var i = 0; i < campos.length; i++) {
      var v = m[campos[i]];
      if (v == null) continue;
      if (Array.isArray(v)) {
        lista = lista.concat(v);
      } else if (typeof v === "string") {
        var t = v.trim();
        if (t && normalizar(t) !== "ninguno" && normalizar(t) !== "null" && normalizar(t) !== "-" && normalizar(t) !== "n/a") lista.push(t);
      } else if (typeof v === "object") {
        lista.push(v); // {nombre} / {clave} / {codigo}
      }
    }
    return lista;
  }

  function nombrePrerrequisito(p) {
    if (p == null) return "";
    if (typeof p === "string") return p.trim();
    return str(p.nombre || p.name || p.materia || p.clave || p.codigo || p.key || "").trim();
  }

  /* Construye índice de catálogo por nombre/clave/código normalizado. */
  function construirIndiceMaterias(materias) {
    var idx = {};
    (materias || []).forEach(function (m) {
      var claves = [nombreMateria(m), claveMateria(m), codigoMateria(m)].map(normalizar).filter(Boolean);
      claves.forEach(function (k) { if (!idx[k]) idx[k] = m; });
    });
    return idx;
  }

  function buscarMateria(idx, nombre) {
    return idx[normalizar(nombre)] || null;
  }

  /* ---------------- Historial académico del alumno ---------------- */
  function nombresAprobadasCrudos(usuario) {
    usuario = usuario || {};
    var lista = [];
    var campos = ["materias_aprobadas", "materiasAprobadas", "aprobadas", "materias_cursadas_aprobadas"];
    campos.forEach(function (c) {
      if (Array.isArray(usuario[c])) lista = lista.concat(usuario[c]);
    });
    return lista;
  }

  function nombresReprobadasCrudos(usuario) {
    usuario = usuario || {};
    var lista = [];
    var campos = ["materias_reprobadas", "materiasReprobadas", "reprobadas", "materias_adeudadas", "materiasAdeudadas", "adeudadas"];
    campos.forEach(function (c) {
      if (Array.isArray(usuario[c])) lista = lista.concat(usuario[c]);
    });
    return lista;
  }

  function calificacionAprobada(cal) {
    if (cal == null) return false;
    if (typeof cal === "number") return cal >= MIN_APROBADO;
    var n = normalizar(cal);
    if (n === "" || n === "na" || n === "n/a" || n === "np") return false;
    if (["ac", "ap", "aprobada", "aprobado", "curso", "cursada", "promovida", "true", "si"].indexOf(n) !== -1) return true;
    if (["reprobada", "reprobado", "nr", "na", "false", "no"].indexOf(n) !== -1) return false;
    var num = parseFloat(cal);
    if (!isNaN(num)) return num >= MIN_APROBADO;
    return false;
  }

  function calificacionReprobada(cal) {
    if (cal == null) return false;
    if (typeof cal === "number") return cal < MIN_APROBADO;
    var n = normalizar(cal);
    if (["reprobada", "reprobado", "nr", "na", "n/a", "np", "false", "no"].indexOf(n) !== -1) return true;
    if (["ac", "ap", "aprobada", "aprobado", "curso", "cursada", "promovida", "true", "si"].indexOf(n) !== -1) return false;
    var num = parseFloat(cal);
    if (!isNaN(num)) return num < MIN_APROBADO;
    return false;
  }

  /* Añade a `dest` las claves normalizadas con que puede coincidir una materia. */
  function addClaves(dest, nombre, idx) {
    var n = normalizar(nombre);
    if (!n) return;
    dest[n] = true;
    var m = idx ? buscarMateria(idx, nombre) : null;
    if (m) {
      var k = normalizar(claveMateria(m));
      var c = normalizar(codigoMateria(m));
      var nm = normalizar(nombreMateria(m));
      if (k) dest[k] = true;
      if (c) dest[c] = true;
      if (nm) dest[nm] = true;
    }
  }

  function nombreEntradaKardex(fila) {
    if (typeof fila === "string") return fila;
    return str((fila && (fila.materia || fila.nombre || fila.clave || fila.codigo)) || "");
  }

  /* Conjunto de materias APROBADAS del alumno (normalizadas + alias clave/código). */
  function construirConjuntoAprobadas(usuario, idxMaterias) {
    usuario = usuario || {};
    var aprobadas = {};
    var reprobadas = construirConjuntoReprobadas(usuario, idxMaterias);

    nombresAprobadasCrudos(usuario).forEach(function (m) {
      addClaves(aprobadas, nombreEntradaKardex(m), idxMaterias);
    });

    var kardex = Array.isArray(usuario.kardex) ? usuario.kardex : [];
    kardex.forEach(function (fila) {
      var nombre = nombreEntradaKardex(fila);
      var cal = fila && typeof fila === "object" ? (fila.calificacion != null ? fila.calificacion : (fila.grade != null ? fila.grade : fila.estatus)) : null;
      var estatus = fila && typeof fila === "object" ? normalizar(fila.estatus || fila.estado || fila.status || "") : "";
      if (calificacionAprobada(cal) || estatus === "aprobada" || estatus === "aprobado" || estatus === "ac") {
        addClaves(aprobadas, nombre, idxMaterias);
      }
    });

    // Lo reprobado/adeudado nunca cuenta como aprobado.
    Object.keys(reprobadas).forEach(function (k) { delete aprobadas[k]; });
    return aprobadas;
  }

  function construirConjuntoReprobadas(usuario, idxMaterias) {
    usuario = usuario || {};
    var reprobadas = {};
    nombresReprobadasCrudos(usuario).forEach(function (m) { addClaves(reprobadas, nombreEntradaKardex(m), idxMaterias); });
    var kardex = Array.isArray(usuario.kardex) ? usuario.kardex : [];
    kardex.forEach(function (fila) {
      var nombre = nombreEntradaKardex(fila);
      var cal = fila && typeof fila === "object" ? (fila.calificacion != null ? fila.calificacion : (fila.grade != null ? fila.grade : fila.estatus)) : null;
      var estatus = fila && typeof fila === "object" ? normalizar(fila.estatus || fila.estado || fila.status || "") : "";
      if (calificacionReprobada(cal) || estatus === "reprobada" || estatus === "reprobado" || estatus === "nr") {
        addClaves(reprobadas, nombre, idxMaterias);
      }
    });
    return reprobadas;
  }

  function materiaAprobada(m, aprobadasSet) {
    var claves = [nombreMateria(m), claveMateria(m), codigoMateria(m)].map(normalizar).filter(Boolean);
    for (var i = 0; i < claves.length; i++) if (aprobadasSet[claves[i]]) return true;
    return false;
  }

  /* ---------------- Prerrequisitos encadenados ---------------- */
  /* Devuelve {cumple, faltantes:[nombres legibles]}. Chequea TODA la cadena. */
  function verificarPrerrequisitos(m, idxMaterias, aprobadasSet) {
    var faltantes = [];
    var visitado = {};

    function revisar(materiaActual, nombreActual) {
      var preqs = prerrequisitosCrudos(materiaActual);
      for (var i = 0; i < preqs.length; i++) {
        var p = preqs[i];
        var pNombre = nombrePrerrequisito(p);
        if (!pNombre) continue;
        var pMateria = buscarMateria(idxMaterias, pNombre) ||
          (typeof p === "object" ? buscarMateria(idxMaterias, p.clave || p.codigo || p.nombre || "") : null);
        var clavesPrereq = [pNombre];
        if (pMateria) clavesPrereq.push(nombreMateria(pMateria), claveMateria(pMateria), codigoMateria(pMateria));
        if (typeof p === "object") clavesPrereq.push(str(p.nombre || ""), str(p.clave || ""), str(p.codigo || ""));
        var aprobado = clavesPrereq.some(function (c) { return c && aprobadasSet[normalizar(c)]; });
        var legible = (pMateria && nombreMateria(pMateria)) ? nombreMateria(pMateria) : pNombre;

        if (!aprobado) {
          if (faltantes.indexOf(legible) === -1) faltantes.push(legible);
        }
        // Continuar recorriendo la cadena para reportar también ancestros faltantes.
        var claveVisita = normalizar(legible);
        if (pMateria && !visitado[claveVisita]) {
          visitado[claveVisita] = true;
          revisar(pMateria, legible);
        }
      }
    }

    visitado[normalizar(nombreMateria(m))] = true;
    revisar(m, nombreMateria(m));
    return { cumple: faltantes.length === 0, faltantes: faltantes };
  }

  /* ---------------- Oferta oficial (horarios_generados.json) ---------------- */
  function normalizarHorarioGenerado(horariosGenerados) {
    // Acepta {ciclo_activo, asignaciones:[...]} | [...] 
    var hg = horariosGenerados || {};
    var asignaciones = Array.isArray(hg) ? hg : (Array.isArray(hg.asignaciones) ? hg.asignaciones : []);
    var ciclo = Array.isArray(hg) ? null : (hg.ciclo_activo != null ? hg.ciclo_activo : (hg.ciclo != null ? hg.ciclo : null));
    return { ciclo_activo: ciclo, asignaciones: asignaciones };
  }

  function materiasOfertadas(asignaciones) {
    // { claveNormalizada -> nombreOriginal }
    var set = {};
    (asignaciones || []).forEach(function (a) {
      var original = str(a.materia || "");
      var n = normalizar(original);
      if (n && !set[n]) set[n] = original;
    });
    return set;
  }

  /* Agrupa las clases oficiales por sección (materia + grupo oficial). */
  function seccionesOficiales(asignaciones, materiaNombre) {
    var objetivo = normalizar(materiaNombre);
    var grupos = {}; // key grupoNorm -> {grupo, clases:[]}
    (asignaciones || []).forEach(function (a) {
      var c = normalizarClase(a);
      if (normalizar(c.materia) !== objetivo) return;
      if (c.dia === "domingo") return;
      var grupoKey = normalizar(c.grupo) || "(sin grupo)";
      if (!grupos[grupoKey]) grupos[grupoKey] = { grupo: c.grupo || "(sin grupo)", clases: [] };
      grupos[grupoKey].clases.push(c);
    });
    var secciones = Object.keys(grupos).map(function (k) {
      var g = grupos[k];
      g.clases.sort(function (x, y) {
        var dx = x.dia || ""; var dy = y.dia || "";
        if (dx !== dy) return dx.localeCompare(dy);
        return (x.ini == null ? 1e9 : x.ini) - (y.ini == null ? 1e9 : y.ini);
      });
      return { materia: materiaNombre, grupo: g.grupo, clases: g.clases };
    });
    secciones.sort(function (a, b) { return normalizar(a.grupo).localeCompare(normalizar(b.grupo)); });
    return secciones;
  }

  /* ---------------- Detección de empalmes / horas muertas ---------------- */
  function empalme(a, b) {
    a = normalizarClase(a); b = normalizarClase(b);
    if (!a.dia || a.dia !== b.dia) return false;
    if (a.ini == null || a.fin == null || b.ini == null || b.fin == null) return false;
    return a.ini < b.fin && b.ini < a.fin;
  }

  function describirClase(c) {
    var n = normalizarClase(c);
    var hora = (n.hora_inicio && n.hora_fin) ? (n.hora_inicio + "–" + n.hora_fin) : (n.bloque || "");
    return capitalizar(n.materia) + (n.grupo ? " (" + n.grupo + ")" : "") + " " + nombreDia(n.dia) + " " + hora;
  }

  /* Lista de empalmes (pares) dentro de un conjunto de clases. */
  function detectarEmpalmes(clases) {
    var lista = (clases || []).map(normalizarClase);
    var conflictos = [];
    for (var i = 0; i < lista.length; i++) {
      for (var j = i + 1; j < lista.length; j++) {
        if (empalme(lista[i], lista[j])) {
          conflictos.push({ a: lista[i], b: lista[j], mensaje: "Empalme: " + describirClase(lista[i]) + " ↔ " + describirClase(lista[j]) });
        }
      }
    }
    return conflictos;
  }

  /* ¿`candidata` choca contra alguna clase ya elegida? */
  function conflictosCon(clasesElegidas, candidatas) {
    var elegidas = (clasesElegidas || []).map(normalizarClase);
    var conflictos = [];
    (candidatas || []).map(normalizarClase).forEach(function (c) {
      elegidas.forEach(function (e) {
        if (empalme(e, c)) conflictos.push({ a: e, b: c, mensaje: "Cruce de horario con " + describirClase(e) });
      });
    });
    return conflictos;
  }

  /* Horas muertas (minutos de hueco entre clases del mismo día). */
  function calcularHorasMuertas(clases) {
    var porDia = {};
    (clases || []).map(normalizarClase).forEach(function (c) {
      if (!c.dia || c.ini == null || c.fin == null) return;
      (porDia[c.dia] = porDia[c.dia] || []).push(c);
    });
    var total = 0;
    var detalle = [];
    Object.keys(porDia).forEach(function (dia) {
      var lista = porDia[dia].sort(function (a, b) { return a.ini - b.ini; });
      for (var i = 1; i < lista.length; i++) {
        var hueco = lista[i].ini - lista[i - 1].fin;
        if (hueco > 0) {
          total += hueco;
          detalle.push({ dia: dia, minutos: hueco, entre: [lista[i - 1].materia, lista[i].materia] });
        }
      }
    });
    return { total_minutos: total, total_horas: Math.round((total / 60) * 100) / 100, detalle: detalle };
  }

  /* ---------------- Catálogo de materias del alumno ---------------- */
  function semestreUsuario(usuario) {
    var s = (usuario && (usuario.semestre != null ? usuario.semestre : usuario.semester)) || null;
    var n = parseInt(s, 10);
    return isNaN(n) ? null : n;
  }

  /* Clasifica el catálogo en habilitadas / bloqueadas para el alumno.
   * usuario: objeto del alumno (usuarios.json /api/session)
   * materias: catálogo (materias.json .materias)
   * cicloActivo: "impar"|"par"
   * ofertadas: set normalizado de materias con grupo oficial (opcional)
   */
  function construirCatalogo(usuario, materias, cicloActivo, ofertadas) {
    usuario = usuario || {};
    materias = materias || [];
    cicloActivo = normalizarCiclo(cicloActivo);
    ofertadas = ofertadas || null;

    var idx = construirIndiceMaterias(materias);
    var aprobadas = construirConjuntoAprobadas(usuario, idx);
    var reprobadas = construirConjuntoReprobadas(usuario, idx);
    var semActual = semestreUsuario(usuario);

    var habilitadas = [];
    var bloqueadas = [];

    materias.forEach(function (m) {
      var sem = semestreMateria(m);
      var nombre = nombreMateria(m);
      var yaAprobada = materiaAprobada(m, aprobadas);
      var preq = verificarPrerrequisitos(m, idx, aprobadas);

      var matchCiclo = (function () {
        var c = cicloMateria(m);
        if (c == null) return true;
        return c === cicloActivo;
      })();

      var esActual = (semActual != null && sem != null && sem === semActual);
      var esAdeudadaAnterior = (semActual != null && sem != null && sem < semActual && !yaAprobada && matchCiclo);
      var esOfertaAbierta = !esActual && !esAdeudadaAnterior && (
        m.oferta_abierta === true || m.abierta === true || m.open === true ||
        (ofertadas ? !!ofertadas[normalizar(nombre)] : false)
      );

      var ofrecida = ofertadas ? !!ofertadas[normalizar(nombre)] : true;
      var ofrecidaTxt = ofrecida ? null : "Sin grupo oficial disponible en el horario publicado";

      if (yaAprobada && !esAdeudadaAnterior) return; // ya aprobada: no forma parte de la inscripción

      if (esActual || esAdeudadaAnterior || esOfertaAbierta) {
        var obligatoria = esActual || esAdeudadaAnterior; // oferta abierta por otras áreas = opcional
        if (preq.cumple) {
          habilitadas.push(extendMateria(m, {
            habilitada: true,
            bloqueada: false,
            obligatoria: obligatoria,
            fuente: esActual ? "semestre_actual" : (esAdeudadaAnterior ? "materia_adeudada" : "oferta_abierta"),
            faltantes: [],
            aviso_oferta: ofrecidaTxt
          }));
        } else {
          // Materia de su semestre cuyo prerrequisito en la cadena no está aprobado -> BLOQUEADA
          bloqueadas.push(extendMateria(m, {
            habilitada: false,
            bloqueada: true,
            obligatoria: obligatoria,
            fuente: esActual ? "semestre_actual" : (esAdeudadaAnterior ? "materia_adeudada" : "oferta_abierta"),
            faltantes: preq.faltantes,
            aviso_oferta: ofrecidaTxt
          }));
        }
      }
    });

    // Oferta abierta por otras áreas: materias ofrecidas en el horario oficial
    // que no están en el catálogo de materias.json y no están ya aprobadas.
    if (ofertadas) {
      var enCatalogo = {};
      materias.forEach(function (m) {
        var nm = normalizar(nombreMateria(m)); if (nm) enCatalogo[nm] = true;
        var k = normalizar(claveMateria(m)); if (k) enCatalogo[k] = true;
        var c = normalizar(codigoMateria(m)); if (c) enCatalogo[c] = true;
      });
      Object.keys(ofertadas).forEach(function (keyNorm) {
        if (enCatalogo[keyNorm]) return;
        var nombreOriginal = ofertadas[keyNorm];
        if (typeof nombreOriginal !== "string" || !nombreOriginal.trim()) return;
        if (aprobadas[keyNorm]) return; // ya aprobada
        habilitadas.push(extendMateria({ nombre: nombreOriginal }, {
          habilitada: true, bloqueada: false, obligatoria: false,
          fuente: "oferta_abierta", faltantes: [], aviso_oferta: null
        }));
      });
    }

    habilitadas.sort(ordenMateria);
    bloqueadas.sort(ordenMateria);
    return {
      ciclo_activo: cicloActivo,
      semestre_actual: semActual,
      habilitadas: habilitadas,
      bloqueadas: bloqueadas,
      aprobadas: Object.keys(aprobadas),
      reprobadas: Object.keys(reprobadas)
    };
  }

  function extendMateria(m, extra) {
    var out = {};
    Object.keys(m || {}).forEach(function (k) { out[k] = m[k]; });
    Object.keys(extra || {}).forEach(function (k) { out[k] = extra[k]; });
    // campos normalizados de conveniencia
    out.nombre = nombreMateria(m);
    out.clave = claveMateria(m);
    out.codigo = codigoMateria(m);
    out.semestre = semestreMateria(m);
    out.ciclo = cicloMateria(m);
    out.prerrequisitos = prerrequisitosCrudos(m).map(nombrePrerrequisito).filter(Boolean);
    return out;
  }

  function ordenMateria(a, b) {
    var sa = a.semestre == null ? 999 : a.semestre;
    var sb = b.semestre == null ? 999 : b.semestre;
    if (sa !== sb) return sa - sb;
    return normalizar(a.nombre).localeCompare(normalizar(b.nombre));
  }

  /* ---------------- Armado Automático: mejor combinación oficial ---------------- */
  /* poolObligatorias: [{materia, secciones:[{grupo, clases}]}]
   * Backtracking con restricción DURA de no-empalme; puntúa para MINIMIZAR
   * horas muertas y compactar; prioriza cubrir todas las obligatorias.
   */
  function armarAutomatico(poolObligatorias) {
    var materias = (poolObligatorias || []).filter(function (m) { return m.secciones && m.secciones.length > 0; });
    // MRV: materias con menos opciones primero.
    materias.sort(function (a, b) { return a.secciones.length - b.secciones.length; });

    var mejor = null;

    function puntuar(clases) {
      var hm = calcularHorasMuertas(clases).total_minutos;
      var dias = {};
      clases.forEach(function (c) { dias[c.dia] = true; });
      var numDias = Object.keys(dias).length;
      // compactar y reducir días; cubrir materias
      var cobertura = clases.length;
      return (cobertura * 100000) - (hm * 10) - (numDias * 50);
    }

    function dfs(i, elegidasClases, seleccion) {
      if (i === materias.length) {
        var score = puntuar(elegidasClases);
        if (!mejor || score > mejor.score) {
          mejor = { score: score, clases: elegidasClases.slice(), seleccion: seleccion.slice() };
        }
        return;
      }
      var m = materias[i];
      // opción: no cubrir esta obligatoria (peor), pero seguimos buscando cobertura total
      // puntuamos por cobertura; no hacemos falta rama explícita si al final puntuamos.
      var opciones = m.secciones.slice();
      // Ordena secciones por menor impacto (menos horas muertas potencial)
      for (var s = 0; s < opciones.length; s++) {
        var sec = opciones[s];
        var conflicto = conflictosCon(elegidasClases, sec.clases).length > 0;
        if (conflicto) continue;
        seleccion.push({ materia: m.materia, grupo: sec.grupo, clases: sec.clases });
        dfs(i + 1, elegidasClases.concat(sec.clases), seleccion);
        seleccion.pop();
      }
      // rama sin inscribir esta materia (cubrimos lo máximo posible)
      dfs(i + 1, elegidasClases, seleccion);
    }

    dfs(0, [], []);

    var clases = mejor ? mejor.clases : [];
    var inscritas = {};
    clases.forEach(function (c) { inscritas[normalizar(c.materia)] = true; });
    var obligatoriasPendientes = materias
      .map(function (m) { return m.materia; })
      .filter(function (nombre) { return !inscritas[normalizar(nombre)]; });

    return {
      clases: clases,
      seleccion: mejor ? mejor.seleccion : [],
      materias_inscritas: Object.keys(inscritas),
      obligatorias_pendientes: obligatoriasPendientes,
      empalmes: detectarEmpalmes(clases),
      horas_muertas: calcularHorasMuertas(clases),
      sin_horas_muertas: calcularHorasMuertas(clases).total_minutos === 0,
      completo: obligatoriasPendientes.length === 0
    };
  }

  /* Pool para armado automático a partir de materias habilitadas + horario oficial. */
  function construirPoolObligatorias(habilitadas, asignaciones, soloObligatorias) {
    return (habilitadas || [])
      .filter(function (m) { return soloObligatorias ? m.obligatoria : true; })
      .map(function (m) {
        return { materia: m.nombre, secciones: seccionesOficiales(asignaciones, m.nombre) };
      })
      .filter(function (m) { return m.secciones.length > 0; });
  }

  /* ---------------- Validación de selección manual ---------------- */
  function validarSeleccion(clasesElegidas, obligatoriasHabilitadas, materiasConGrupoOficial) {
    clasesElegidas = (clasesElegidas || []).map(normalizarClase);
    var empalmes = detectarEmpalmes(clasesElegidas);
    var inscritas = {};
    clasesElegidas.forEach(function (c) { inscritas[normalizar(c.materia)] = true; });

    var pendientes = (obligatoriasHabilitadas || []).filter(function (m) {
      var nombre = normalizar(nombreMateria(m));
      if (!inscritas[nombre]) return true;
      return false;
    }).map(function (m) { return nombreMateria(m); });

    // obligatorias sin grupo oficial no se pueden inscribir: no cuentan como pendiente "bloqueante" pero se avisa
    var sinOferta = (obligatoriasHabilitadas || []).filter(function (m) {
      return materiasConGrupoOficial ? !materiasConGrupoOficial[normalizar(nombreMateria(m))] : false;
    }).map(function (m) { return nombreMateria(m); });

    return {
      valido: empalmes.length === 0,
      empalmes: empalmes,
      obligatorias_pendientes: pendientes,
      obligatorias_sin_oferta: sinOferta,
      horas_muertas: calcularHorasMuertas(clasesElegidas),
      total_clases: clasesElegidas.length
    };
  }

  /* ---------------- API pública ---------------- */
  global.PAIServicio = {
    // constantes
    DIAS_BASE: DIAS_BASE,
    DIAS_SEMANA: DIAS_SEMANA,
    NOMBRE_DIA: NOMBRE_DIA,
    BLOQUES: BLOQUES,
    MIN_APROBADO: MIN_APROBADO,
    ROL_ALUMNO: ROL_ALUMNO,
    CICLO_IMPAR: CICLO_IMPAR,
    CICLO_PAR: CICLO_PAR,
    // texto
    str: str,
    normalizar: normalizar,
    normalizarDia: normalizarDia,
    capitalizar: capitalizar,
    nombreDia: nombreDia,
    // horas
    horaAMinutos: horaAMinutos,
    minutosAHora: minutosAHora,
    bloqueAMinutos: bloqueAMinutos,
    // clase
    normalizarClase: normalizarClase,
    claseKey: claseKey,
    describirClase: describirClase,
    // materia
    nombreMateria: nombreMateria,
    claveMateria: claveMateria,
    codigoMateria: codigoMateria,
    semestreMateria: semestreMateria,
    cicloMateria: cicloMateria,
    normalizarCiclo: normalizarCiclo,
    etiquetaCiclo: etiquetaCiclo,
    prerrequisitosCrudos: prerrequisitosCrudos,
    nombrePrerrequisito: nombrePrerrequisito,
    construirIndiceMaterias: construirIndiceMaterias,
    buscarMateria: buscarMateria,
    verificarPrerrequisitos: verificarPrerrequisitos,
    // historial
    construirConjuntoAprobadas: construirConjuntoAprobadas,
    construirConjuntoReprobadas: construirConjuntoReprobadas,
    materiaAprobada: materiaAprobada,
    semestreUsuario: semestreUsuario,
    // oferta oficial
    normalizarHorarioGenerado: normalizarHorarioGenerado,
    materiasOfertadas: materiasOfertadas,
    seccionesOficiales: seccionesOficiales,
    // conflictos
    empalme: empalme,
    detectarEmpalmes: detectarEmpalmes,
    conflictosCon: conflictosCon,
    calcularHorasMuertas: calcularHorasMuertas,
    // catálogo
    construirCatalogo: construirCatalogo,
    // armado
    armarAutomatico: armarAutomatico,
    construirPoolObligatorias: construirPoolObligatorias,
    validarSeleccion: validarSeleccion
  };

})(typeof window !== "undefined" ? window : globalThis);
