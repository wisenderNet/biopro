# Changelog

## [1.0.9] — 2026-12-08

### Corregido — la baja no borraba huellas ni rostro en el SenseFace
- La orden de "borrar solo las plantillas" no siempre la ejecuta el equipo. Ahora la baja segura **borra al usuario del equipo** (con todas sus huellas, rostros y foto) y enseguida lo **vuelve a crear vacío** como "BAJA - …", con el mismo PIN, sin privilegio, tarjeta ni clave. El PIN sigue ocupado.
- También se guardan y se borran de BioAccess las fotos de rostro (`pers_biophoto`), para que BioAccess no regenere el rostro en el equipo. Al reactivar se devuelven.
- Al aplicar la baja, la ficha queda sin huella ni rostro en el sistema.

### Nuevo
- **Respuesta del biométrico** (Revisión de Bajas): por PIN, muestra cada orden enviada al equipo y si la ejecutó (correcto), la rechazó (con el código) o sigue pendiente.

## [1.0.8] — 2026-12-08

### Cambiado — tabla de Empleados
- Nueva columna **PIN** del biométrico. Las fichas archivadas (por ejemplo "8-B39") se muestran en gris.
- Todas las columnas (PIN, Nombre, Departamento, Biometría, Estado, Feriados y FDS, Turnos) se **ordenan con un clic** en el encabezado; otro clic invierte el orden. El PIN se ordena como número (8, 72, 134) y el orden se mantiene al filtrar y cambiar de página.

## [1.0.7] — 2026-12-08

### Nuevo — asignar a otra persona el PIN que el biométrico ya reasignó
- En **Revisión de Bajas**, cada caso tiene la opción "El equipo le dio el PIN a otra persona: asignárselo". Se deja todo como está en el equipo, sin volver a registrar a nadie:
  - La ficha anterior pasa a **archivo** (PIN "8-B39"), conserva su historial y no se envía al equipo.
  - El PIN queda para una **persona nueva** (con opción de copiar los turnos) o para un **empleado ya registrado**, que cambia a ese PIN. En este último caso, su PIN anterior queda reservado como baja para que la sincronización no lo cree como empleado nuevo.
  - Las marcaciones del PIN desde la fecha indicada pasan a esa persona y se recalculan. La fecha sugerida es la **primera baja**, cuando el equipo liberó el PIN.
  - Se envía al equipo el nombre correcto de ese PIN.

## [1.0.6] — 2026-12-08

### Cambiado — baja segura en el biométrico
- Al **desactivar** un empleado ya no se borra del biométrico: se queda con su mismo PIN, con el nombre "BAJA - …", sin privilegio, tarjeta ni clave, y se le **borran huellas, rostro y foto** del equipo y de BioAccess. Así no puede marcar y el equipo **no le ofrece ese PIN a otra persona** (casos PIN 72 y PIN 8).
- Las plantillas borradas se guardan en el sistema. Al **reactivarlo** se le devuelven al equipo y vuelve a marcar sin registrarse de nuevo.
- La sincronización con BioAccess y la importación de Excel **ya no reactivan** a un empleado dado de baja en BioControl ni le cambian el nombre.
- Una marcación pertenece al empleado al que está vinculada; el PIN solo decide si la marcación aún no tiene empleado.

### Nuevo — Empleados > Revisión de Bajas
- **Reactivados por el biométrico:** empleados dados de baja que aparecen activos sin que nadie los reactivara. Se pueden volver a dar de baja con su fecha original, solo en el sistema o también en el equipo.
- **PIN reutilizado:** empleados de baja cuyo PIN volvió a marcar. Esas marcaciones quedan retenidas (no cuentan para nadie) hasta pasarlas al empleado que marcó de verdad; sus horas se recalculan al instante.
- **Bajas sin aplicar en el equipo:** empleados dados de baja antes de esta versión, cuyo PIN quedó libre en el biométrico. Se les puede aplicar la baja segura en lote.
- El botón muestra cuántas alertas hay y el panel principal devuelve el conteo (`baja_alerts`).
- Migración: los empleados ya inactivos toman su fecha de baja de la auditoría.

## [1.0.5] — 2026-12-07

