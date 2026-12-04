# Contador de Productos

## ¿Para qué sirve?

Este módulo permite organizar y controlar los conteos físicos de inventario.
Sirve para que el equipo cuente productos, el supervisor revise las diferencias
y, cuando todo esté correcto, se aplique el ajuste de inventario en Chrystal.

El módulo nuevo vive en `/product-counter`. El contador clásico de Inventario
se mantiene disponible y no fue eliminado.

## Quién puede hacer qué

Hay dos roles dentro del módulo:

- **Supervisor:** crea órdenes, agrega colaboradores, revisa conflictos,
  aprueba o devuelve reportes, configura perfiles, frecuencias y períodos.
- **Contador:** realiza conteos libres o asignados, colabora en las órdenes que
  el supervisor le asigna y envía sus reportes.

Los perfiles supervisores se configuran en **Configuración del módulo**. Todo
perfil que no esté seleccionado trabaja como Contador.

## Flujo normal de trabajo

1. El supervisor abre o usa el período actual.
2. Se crea una orden para uno o más productos y se asigna a un contador.
3. El contador registra las cantidades físicas.
4. Si varias personas cuentan el mismo producto y no coincide, aparece un
   conflicto para que el supervisor lo resuelva.
5. Cuando la orden está lista, el contador la envía.
6. El sistema prepara un reporte y crea los ajustes pendientes en Chrystal:
   uno de entrada para sobrantes y uno de salida para faltantes.
7. El supervisor revisa el reporte:
   - **Aprobar:** aplica los ajustes en Chrystal.
   - **Devolver:** pide correcciones y deja un motivo.
8. El período se puede cerrar cuando no haya reportes esperando aprobación.

## Conteo libre

El conteo libre sirve para contar productos sin crear una orden previa.

- El contador elige el depósito (obligatorio antes de contar; se vuelve a
  preguntar si se llega desde "Contar ya" o desde el panel).
- Busca un producto por código o descripción.
- Registra la cantidad física.
- Puede corregir o borrar conteos antes de enviarlos.
- Al enviar, el sistema agrupa las diferencias por tipo de ajuste.

## Órdenes de conteo

Una orden incluye:

- Nombre de la orden.
- Depósito.
- Productos a contar.
- Contador asignado.
- Colaboradores opcionales.
- Estado de avance.

Estados de una orden:

- **Pendiente:** creada, todavía sin conteos.
- **En curso:** ya se están registrando cantidades.
- **Enviada:** quedó lista para revisión.
- **Completada:** el reporte asociado fue aprobado.

El supervisor puede agregar productos y colaboradores mientras la orden no se
haya enviar. La edición, el acceso por rol y la impresión se detallan más
abajo, en **Gestión de una orden**.

Crear órdenes y **Seguir órdenes** son pantallas distintas. El seguimiento
permite revisar todos los períodos y filtrar por período o estado, además de
buscar por nombre o código de orden.

## Conflictos

Si dos conteos del mismo producto dentro de una orden tienen cantidades
distintas, se abre un conflicto.

El supervisor puede:

- Ver ambos conteos.
- Pedir un reconteo.
- Registrar una cantidad final.
- Cerrar el conflicto.

Una orden no se puede enviar si todavía tiene conflictos abiertos.

## Reportes y ajustes de Chrystal

Los reportes pasan por estos estados:

- **Borrador:** todavía se puede seguir contando.
- **Pendiente de revisión:** enviado por el contador.
- **Aprobado:** el supervisor aplicó los ajustes.
- **Devuelto:** necesita corrección.

Cuando se envía un reporte:

- Los sobrantes generan una operación **LOAD**.
- Los faltantes generan una operación **DOWNLOAD**.
- Se crea como máximo una operación LOAD y una DOWNLOAD por reporte, aunque
  tenga muchos productos.
- Las operaciones quedan pendientes hasta que el supervisor apruebe.

Cuando el supervisor aprueba:

- Se ejecuta el guardado de la operación en Chrystal.
- La operación deja de estar pendiente.
- El reporte queda aprobado.

### Caso especial: reporte devuelto con operaciones pendientes

Para evitar que se dupliquen ajustes, el módulo no permite reenviar un reporte
devuelto si sus operaciones siguen pendientes en Chrystal.

Hace falta seguir el procedimiento oficial del ERP para cancelar o reemplazar
esas operaciones. El módulo no las cancela por su cuenta.

## Comportamiento de los listados

