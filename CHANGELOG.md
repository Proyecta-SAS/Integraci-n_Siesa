# Changelog

## 0.7.4 - 2026-12-28

- La hoja «Subir pagos» carga de una: muestra la última tabla guardada en la pestaña mientras llegan los datos frescos.
- Los catálogos de Alegra se actualizan por detrás; abrir la hoja ya no espera a Alegra.

## 0.7.3 - 2026-12-28

- «Filas por corregir» muestra cada aviso como un ítem; al hacer clic lleva a la celda que hay que corregir.

## 0.7.2 - 2026-12-28

- Se quita «Resumen» del menú de Siesa; al iniciar sesión se entra a Inicio y la tarjeta de Siesa abre «Subir pagos».
- Una fila vacía o con solo la cantidad 1 ya no muestra alerta ni cuenta en «Filas» ni en «Filas por corregir».

## 0.7.1 - 2026-12-28

- Los pagos que se envían a Alegra ya no llevan el comentario «sin comentario»; solo queda «Registrado desde Avanzar Services».

## 0.7.0 - 2026-12-28

- Nuevo «Subir pagos Beta» en Siesa Alianza: la misma hoja tipo Excel de Alegra (11 columnas del pago) que valida y envía a Siesa con el proceso del módulo actual; lo cargado queda en «Pagos registrados». El módulo «Subir pagos» de Siesa no cambia.
- Menú: primero Alegra (Alianza, Lidera, Prosperar, Antiguo) y debajo Siesa (Alianza, Lidera, Prosperar, Antiguo); Siesa Lidera, Prosperar y Antiguo muestran el aviso de desactivada.
- Hoja más limpia: filas tipo cebra, más espacio, bordes suaves y encabezado sin la fila de letras (el nombre de la columna la selecciona).
- El estado de cada fila pasa al inicio, junto al número y siempre visible: ✓ lista, ⚠ con avisos, ✕ rechazada, ! por revisar; al pasar el mouse dice qué falta.
- Nuevo panel «Filas por corregir» debajo de la hoja: cada fila con avisos y lo que le falta; un clic lleva a la fila.

## 0.6.9 - 2026-12-28

- «Enviar a Alegra» pasa abajo de la hoja, en una barra propia que dice cuántos pagos están listos, los totales de ingresos y egresos, y por qué el botón está apagado.
- Alegra Antiguo queda desactivada temporalmente: al hacer clic aparece un aviso y no se abren sus páginas.

## 0.6.8 - 2026-12-28

- «Subir pagos» tiene menú de clic derecho como Google Sheets: cortar, copiar, pegar, insertar filas encima o debajo, eliminar filas, borrar los datos de la fila y filtrar por columna.
- El orden de las filas se guarda (al insertar una fila en medio, queda en su lugar al recargar).
- Filtro por columna con búsqueda y conteo por valor; la barra del filtro dice cuántas filas se ven y permite quitarlo.
- Botones con íconos, agrupados y más separados.
- Nueva guía «¿Cómo subir pagos?» con los pasos y la lista de atajos de Excel.

## 0.6.7 - 2026-12-28

- «Subir pagos» abre con 50 filas.
- Más atajos de Excel: Ctrl+Enter (llena la selección), Ctrl+R, Ctrl+D desde la fila de arriba, Ctrl+; (fecha de hoy), Ctrl+' (copia la celda de arriba), Ctrl+Espacio / Shift+Espacio, RePág / AvPág, y Enter / Tab recorren el rango seleccionado.
- Clic en las letras, números de fila o la esquina selecciona columnas, filas o toda la hoja.
- Cuadrito de relleno: arrastrarlo rellena abajo o a la derecha (fechas, números y «Pago 1» siguen la serie; con Ctrl solo copia); doble clic rellena hasta el final.

## 0.6.6 - 2026-12-24

- «Importar Excel» acepta la plantilla descargada: la columna «Tipo» (contacto nuevo) ya no se confunde con «Tipo de transacción».

## 0.6.5 - 2026-12-24

- «Subir pagos» funciona como Excel: columnas con letras y filas numeradas, alto fijo (lo que se escribe no agranda la celda) y el «Estado» en una sola línea con el detalle al pasar el mouse.
- Selección con el mouse o con Shift + flechas; Ctrl+C, Ctrl+X y Ctrl+V (también desde y hacia Excel), Supr, Ctrl+Z / Ctrl+Y, Ctrl+A, Ctrl+D, F2 o doble clic para editar, Enter baja y Tab avanza. Escribir sobre una celda reemplaza su contenido.
- La hoja abre siempre con 25 filas y agrega más al llenar la última.
- «Importar Excel» (.xlsx o .csv) carga los pagos en la hoja para revisarlos antes de enviar; «Descargar plantilla» trae las columnas en orden. Se puede seguir digitando a mano.
- Una fila guardada que se deja vacía se elimina sola.