### Cambiado
- **El reporte recalcula todo al generarse.** Cada vez que se genera un reporte (pantalla, Excel o PDF) se vuelve a calcular el rango completo con las marcaciones, turnos, permisos, feriados y la configuración del empleado vigentes en ese momento. Ya no se muestran cálculos guardados de antes (caso ROMERO CEDEÑO). Los períodos de nómina cerrados no se tocan.
- **Jornadas completadas a mano** (entrada o salida corregida) conservan la hora corregida y se recalculan con la regla vigente. Los ajustes manuales de minutos o de estado se respetan tal cual.
- Al cambiar en el perfil la casilla *Genera Horas Extras al 100%…* o el estado activo, se recalcula al instante desde el mes anterior.
- Casilla **desactivada** en sábado, domingo o feriado: 8 h normales y el excedente ahora va en la columna **Ext 50%** (antes en Feriado 100%). El cálculo no cambia.
- **Entrada**, **Salida** y los breaks muestran solo la hora.
- Recálculo masivo ~20 veces más rápido (precarga por rango y un solo commit).

## [1.0.4] — 2026-12-07

### Cambiado
- Las horas al 100% de **sábado, domingo y feriado** se muestran en la columna **Feriado 100%** de todos los reportes (antes el fin de semana iba en "Ext 100%"). El cálculo no cambia.
- En los reportes, **Entrada**, **Salida**, **Break Inicio** y **Break Fin** muestran fecha y hora (`2026-11-30 07:26:46`), para distinguir las salidas de turnos nocturnos que terminan al día siguiente.

## [1.0.3] — 2026-12-07

### Cambiado — regla de horas extra de sábado, domingo y feriado
- Casilla *Genera Horas Extras al 100% en Feriados y Fines de Semana* **activada**: todas las horas de sábado, domingo o feriado van al 100% para cualquier turno. Antes, en fin de semana solo se aplicaba a quienes tenían Jornada Diurna Planta.
- Casilla **desactivada**: 8 h normales y el excedente al 100%. Antes, el excedente del sábado iba al 50% salvo en turnos de Planta, de noche o con salida después de las 21:00.
- Lunes a viernes no cambia: con o sin casilla, 8 h normales y el excedente a Ext 50%.
- El día de una jornada nocturna lo define su hora de entrada: viernes 20:00 → sábado 08:00 es viernes; sábado 20:00 → domingo 08:00 es sábado.
- Un día libre trabajado entre semana (rotativos) se calcula como día normal, no como fin de semana.
- Al arrancar se recalculan automáticamente el mes anterior y el actual con la regla nueva (respeta correcciones manuales y meses cerrados).

## [1.0.2] — 2026-12-07

### Cambiado
- **Marcaciones Crudas y reporte de Marcaciones Detalladas** muestran cómo usó el cálculo cada marcación (Entrada, Salida almuerzo, Regreso almuerzo, Salida, Duplicada, Intermedia, Fuera de jornada) en lugar de la etiqueta Entrada/Salida del biométrico, que puede venir equivocada. La etiqueta del equipo queda solo como referencia ("Equipo: …").
- Confirmado con pruebas: el cálculo nunca usó la etiqueta del equipo; 08:00 "Entrada" y 17:00 "Entrada" se calculan de 08:00 a 17:00.

## [1.0.1] — 2026-12-07

### Corregido
- **Registros desactualizados en reportes:** un día calculado sin todas sus marcaciones (por ejemplo, con la versión anterior o antes de que llegara la última marcación) no se detectaba, porque el reporte comparaba contra la salida ya guardada. Ahora compara contra las marcaciones crudas y recalcula. Caso real: CERVANTES QUIÑONEZ el 30-nov mostraba 07:26 → 13:54 (6 h, salida anticipada, Jornada Planta) aunque tenía 4 marcaciones hasta las 19:15. Ahora muestra Jornada Diurna Rotativa, 07:26 → 19:15, 8 h normales y 3,3 h extra.
- Un día "Ausente" que sí tiene marcaciones se recalcula al abrir el reporte.

### Nuevo
- **Recálculo automático tras actualizar:** al arrancar una versión nueva, se recalcula una sola vez el mes anterior y el actual (respeta correcciones manuales y períodos cerrados).
- **Jornada en curso:** la jornada de hoy que aún no termina se muestra como "En curso" en lugar de "Incompleto" o "Salida anticipada".

## [1.0.0] — 2026-12-07

Primera versión publicada en este repositorio. Corrige los 48 hallazgos de la auditoría del 2026-12-07.