Todos los listados del módulo aplican la búsqueda **mientras se escribe**. Los
filtros secundarios (período, depósito, usuario, departamento) se abren desde el
botón **Filtros** en un bottom sheet y se confirman con **Aplicar**; los filtros
por estado cambian al tocar su chip. Los listados largos se paginan al pie de
la caja.

El botón **Contar ya** abre directamente el conteo de ese producto. Si todavía
no se eligió depósito, primero lo solicita y luego abre el producto. Al guardar
un conteo, la hoja se cierra para dejar la lista disponible y continuar con el
siguiente producto.

## PDFs de reportes

El PDF de un reporte incluye todos los productos del conteo, incluso cuando una
descripción o el nombre del contador requiere varias líneas. Para reportes
largos, continúa el detalle en páginas adicionales y conserva los datos de
operaciones, participantes y aprobación.

## Frecuencias de reconteo

Frecuencias disponibles:

- Semanal: 7 días.
- Mensual: 30 días.
- Trimestral: 90 días.
- Anual: 365 días.

La frecuencia se toma en este orden:

1. La configurada para el producto.
2. La configurada para su departamento.
3. La frecuencia global.

En Configuración se pueden cambiar las frecuencias por departamento y buscar
productos específicos para darles una frecuencia distinta.

## Períodos

El módulo trabaja con un período abierto. Normalmente se crea por mes.

El supervisor puede:

- Ver el período activo.
- Cambiar manualmente su nombre, fecha de inicio y fecha de cierre.
- Cerrar el período.

Reglas al editar:

- No se permite dejar el nombre vacío.
- La fecha final no puede ser anterior a la inicial.
- No puede solaparse con otro período abierto.
- No se puede dejar fuera a un conteo que ya fue registrado.
- Cada cambio queda guardado en el historial del período con el usuario, fecha
  y valores anteriores/nuevos.

Al cerrar:

- Se bloquean nuevos conteos del período cerrado.
- Los reportes pendientes de aprobación bloquean el cierre.
- Se abre el siguiente mes calendario.
- Si ese siguiente período se solapa con otro abierto, se avisa y no se cierra.

## Pantallas principales

| Pantalla | Para qué sirve |
|---|---|
| Panel | Portada: período, avance y cuadrícula de acciones principales. |
| Crear orden | Asistente de 6 momentos para armar una orden. |
| Seguir órdenes | Avance de las órdenes, colaboradores y envíos. |
| Detalle de orden | Conteo por producto, edición, impresión y envío. |
| Conteo libre | Contar productos sin orden (depósito obligatorio). |
| Resumen del conteo | Revisar sobrantes/faltantes antes de enviar. |
| Aprobar reportes | Revisar, aprobar o devolver, y descargar PDF. |
| Resolver conflictos | Definir la cantidad oficial ante diferencias. |
| Historial y estado · *Por contar* | Qué productos faltan por contar. |
| Historial y estado · *Conteos* | Historial real de lo que ya se contó. |
| Historial y estado · *Reportes* | Archivo de reportes emitidos. |
| Configuración | Perfiles supervisores y frecuencias de reconteo. |

## Diseño del módulo (sistema `mf-*`)

Todas las pantallas del módulo comparten un solo sistema visual, definido en
`app/product_counter/static/css/counter.css` con alcance estricto en
`.pc-module-page` (la clase que `base.html` pone en el `<body>` solo para este
módulo). Los estilos usan el prefijo `mf-*` y sus variables `--mf-*`
(`--mf-bg`, `--mf-surface`, `--mf-ink`, `--mf-line`, `--mf-primary`, más los
tonos semánticos `--mf-ok`, `--mf-warn`, `--mf-danger`, `--mf-info`), que se
redefinen en modo oscuro.

Funciona en claro y en oscuro (Bootstrap 5.3) y en celular, tablet y
escritorio. La tipografía es **Inter** para texto y **JetBrains Mono** para
códigos y cantidades (`mf-mono`), con cifras tabulares.

### Contenedores

- `mf-shell` — ancho normal de las pantallas.
- `mf-shell--focus` — vista de un solo foco (asistente de crear orden).

### Barra superior y avisos

No hay barra de ruta (breadcrumbs) en ninguna pantalla. La barra `mf-topbar`
muestra un enlace **"← …"** contextual (`mf-back`) que cambia según la
pantalla: desde el detalle de una orden lleva a *Órdenes*, desde un reporte a
*Reportes*, desde un conflicto a *Conflictos*, desde el detalle de un
producto a *Historial*, desde el resumen a *Conteo libre* y en el resto a
*Inicio*. A la derecha queda la placa de rol (`mf-role`); en el panel muestra
el período.