- El aviso y el botón «Actualizar catálogos desde Alegra» son independientes por empresa: la carga de contactos de una empresa ya no bloquea ni tapa la de otra.
- Al abrir o recargar «Subir pagos» se ve el avance de la carga de contactos de esa empresa si sigue corriendo.
- «Actualizar catálogos desde Alegra» también trae los municipios de la pestaña «ID» de la hoja, que no están en la API de Alegra.

## 0.6.4 - 2026-12-23

- Con conexión real, las cuentas contables (conceptos), las cuentas bancarias y los centros de costos se traen solos de Alegra al abrir «Subir pagos», como máximo cada 10 minutos. Así una cuenta creada en Alegra aparece sola en la lista. Solo se escribe y se audita cuando algo cambia.

## 0.6.3 - 2026-12-23

- El token de Alegra se acepta aunque se pegue con comillas, espacios, saltos de línea, «Bearer» o «ALEGRA_API_TOKEN_X=».
- Si falta la conexión, «Subir pagos» explica qué variable falta o por qué el token no sirve, sin mostrar su valor.

## 0.6.2 - 2026-12-23

- Se retira el «Activador Make» de Alegra: sale del menú de cada empresa, se quita su página y /alegra lleva a Inicio. Los pagos de Alegra se suben desde «Subir pagos» de cada empresa.

## 0.6.1 - 2026-12-23

- Siesa Alianza queda como Alegra: el menú muestra solo «Subir pagos» y «Pagos registrados» (antes «Histórico de recibos»).
- Revisar Sheets, Preflight, Probar simulación y Activar Siesa pasan del menú a la página «Subir pagos», con el resultado y el detalle técnico en la misma página. /resultados e /integracion llevan a «Subir pagos».

## 0.6.0 - 2026-12-23

- Agrega el módulo de pagos Alegra para Antiguo, Lidera, Alianza y Prosperar, que reemplaza las hojas «ALEGRA - …» y los escenarios Make:
  - **Subir pagos**: una hoja con las mismas columnas (A:K y el bloque para crear contactos), listas con los catálogos de cada empresa y pegado desde Excel. Cada cambio se guarda y se valida solo.
  - **Enviar a Alegra**: crea el contacto si la fila dice CREAR y registra el pago con el mismo cuerpo que usaba Make. Lo confirmado sale de la hoja; lo rechazado se queda con el error de Alegra.
  - **Por revisar**: si Alegra no confirma la respuesta, la fila queda bloqueada hasta revisarla en Alegra (volver a intentar o marcarla registrada con su número). Un contacto ya creado no se vuelve a crear.
  - **Pagos registrados**: búsqueda y filtros, con quién digitó, quién envió, lo que se envió y lo que respondió Alegra.
  - **Informe**: total registrado, recibos y promedio por recibo; recibos por mes en valor COP o cantidad, separados en ingresos y egresos.
- Catálogos: se importan de la pestaña «ID» de cada hoja y se conservan las cuentas agregadas con «Agregar cuenta contable» (nombre e ID, sin repetir ninguno de los dos).
- Agrega la página Inicio y el menú Alegra por empresa. El activador Make queda disponible en cada empresa mientras se migra.
- Roles **administrador**, **contabilidad** (digita y envía) y **digitador** (solo digita), con las empresas que puede abrir cada usuario. El servidor valida rol y empresa en cada solicitud, también en Siesa y en los activadores. El antiguo rol «usuario» pasa a contabilidad con todas las empresas.
- Credenciales de la API por empresa: `ALEGRA_API_EMAIL_<EMPRESA>` y `ALEGRA_API_TOKEN_<EMPRESA>` (ANTIGUO, LIDERA, ALIANZA, PROSPERAR). Sin ellas la hoja funciona, pero el envío queda deshabilitado. La vista local siempre simula el envío.

## 0.5.1 - 2026-12-18

- El modulo Usuarios crea cuentas con nombre, correo y contrasena (obligatorios; contrasena de 12 a 256 caracteres, escrita dos veces). La persona entra en /login con correo y contrasena y, si tiene cuenta en Avanzar Services con ese correo, tambien desde el portal.
- La lista muestra el nombre; las cuentas anteriores aparecen como "Sin nombre". La columna se agrega sola al iniciar.
- La cuenta superadmin@avanzarsoluciones.com del portal es administradora en Siesa en cada arranque (se crea si no existe). `SIESA_ADMIN_EMAILS` reemplaza esa lista.