### Críticos
- **PDF:** la exportación fallaba siempre que había logo configurado (`os` sin importar) y con `&` o `<` en nombres o notas.
- **Respaldos:** el `.backup` diario se borraba al terminar si S3 no estaba activo. Ahora se guarda en `data/backups` con retención. La imagen usa el cliente de PostgreSQL 16 (el 15 de Debian no puede volcar un servidor 16).
- **Historial de turnos:** cambiar el turno de un empleado reescribía meses anteriores al abrir un reporte. Las asignaciones tienen vigencia por fechas y una migración restaura las desactivadas.
- **Turnos nocturnos:** un rango de cálculo que empezaba a mitad de la rotación convertía la noche en un turno diurno con horas extra falsas. Las noches que cruzan de día o de mes ya no quedan incompletas.
- **ADMS (`/iclock`):** solo aceptan equipos registrados y habilitados; un equipo nuevo queda pendiente de aprobar; sin número de serie no se entregan comandos; no se sobrescribe la IP de equipos Pull.

### Motor de asistencia
- Un permiso aprobado ya no conserva minutos u horas extra anteriores.
- Sin atrasos en días no programados, fines de semana libres ni feriados.
- Nota correcta en Jornada Diurna Planta de fin de semana.
- Turno con salida anterior a la entrada se marca nocturno automáticamente.
- La corrección manual usa las mismas reglas que el cálculo automático y valida salida posterior a entrada.
- Correcciones con lista blanca de campos; se pueden ajustar las columnas Ext 25/50/100 que salen en reportes.
- Abrir un reporte ya no recalcula registros correctos en cada consulta.
- Nuevo: cierre de períodos de nómina (no se recalculan ni corrigen).
- Nuevo: módulo de permisos y vacaciones (API y pantalla).

### Sincronización
- Deduplicación única por PIN y fecha/hora en todas las fuentes (ADMS, Pull, BioAccess, archivos).
- ADMS: orden correcto de los campos ESTADO y VERIFICACIÓN del protocolo PUSH.
- BioAccess: lectura con ventana de 3 días para recuperar marcaciones que llegan tarde; filtro de eventos de `acc_transaction`; un error en un empleado ya no detiene toda la sincronización.
- Recalcula solo empleados y días con marcaciones nuevas, más ayer y hoy (antes, todo el mes cada 5 minutos).
- Doble vía: un único canal de comandos, sin re-encolar indefinidamente empleados ausentes de BioAccess, sin quitar el privilegio de administrador del equipo, nombres sin tabuladores ni saltos de línea y numeración de comandos sin colisiones.

### Reportes
- Totales "Total HE" desde minutos exactos (web y Excel).
- Consolidado por departamento: % de asistencia sobre días laborables e incluye "Sin departamento".
- Horas trabajadas incluye feriados y fines de semana trabajados.
- Marcaciones detalladas incluye PIN sin empleado y avisa si se recorta.
- Atrasos muestra la justificación real; Incidencias excluye lo ya corregido.
- Protección contra inyección de fórmulas en Excel.

### Seguridad
- Roles `admin`, `supervisor` (edición) y `operator` (solo lectura) validados; módulos por defecto: solo Dashboard.
- Sesión en cookie HttpOnly + SameSite=Strict; ya no se acepta el token en la URL ni se guarda en localStorage.
- Escape de HTML en todos los datos mostrados (XSS) y cabeceras de seguridad (CSP, nosniff, frame-options).
- Sin claves por defecto: `SECRET_KEY` persistente en `data/.secret_key`, contraseña inicial aleatoria, `.env` fuera del repositorio.
- Bloqueo tras 5 intentos fallidos de inicio de sesión; contraseñas de al menos 10 caracteres.
- CORS solo mismo origen; PostgreSQL publicado solo en `127.0.0.1`.
- Logo/favicon: sin SVG y con verificación del tipo de imagen.
- Clave secreta de S3 cifrada en la base de datos.
- Herramientas de diagnóstico de red limitadas a IPs privadas.

### Otros
- Versión visible en dashboard, login y pie de página; `GET /api/system/version`.
- Tailwind compilado localmente (sin CDN de desarrollo).
- Departamentos: edición y eliminación.
- Datos de demostración solo con `SEED_DEMO_DATA=true`.
- CI ejecuta las pruebas antes de publicar la imagen Docker.
- 90 pruebas automáticas (30 nuevas de regresión).