Los mensajes flash se dibujan como **avisos emergentes** (`mf-toasts` /
`mf-toast`), con botón de cierre. No son alertas de Bootstrap.

### Barra inferior

`mf-tabbar` fija en la zona del pulgar (celular y tablet) con accesos
rápidos: *Inicio*, *Órdenes*, *Contar*, *Historial* y *Más*. En escritorio
queda oculta.

### Cabecera de vista

`mf-head` con `mf-title`, `mf-sub` (período y contexto) y, a la derecha, las
acciones. En el panel, las opciones del supervisor van en un menú de tres
puntos (`mf-icon-btn`) con *Configuración*, *Editar período* y *Cerrar
período*.

### Panel

- Cabecera con título y período, y barra fina de avance (`mf-bar-thin` /
  `mf-bar-thin__fill`).
- Cuadrícula de tarjetas (`mf-panel-grid`, con `mf-panel-grid--3` en el panel
  del supervisor): título (`mf-tile__title`), descripción (`mf-tile__desc`) e
  insignia de pendientes (`mf-tile__badge`, coloreada según estado); la
  tarjeta principal usa `mf-tile--lead`. Acciones del supervisor: *Crear
  orden*, *Conteo libre*, *Seguir órdenes*, *Resolver conflictos*, *Aprobar
  reportes*, *Historial y estado*. Acciones del contador: *Mis órdenes*,
  *Conteo libre*, *Mis reportes*, *Historial y estado*.
- El resumen del período (reportes pendientes y últimos cambios) vive en una
  caja `mf-surface`.

### Pestañas, filtros y métricas

- **Pestañas** (`mf-tabs` / `mf-tab`, con `is-active`) para moverse entre las
  tres vistas de *Historial y estado*.
- **Buscador pegajoso** (`mf-searchbar`): caja de búsqueda con botón de
  escáner (`mf-scan-btn`) y gatillo **Filtros** (`mf-filter-trigger`) que
  abre un bottom sheet con los filtros secundarios. El gatillo muestra un
  punto con el número de filtros activos (`mf-filter-trigger__dot`).
- **Filtros por chips** (`mf-chips` / `mf-chip`, con `mf-chip__n` para el
  conteo). El chip activo se resalta con `is-active`.
- **Métricas** en una línea (`mf-metrics`), solo números y etiquetas.

Nota técnica: el `<form>` de filtros envuelve la barra y el bottom sheet.
La barra es `sticky` con `z-index: 15` y, si el sheet quedara dentro, su
`z-index: 1055` quedaría contenido en ese contexto de apilamiento mientras el
fondo `.modal-backdrop` (1050, en el `body`) se dibujaría encima y se comería
todos los clics del panel. Con el form por fuera, el sheet escapa al contexto
raíz y recibe los clics correctamente.

### Listas, tablas y estados

- Filas compactas (`mf-row`, con `mf-row__main`, `mf-row__name`,
  `mf-row__meta` y `mf-row--tap` para filas navegables) dentro de una caja
  (`mf-surface`, con `mf-list` y paginación al pie).
- Estados con punto de color (`mf-dot-tag` + `--ok` / `--warn` / `--danger` /
  `--info`).
- Tablas (`mf-table`) para los detalles por producto.
- Estados vacíos en `mf-empty`.
- Texto secundario: `mf-muted`, `mf-faint`, `mf-note`; colores semánticos
  `mf-ok`, `mf-warn`, `mf-danger`, `mf-info`.

### Controles

- Botones `mf-btn` (variantes `--primary`, `--soft`, `--ghost`, `--danger`,
  tamaños `--sm`/`--lg`) e `mf-icon-btn` para iconos.
- Campos `mf-input`, `mf-select` y `mf-underline` (el del nombre del
  inventario, con subrayado).
- Opciones seleccionables con radio personalizado (`mf-choice-row` con
  `mf-radio-ring`: depósito, responsable, colaboradores).
- Botones y campos táctiles, sin desbordes horizontales en celular.

### Conteo de productos

- El detalle de un producto se abre en una **hoja inferior** (`mf-sheet`) que
  en celular queda pegada al borde inferior.
- Incluye la pantalla de lectura (`mf-pad__input`), los botones `−` y `+`
  (`mf-pad__btn`), los atajos rápidos (`mf-add-chips` / `mf-add-chip`):
  `+1`, `+6`, `+12`, `+24` y `=Sist`, más la fila de conteo por lote
  (`mf-tally-row`) y la telemetría del producto (`mf-telemetry`).