## 0.5.0 - 2026-12-18

- Agrega los roles administrador y usuario. La cuenta inicial es administradora; en una base existente, si no hay ningun administrador activo, el arranque promueve solo a la cuenta inicial.
- Agrega el modulo Usuarios (`/usuarios`), visible solo para administradores: lista las cuentas (rol, tipo de acceso, estado, creacion y ultimo ingreso) y crea cuentas que entran unicamente con Avanzar Services.
- `GET /api/users` y `POST /api/users` validan sesion, rol, CSRF y origen; un usuario sin rol de administrador recibe 403 y `/usuarios` lo devuelve al resumen.
- Registra el ultimo ingreso de cada cuenta y agrega el comando `manage set-role`. Las columnas nuevas se agregan solas al iniciar, en PostgreSQL y SQLite.

## 0.4.1 - 2026-12-07

- Agrega `GET /logout` para el cierre de sesion global de Avanzar Services (Guia de integracion, Paso 5): borra solo la sesion local y su cookie, es idempotente, responde sin confirmacion y se puede cargar en iframe desde el origen del portal. No cierra la sesion de Keycloak ni redirige a su login.
- El boton interno "Salir" conserva `POST /api/auth/logout` con CSRF. Documenta la URL y el estandar en docs/integracion_sso_avanzar.md.

## 0.4.0 - 2026-12-01

- Integra el inicio de sesion con Avanzar Services (Keycloak, OIDC Authorization Code + PKCE S256) mediante `/portal/login`, `/auth/sso` y `/auth/callback`, con destino final fijo.
- Valida state ligado al navegador, nonce, firma RS256 contra el JWKS, issuer, audiencia, expiracion y correo verificado; canjea el codigo con `client_secret_basic`.
- Identifica a cada persona por issuer + sub; el correo verificado solo asocia una cuenta Siesa ya autorizada en el primer ingreso. No crea usuarios ni permisos.
- Permite mostrar Siesa en iframe unicamente desde el origen de `PORTAL_RETURN_URL`.
- Agrega los comandos `authorize-sso` y `deactivate-user`, y el boton "Ingresar con Avanzar Services" en la pantalla de login. El login con contrasena queda como respaldo del administrador.
- Documenta la configuracion en docs/integracion_sso_avanzar.md. Las pruebas simulan Keycloak sin red ni credenciales reales.

## 0.3.1 - 2026-11-17

- Separa Antiguo, Lidera, Alianza y Prosperar en paneles individuales: cada opción muestra únicamente la tarjeta de su cuenta y su nombre en el encabezado.
- Amplía las tarjetas para aprovechar el ancho y la altura disponibles, con contorno negro, textos y botón de activación más grandes.
- Conserva la cuenta seleccionada al recargar, navegar con atrás/adelante o abrir un enlace directo; actualiza la selección del menú lateral.
- Mantiene la confirmación, la espera independiente de 15 minutos, la sesión y los webhooks configurados mediante variables de entorno.
- Verifica los cuatro paneles en escritorio, móvil y tema oscuro, además de la correspondencia de los destinos con transporte interceptado y sin activaciones externas.

## 0.3.0 - 2026-11-13

- Integra las cuatro cuentas Alegra (Antiguo, Lidera, Alianza y Prosperar) en un módulo separado de Siesa, con la misma sesión y protección CSRF.
- Conserva el payload original de los activadores y configura los cuatro webhooks HTTPS mediante variables de entorno del servidor.
- Persiste una espera de 15 minutos por cuenta en la base de datos y evita dos envíos simultáneos, incluso entre sesiones diferentes.
- Comparte navegación, configuración y temas; incorpora la marca vectorial Integración Siesa con el estilo corporativo de SAI Cartera.
- Conserva el procesamiento de pagos, preflight, seguimiento de lotes e histórico Siesa. La entrada a Alegra no consulta Sheets.
- Añade una demostración local aislada con pagos de ejemplo y activaciones simuladas, además de pruebas de transporte, concurrencia, sesión y CSRF.
- Documenta las conexiones reales pendientes de configurar en docs/integracion_alegra.md. No incluye credenciales ni activa servicios externos durante las pruebas.

## 0.2.7 - 2026-11-09

