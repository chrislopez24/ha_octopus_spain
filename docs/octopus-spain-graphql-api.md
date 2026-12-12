# Octopus Energy España y Kraken GraphQL

Referencia del comportamiento de `octopus_spain` 0.1.0. Las operaciones que se envían a Kraken están en [graphql_queries.py](../custom_components/octopus_spain/graphql_queries.py). La integración consume el endpoint español `https://api.oees-kraken.energy/v1/graphql/`. Kraken publica una [guía de GraphQL](https://developer.oees-kraken.energy/guides/graphql/api-basics/) y una [referencia de errores](https://docs.oees-kraken.energy/graphql/reference/error-codes/). Los permisos y algunos campos dependen del producto.

## Sesión y suministro

La entrada de Home Assistant contiene el correo, la contraseña y las referencias internas de cuenta, propiedad, contrato y libro contable. Los tokens de acceso y renovación viven solo en memoria. Si Kraken rechaza el token de renovación se usa la contraseña. Si el acceso vuelve a fallar, Home Assistant solicita reautenticación y se detiene el temporizador de la entrada.

`ViewerSupplies` busca las propiedades con un contrato eléctrico activo y un libro `SPAIN_ELECTRICITY_LEDGER`. Una entrada representa una combinación de cuenta y propiedad. Se comprueba de nuevo al arrancar, al cambiar el día en Madrid y al forzar una actualización. La renovación puede cambiar el contrato dentro de esa propiedad. Si desaparece, la integración rechaza el cambio a otro suministro.

Una cuenta puede tener varias propiedades. Los datos de facturación pueden ser comunes a varias de ellas. Cuando hay varios libros eléctricos, se consulta la relación de contratos de cada libro y se exige una coincidencia única. Si una propiedad tiene varios contratos eléctricos activos, se omite para evitar confundir los suministros. Los identificadores abreviados se usan para enlazar entidades y documentos, nunca como credenciales.

## Operaciones en uso

| Operación | Cuándo se llama | Datos procesados |
| --- | --- | --- |
| `obtainKrakenToken` | Inicio de sesión o renovación | Token y caducidad |
| `ViewerSupplies` | Alta, reconfiguración y comprobación del suministro | Cuenta, propiedad, contrato eléctrico y referencias de facturación |
| `Agreement` | Revisión completa | Producto, vigencia, precios y parámetros de Sun Club |
| `LedgerAgreements` | Solo para cuentas con varios libros eléctricos | Contratos vinculados a cada libro |
| `BillingInfo` | Revisión completa | Saldo y último extracto del libro eléctrico seleccionado |
| `Bills` | Revisión completa o `get_invoices` | Metadatos de 12 facturas por defecto, ampliables a 24 |
| `Bill` | Descarga o acción de documento | Enlace temporal de una factura conocida |
| `AccountCreditsQuery` | Revisión completa | Abonos desde el 1 de enero de hace cinco años, agrupados por motivo |
| `SolarWallet` | Revisión completa y cada hora si está activo | Saldo y relaciones con referencias abreviadas |
| `KrakenFlex` y `KrakenFlexDispatches` | Revisión completa y cada hora si hay dispositivo | Elegibilidad, estado y cargas previstas según permisos |
| `getAccountMeasurements` | Comprobación horaria o `get_measurements` | Consumo de importación diario u horario de la propiedad elegida |

La sesión HTTP es la compartida por Home Assistant. Hay un máximo de tres consultas simultáneas por cliente y un límite de 30 segundos por petición GraphQL, incluida la lectura del cuerpo. Se agrupan las renovaciones concurrentes. Tras un límite de peticiones se respeta el valor en segundos de `Retry-After` o un minuto por defecto. Los mensajes de error del servidor no se trasladan literalmente a los registros.

## Sondeo y caché

1. El primer sondeo obtiene el suministro, tarifa, facturación, productos opcionales y mediciones. Se programan revisiones completas en las franjas de seis horas que empiezan a las 00:00, 06:00, 12:00 y 18:00 de Madrid.
2. En las horas intermedias se consultan las filas diarias. Si el periodo es el mismo, la descarga anterior está completa y coinciden las filas con sus repeticiones, se reutiliza el desglose horario. Las correcciones horarias que no alteran las lecturas diarias se detectan en la siguiente revisión completa.
3. Los fallos parciales se identifican en `stale_sections`. Cuando hay datos anteriores válidos para ese grupo se conservan hasta el siguiente intento. Un producto sin permisos se distingue de una caída de red. Una actualización manual solicita todas las secciones.
4. Si el usuario desactiva el sondeo automático, se mantienen los cambios de hora y fecha de las entidades que dependen del reloj. Se siguen permitiendo las acciones manuales.

[El coordinador de Home Assistant](https://contributors.home-assistant.io/core/integrations/fetching-data/) comparte los datos entre entidades. La comparación de resultados omite la duración de la consulta. Los tiempos se publican en diagnósticos. El historial conserva los estados y excluye las listas voluminosas mediante [atributos no registrados](https://contributors.home-assistant.io/architecture/core/history/).

## Mediciones y costes

La ventana del panel abarca los 35 días anteriores a la medianoche de Madrid de hoy. Las acciones usan las fechas solicitadas, con inicio incluido y fin excluido. La paginación avanza mediante `endCursor` y se detiene si el cursor se repite. Hay límites de 10 000 filas por conexión de mediciones y 5 000 transacciones de crédito. Revisa `truncated` y `hourly_truncated` antes de interpretar el total de una consulta larga.

| Campo | Cómo se interpreta |
| --- | --- |
| `points_count`, `total_count` | Filas utilizadas y total comunicado por Kraken. Varios registros pueden cubrir el mismo día. |
| `complete_days_count`, `last_7_days_count`, `last_31_days_count` | Fechas locales completas con lecturas válidas. Las medias dividen entre los días presentes en la ventana. |
| `series.daily` | Un registro por fecha con `kwh` y, cuando existe, `cost_eur`. Las series semanales, mensuales y anuales se limitan al intervalo consultado. |
| `period_series` y `hourly_period_series` | Desglose calculado con lecturas horarias. Se mantienen ambos nombres por compatibilidad. |
| `incomplete_hourly_days` | Días que carecen de desglose horario conciliado. Se tolera hasta 1 Wh de diferencia con el total diario. |
| `series_by_date` | Costes estimados para días completos cubiertos por la tarifa y conciliados. En la entidad de series el atributo se llama `estimated_cost_series_by_date`. |
| `api_cost_days_count` y `estimated_cost_days_count` | Cobertura de cada fuente de costes. Un total con menos días de cobertura es parcial. |

La suma diaria incluye filas idénticas si representan periodos distintos. Se aceptan días de 23 o 25 horas. El calendario de [periodos 2.0TD](https://www.boe.es/buscar/act.php?id=BOE-A-2020-1066#a7) usa los festivos de fecha fija aplicables por el [artículo 45](https://www.boe.es/buscar/act.php?id=BOE-A-1983-20906#art45) y el 6 de enero. No se aplican festivos locales, trasladados o móviles.

Los importes monetarios recibidos en céntimos se convierten a EUR. Para los [costes estimados de Kraken](https://developer.oees-kraken.energy/graphql/reference/objects/estimatedmoneytype/) se prioriza `CONSUMPTION_COST` y se usa un desglose completo de `TOU_BUCKET_COST` si corresponde. Se excluyen costes fijos para evitar sumarlos dos veces. El coste diario de la API usa `costInclTax` cuando está disponible. Los precios unitarios del producto se leen directamente a seis decimales.

La estimación local aplica los términos de energía por hora sin impuestos ni potencia. Un término único se aplica a los tres periodos. Si hay tres se interpretan en orden P1, P2, P3. Se descartan estimaciones de días sin cobertura completa del [contrato](https://developer.oees-kraken.energy/graphql/reference/objects/agreement/). La promoción [Sun Club](https://octopusenergy.es/sun-club) solo se aplica si el código o los parámetros del producto la confirman. Las estimaciones pueden diferir de la factura final.

## Documentos y privacidad

La consulta periódica de facturas omite `pdfUrl`. El identificador abreviado se resuelve en la caché del cliente. El listado permite hasta 24 referencias. Solo el usuario con permiso de lectura sobre el sensor de facturas puede solicitar su documento desde la interfaz.

La ruta `/api/octopus_spain/invoice/{invoice_id_hash}` exige autenticación de Home Assistant. El servidor comprueba el origen HTTPS del enlace de Kraken, desactiva las redirecciones y verifica la firma PDF y un máximo de 10 MiB. El documento se entrega como adjunto con `Cache-Control: private, no-store`. Las acciones de documento conservan la respuesta con enlace temporal por compatibilidad con automatizaciones.

Los diagnósticos contienen recuentos, duración, estado del último sondeo, cambio de contrato y secciones pendientes. Consulta [CONTRIBUTING.md](../CONTRIBUTING.md) para reproducir los casos sin datos privados.
