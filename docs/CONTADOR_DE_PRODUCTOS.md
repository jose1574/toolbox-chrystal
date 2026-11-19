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
- **Contador:** realiza conteos libres o asignados, se une como colaborador a
  órdenes disponibles y envía sus reportes.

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

- El contador elige el depósito.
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
haya enviado.

Las órdenes se editan desde su detalle:

- El supervisor puede agregar códigos de productos o quitar productos que aún
  no tengan conteos.
- Un producto con conteos no se elimina para conservar quién lo contó y qué
  cantidad registró.
- Un contador solo ve las órdenes asignadas a su usuario o aquellas donde el
  supervisor lo agregó como colaborador. Las órdenes no se ofrecen a otros
  usuarios para unirse por cuenta propia.
- Los colaboradores pueden registrar conteos; el envío al supervisor queda a
  cargo del contador asignado o de un supervisor.
- Crear órdenes y consultar el **Historial de órdenes** son pantallas distintas.
  El historial permite revisar todos los períodos y filtrar por período, estado
  o nombre/código.
- Desde el detalle se puede imprimir una hoja de trabajo con los productos,
  depósito, asignatario, cantidad física registrada, observaciones y las firmas
  del supervisor y del contador.
- Al guardar un conteo de orden, el contador puede registrar una observación
  opcional; esta se incluye en la impresión.
- La búsqueda de productos al crear una orden es instantánea; presionar Enter
  dentro de ese buscador no crea la orden.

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

## Productos por contar y frecuencia

La pantalla **Por contar** muestra qué productos necesitan un nuevo conteo.

Cada producto puede aparecer como:

- **Nunca contado**
- **Vencido**
- **Por vencer**
- **Al día**

El botón **Contar ya** abre directamente el conteo de ese producto. Si todavía
no se eligió depósito, primero lo solicita y luego abre el producto.

Al guardar un conteo, el panel se cierra para dejar la lista disponible y
continuar con el siguiente producto.

Los listados del módulo aplican la búsqueda mientras se escribe y los filtros
por lista se aplican al seleccionarlos; no requieren botones adicionales de
buscar o filtrar.

## PDFs de reportes

El PDF de un reporte incluye todos los productos del conteo, incluso cuando una
descripción o el nombre del contador requiere varias líneas. Para reportes
largos, continúa el detalle en páginas adicionales y conserva los datos de
operaciones, participantes y aprobación.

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
| Panel | Resumen de período, avisos, acceso rápido y cierre/edición de período. |
| Inventario libre | Contar productos sin orden. |
| Órdenes | Crear, asignar, contar y enviar órdenes. |
| Conflictos | Resolver diferencias entre conteos. |
| Reportes | Revisar, aprobar, devolver y descargar PDF. |
| Por contar | Ver productos vencidos o próximos a contar. |
| Historial | Consultar conteos y reportes anteriores. |
| Configuración | Perfiles supervisores y frecuencias de reconteo. |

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

## Pendiente externo

Solo queda por definir con el equipo que maneja Chrystal el proceso oficial
para cancelar o reemplazar operaciones pendientes de un reporte devuelto.
Hasta tener ese proceso, el bloqueo actual debe mantenerse.