- Procesa los envios reales en segundo plano y responde HTTP 202 para evitar que un lote largo dependa de la conexion de cinco minutos del navegador.
- Muestra el avance y recupera el ultimo resultado al volver a abrir el modulo; los errores de seguimiento reintentan consultas sin volver a enviar.
- Guarda el lote en el volumen y permite una sola activacion por fuente, devolviendo el mismo lote ante solicitudes simultaneas.
- Detecta lotes interrumpidos por reinicio y conserva el pago en curso como sin confirmar antes de llamar a Siesa, para exigir conciliacion antes de reintentar.
- Escribe el estado de forma atomica y evita que una simulacion sobrescriba confirmaciones de un envio concurrente.
- Verifica activaciones simultaneas, progreso, recuperacion de resultados, perdida de conexion y corte durante la llamada al ERP con pruebas simuladas, sin envios reales.

## 0.2.6 - 2026-11-06

- Envia cada fila de pago pendiente aunque coincida con otra, sin exigir una nota diferente.
- Muestra `Posible duplicado` en el panel, el resultado de la activacion y la bitacora; el aviso no bloquea el envio a Siesa.
- Identifica por separado cada ocurrencia, conserva la llave historica de la primera y evita reenviar los recibos ya confirmados.
- Prueba duplicados identicos, reintentos, pagos historicos, envio de una sola fila y nuevas ocurrencias agregadas a la hoja.

## 0.2.5 - 2026-11-05

- Muestra la nota de cada pago y las filas que coinciden, con instrucciones para distinguir dos pagos reales iguales mediante su referencia o nota.
- Consulta el estado persistente para mostrar los pagos ya registrados y calcular solo los nuevos recibos e importes pendientes en la revision y confirmacion del lote.
- Conserva la identidad de los pagos y los envios historicos; prueba dos notas distintas, reintentos, cambio de orden y recuperacion de un segundo pago omitido.
- Explica las respuestas de servidor sin JSON y pide consultar el estado antes de reintentar un envio que puede haber continuado.

## 0.2.4 - 2026-10-29

- Actualiza el conector vigente a `261128 - API_v2_ReciboCaja`, comunicado por soporte despues de confirmar que su prueba creo un recibo real en produccion.
- Sincroniza los valores predeterminados, mapeo, configuracion de ejemplo, pantalla y documentacion operativa. La URL completa productiva y los cuatro identificadores de entorno deben apuntar tambien a v2.
- Verifica que una respuesta exitosa sin numero de recibo quede confirmada y deduplicada, con numero vacio y referencia en la auditoria, sin inventar un consecutivo.
- Conserva las referencias por fecha y los importes simples de v0.2.3. La carga de soporte requiere conciliacion por referencia, tercero, valor y nota antes de reenviar la fila.

## 0.2.3 - 2026-10-29

- Adopta el ejemplo exitoso comunicado por soporte Siesa: ambas referencias usan la fecha del pago `AAAAMMDD`, sin hashes ni prefijo `RC`.
- Envia los importes como cadenas decimales simples, sin signo positivo ni ceros de relleno, conservando la precision decimal.
- Conserva la llave idempotente, el header `Idempotency-Key` y el estado de recibos confirmados.
- Agrega el JSON de soporte como muestra y pruebas locales de equivalencia, precision y deduplicacion. No constituye validacion de un envio real desde esta version.

## 0.2.2 - 2026-10-19

- Evita referencias de recibo que parezcan notacion cientifica en `F357_REFERENCIA`: usa el prefijo `RC` y 18 caracteres de la llave, dentro del limite de 20 caracteres.
- Conserva sin cambios la llave idempotente completa, las referencias bancarias, los importes y el estado persistente de recibos confirmados.
- Incluye pruebas con las diez llaves rechazadas por overflow el 19 de octubre y verifica que el cambio de referencia no reenvie recibos confirmados.
- Expone la version en `/health` y `/api/status`, y conserva la fecha/hora de los eventos en `/api/audit` para diagnosticar incidentes por ejecucion.

## 0.2.1 - 2026-10-15

- Agrega escritura opcional en Google Sheets mediante un webhook de Apps Script, con estados `Pendiente`, `Pendiente por corregir` y `Cargado`, numero de recibo, fecha, respuesta y motivo del error.
- Conserva inmediatamente cada envio confirmado y permite reparar su estado en Sheets sin reenviar el recibo. Las respuestas no confirmadas requieren conciliacion antes de reintentar.
- Verifica la fila de origen antes de escribir, conserva las columnas operativas e historicas y usa la hoja correspondiente a cada activador.
- Aisla las filas con fechas o valores invalidos y muestra los fallos de escritura en la consola y en la CLI. Las simulaciones no escriben en Sheets.
- Reconoce los rechazos informados por Siesa con `codigo` distinto de cero, incluso cuando el HTTP es exitoso.
- Incluye el webhook, su guia de configuracion y pruebas con transportes simulados y una hoja en memoria.