- Al guardar, la hoja se cierra sola para dejar la lista disponible y
  continuar con el siguiente producto.

## Historial y estado

Esta pantalla agrupa tres vistas con pestañas:

| Pestaña | Qué muestra |
|---|---|
| **Por contar** | Qué productos faltan por contar según su frecuencia. |
| **Conteos** | El historial real de lo que ya se contó. |
| **Reportes** | El archivo de reportes emitidos. |

### Por contar

Lista los productos del catálogo con su estado de conteo: **Nunca contado**,
**Vencido**, **Por vencer** o **Al día**, junto con la fecha del último conteo.
Arriba hay chips de filtro con el conteo de cada estado.

El botón **Contar ya** abre el conteo de ese producto.

### Conteos

Muestra el **catálogo** del período y depósito seleccionados con el estado de
conteo de cada producto, una fila por producto:

- Estado **Contado** o **Pendiente** (`mf-dot-tag`) con la fecha del último
  conteo.
- Producto, código y departamento.

Arriba, métricas con *contados*, *pendientes* y *total*, y chips de filtro
**Todos** / **Contados** / **Pendientes**.

Filtros: período, depósito, usuario, departamento y búsqueda por texto. Al
abrir, el filtro de usuario es **el usuario en sesión**; el desplegable
permite ver a otra persona o "Todos los usuarios".

Al tocar una fila se abre el detalle del producto con todos sus conteos del
período (fecha, usuario, cantidad y diferencia contra Chrystal).

### Reportes

Archivo de reportes emitidos, con filtros por período, depósito y estado, y
descarga del PDF.

## Crear orden: asistente de 6 momentos

La pantalla **Crear orden** (solo supervisor) es un asistente de 6 pasos, un
momento a la vez, con meta de paso (`mf-wiz-step-meta`: "Paso 1 de 6 · …" y
porcentaje) y barra de progreso (`mf-bar-thin` / `mf-bar-thin__fill`). Cada
paso es una sección `mf-wiz-step` con auto-avance y las acciones viven en un
dock inferior (`mf-action-dock`) en la zona del pulgar:

1. **Escoge el depósito** — opciones `mf-choice-row` con `mf-radio-ring`.
2. **Selecciona al responsable** — lista filtrable; un solo usuario.
3. **Colaboradores** — opcional, lista filtrable; el responsable se oculta para
   no duplicarlo. El botón dice "Omitir" si no eliges a nadie.
4. **Selecciona los productos** — buscador y filtro por departamento, carrito
   acumulativo (panel lateral) y botón **Seleccionar todo**, que agrega todos
   los códigos que coinciden con el filtro, **sin el límite de 60** del listado
   visible.
5. **Nombre del inventario** — campo con subrayado (`mf-underline`) y
   sugerencias en chips.
6. **Generar orden** — resumen con un botón "Cambiar" por dato que regresa al
   paso correspondiente.

Al confirmar se envían los mismos campos de siempre (`name`, `store_code`,
`assigned_to`, `collaborators`, `products`), de modo que la lógica de creación
no cambió.

## Gestión de una orden

Desde el detalle de la orden el supervisor puede:

- **Cambiar el nombre** de la orden.
- **Agregar productos** por código (varios a la vez, separados por coma o salto
  de línea) y **quitar** los que aún no tengan conteos. Un producto ya contado
  no se elimina, para conservar quién lo contó y con qué cantidad.
- **Agregar y quitar colaboradores**.
- **Imprimir** la hoja de trabajo con productos, depósito, asignatario, cantidad
  física registrada, observaciones y las firmas del supervisor y del contador.

Reglas de acceso:

- Un contador solo ve las órdenes asignadas a su usuario o donde el supervisor
  lo agregó como colaborador. No hay una lista de órdenes "disponibles" ni forma
  de unirse por cuenta propia.
- Los colaboradores pueden registrar conteos; **el envío al supervisor queda a
  cargo del contador asignado o de un supervisor**.
- Al guardar un conteo de orden, el contador puede anotar una **observación**
  opcional; se incluye en la impresión.
- La búsqueda de productos es instantánea; Enter dentro del buscador no crea la
  orden.

## Depósito obligatorio en el conteo

- **"Contar ya"** (desde *Por contar*) siempre limpia el depósito previo de la
  sesión y vuelve a preguntarlo antes de mostrar existencias, para no contar
  contra un depósito anterior.