## 0.16.0 - 2026-09-11

- Cambia el flujo principal a `SIESA_RECIBO_FLUJO=otros_ingresos`.
- El payload deja de enviar `CxC` en ese modo, por lo que no cruza `FVE`.
- Completa otros ingresos con auxiliar `28050505` (`ANTICIPO POR IDENTIFICAR`).
- Ajusta la visual para mostrar `Otros ingresos 28050505` en vez de presentar `FVE` como cruce principal.
- Mantiene el modo `cartera` como compatibilidad si se requiere aplicar facturas despues.

## 0.13.0 - 2026-09-11

- Aclara el cruce operativo despues de la prueba QA: `RC` es el tipo del recibo creado, no del documento aplicado.
- El documento aplicado vuelve a salir del Google Sheets, por ejemplo `FVE-00000006-00`.
- El auxiliar aplicado vuelve a salir del Google Sheets; en la prueba manual exitosa se uso `13050501`.
- La visual vuelve a exigir tipo de documento cruce y auxiliar desde Sheets o variables `SIESA_*` de respaldo.

## 0.9.0 - 2026-09-10

- Agrega cruce dinamico de cartera desde columnas de Google Sheets.
- Permite `Documento cruce` completo como `FVE-00000006-00` o columnas separadas de tipo, consecutivo y cuota.
- Mantiene variables `SIESA_*` como respaldo para QA cuando el Sheets todavia no trae cruce por fila.
- Muestra en la visual si el cruce sale de Sheets, de `.env` o esta incompleto.
- Prepara despliegue Railway con `Procfile` y soporte de puerto dinamico `PORT`.
- Documenta evidencia QA desde Sheets: recibo `RC-00000007`, cliente `1000033853`, valor `$1,000`, fecha `2026-06-30`.

## 0.6.0 - 2026-09-09

- Valida envio real en QA del conector `142888 - API_v1_ReciboCaja` contra Apigee/Siesa.
- Agrega soporte para `client_id`, `client_secret`, `idEcoSistema` y URL completa del conector.
- Ajusta `F_CIA` separado de `idCompania` y agrega seccion `Final` exigida por el contrato Siesa.
- Formatea valores, consecutivos y cuota con los largos fijos requeridos por el Documentador.
- Mapea transferencia/consignacion temporalmente como `EFE` para desbloquear QA mientras Siesa confirma la parametrizacion bancaria `CG1`.
- Deja muestra QA `samples/siesa_qa_vargas.csv` validada en ERP como `RC-00000006` por $1,000 el 2026-06-30.
- Mantiene pendiente productivo el ruteo de las 4 fuentes Alegra/Make y la confirmacion de bancos para consignacion/transferencia.
## 0.2.0 - 2026-09-04

- Ajusta la visual para manejar solo la fuente `ALEGRA - ALIANZA JURIDICA AVANZAR`.
- Elimina selector de multiples companias Alegra de la consola.
- Actualiza documentacion para reflejar un unico Google Sheets operativo.
- Adapta el cliente HTTP al formato Siesa/Connekta con `Connikey`, `Connitoken`, `idCompania`, `idDocumento` y `nombreDocumento`.
- Agrega soporte de payloads por secciones `Inicial`, `ReciboCaja` y `Final`.
- Documenta como compartir el escenario Alegra/Make para replicar rutas, filtros y condicionales.
- Copia y analiza el blueprint Make `Alianza Juridica Avanzar`.
- Extrae reglas, rutas y catalogos Make/Alegra a JSON versionable.
- Agrega clasificacion de ruta operativa en la auditoria del sincronizador.

## 0.1.0 - 2026-09-04

- Crea base del Activador Siesa con identidad visual Avanzar.
- Agrega consola web local para companias, bandeja de pagos, estado API y trazabilidad.
- Implementa sincronizador Python para leer pagos desde CSV/Sheets, validar, mapear y enviar a Siesa HUB.
- Agrega configuracion del conector `142888 - API_v1_ReciboCaja`.
- Agrega scripts PowerShell para ejecucion manual y tarea programada.
- Documenta flujo equivalente a Alegra, mapeo de campos y plan QA/produccion.
- Incluye pruebas unitarias para lectura, validacion, mapeo y envio simulado.