- La pantalla de selección indica el operador en sesión y, si vienes de
  "Contar ya", el producto exacto que vas a contar.
- Desde el panel, *Conteo libre* entra con `?reset_store=1` y fuerza la elección
  del depósito.
- El depósito elegido queda fijado para el resto de la sesión y se puede cambiar
  desde el botón **Cambiar depósito**.

## Acceso desde Inventario

El panel **Operaciones de inventario** fue mejorado y ahora agrupa 14 módulos
por secciones. Incluye la tarjeta **Contador de productos (nuevo)** con la
insignia “Nuevo”, además del contador clásico.

También se agregaron accesos a:

- Listado de productos.
- Bultos por orden.
- Examen de recolección.

El panel tiene buscador para encontrar módulos rápidamente.

## Datos que guarda el módulo

Las tablas propias están en el esquema `toolbox`:

- `product_counter_settings`: perfiles y frecuencia global.
- `product_counter_frequencies`: excepciones de frecuencia por departamento o producto.
- `product_counter_periods`: períodos de conteo.
- `product_counter_period_edits`: historial de cambios manuales a períodos.
- `product_counter_orders`: órdenes.
- `product_counter_order_items`: productos de cada orden.
- `product_counter_order_collaborators`: colaboradores.
- `product_counter_counts`: conteos registrados.
- `product_counter_conflicts`: diferencias pendientes de resolver.
- `product_counter_reports`: reportes enviados y revisados.

Las tablas se crean al iniciar la aplicación. No se modifican las tablas del
esquema `public` del ERP.

## Archivos principales

| Archivo | Qué contiene |
|---|---|
| `app/product_counter/routes.py` | Rutas y permisos de las pantallas. |
| `app/product_counter/services/product_counter_service.py` | Reglas de conteo, períodos, conflictos, reportes y ajustes. |
| `app/product_counter/templates/product_counter/` | Pantallas del módulo. |
| `app/product_counter/static/css/counter.css` | Sistema visual del módulo (prefijo `mf-*`). |
| `app/models.py` | Modelos del módulo. |
| `app/inventory/templates/index.html` | Panel mejorado de Operaciones de inventario. |

## Validaciones hechas

Se verificó:

- Compilación de la aplicación.
- Creación automática de las tablas del módulo.
- Conteos libres, órdenes, conflictos, reportes y permisos por rol.
- Frecuencia global, por departamento y por producto.
- Prioridad producto → departamento → global.
- Creación, eliminación y consulta de excepciones de frecuencia.
- Protección y auditoría al editar períodos.
- Cierre bloqueado con reportes pendientes.
- Pantallas en tamaños de celular, tablet y escritorio sin desbordes.
- Panel de Inventario con 14 accesos y buscador funcionando.
- Barrida completa de las rutas del módulo en 200, con supervisor (02) y
  contador (06).
- Wizard de crear orden: los 6 momentos, la validación paso a paso, el
  resumen con "Cambiar" y el envío con los campos esperados por el backend.
- "Seleccionar todo" sin límite (devuelve el total del catálogo filtrado, no 60).
- "Contar ya" obliga a elegir depósito antes de mostrar existencias.
- Sistema visual plano revisado en claro y oscuro, y en celular/tablet/escritorio
  sin desbordes.
- **Historial de conteos** (pestaña *Conteos*): catálogo con estado
  Contado/Pendiente y fecha del último conteo; métricas de contados,
  pendientes y total; chips Todos/Contados/Pendientes; filtros por período,
  depósito, usuario (por defecto el de sesión), departamento y búsqueda; el
  detalle de cada producto se abre al tocar su fila.
- **Filtros de los listados**: el bottom sheet recibe los clics por encima
  del fondo (el `<form>` envuelve la barra para que el sheet escape de su
  contexto de apilamiento); *Aplicar* navega con los parámetros en la URL y
  el buscador HTMX mantiene todos los filtros.
- Gestión de orden: cambiar nombre, agregar/quitar productos y colaboradores,
  todo restringido a supervisor.
- Las 50 rutas del módulo responden 200 con supervisor (02) y contador (06);
  el único 302 observado es un contador abriendo el conflicto de una orden que
  no le pertenece, que es lo correcto.

## Pendiente externo

Solo queda por definir con el equipo que maneja Chrystal el proceso oficial
para cancelar o reemplazar operaciones pendientes de un reporte devuelto.
Hasta tener ese proceso, el bloqueo actual debe mantenerse.
