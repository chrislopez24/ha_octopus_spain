# Octopus Energy Spain para Home Assistant

[![Validación](https://github.com/chrislopez24/ha_octopus_spain/actions/workflows/validate.yml/badge.svg)](https://github.com/chrislopez24/ha_octopus_spain/actions/workflows/validate.yml)
[![Versión](https://img.shields.io/github/v/release/chrislopez24/ha_octopus_spain)](https://github.com/chrislopez24/ha_octopus_spain/releases/latest)

Consulta el consumo de tu suministro eléctrico en España, el precio de la energía, los créditos y las facturas desde Home Assistant. La integración usa la API de Kraken con las credenciales de Octopus Energy España. Es un proyecto de la comunidad y funciona en modo de lectura.

**Versión 0.1.0** · [Cambios](CHANGELOG.md) · [Tarjetas](#tarjetas-incluidas) · [Acciones](#acciones) · [Datos y cálculo](docs/octopus-spain-graphql-api.md)

## Instalar desde Marketplace

Se requiere Home Assistant 2025.1.0 o posterior. En versiones con [Marketplace](https://www.home-assistant.io/integrations/marketplace/#custom-repositories) la instalación se gestiona desde Home Assistant.

1. Abre **Ajustes → Marketplace**. Lee el aviso y conecta GitHub si te lo solicita.
2. Elige **Añadir desde enlace**, introduce `https://github.com/chrislopez24/ha_octopus_spain` y selecciona **Integración** si te pide el tipo.
3. En **Octopus Energy Spain**, instala la versión estable y reinicia Home Assistant Core.
4. Abre **Ajustes → Dispositivos y servicios → Añadir integración**, busca **Octopus Energy Spain** e inicia sesión.
5. Si tienes varios suministros, elige el correspondiente. Repite el alta para cada uno. Los selectores muestran referencias abreviadas para proteger tus datos.

Para instalar manualmente, descarga el [ZIP de la versión](https://github.com/chrislopez24/ha_octopus_spain/releases/latest), coloca la carpeta `custom_components/octopus_spain` dentro de tu directorio de configuración y continúa desde el reinicio. El archivo `manifest.json` debe quedar en `/config/custom_components/octopus_spain/manifest.json`.

### Actualizar desde 0.0.11

- En **Ajustes → Actualizaciones**, instala la nueva versión y reinicia Core. Conserva la entrada existente. Si necesitas cambiar las credenciales, usa **Reconfigurar**.
- Edita el recurso de panel existente y cambia su versión a `?v=0.1.0`. Recarga el navegador. Un único módulo registra las dos tarjetas.
- Las entidades existentes conservan sus identificadores. Si dos entradas antiguas compartían identificadores, la que ya tenía las entidades registradas los conserva y la otra recibe identificadores propios.
- Los consumos anteriores pueden cambiar al corregir la agrupación de periodos. No se reescribe el historial. Los acumulados móviles y los importes históricos dejan de anunciarse como mediciones instantáneas. Las series y listas extensas se mantienen en el estado actual y quedan fuera de las nuevas copias del historial.

#### Avisos de estadísticas tras la actualización

Si Home Assistant ya guardaba estadísticas, puede mostrar dos avisos para un mismo sensor en **Ajustes → Sistema → Reparaciones**.

- **La unidad ha cambiado.** Si la unidad anterior era `€`, la nueva es `EUR` y los valores ya estaban en euros, elige **Actualizar los valores de las estadísticas históricas de ‘€’ a ‘EUR’, sin convertir**. Solo cambia la etiqueta. Esta opción no corrige importes antiguos guardados en céntimos.
- **Ya no tiene una clase de estado.** Home Assistant deja de calcular estadísticas a largo plazo para esos consumos, medias e importes. El sensor sigue actualizándose y su historial de estados se conserva según la configuración de Recorder. Pulsa **Cerrar** para conservar las estadísticas antiguas. **Eliminar** las borra permanentemente. Antes de hacerlo, comprueba los gráficos que las usan y guarda una copia que incluya la base de datos.

Los precios unitarios mantienen sus estadísticas. Consulta los [criterios de Home Assistant para las clases de estado](https://contributors.home-assistant.io/core/entities/sensor/#state-classes) y la [diferencia entre historial y estadísticas](https://www.home-assistant.io/integrations/history/).

## Tarjetas incluidas

En **Ajustes → Paneles → ⋮ → Recursos**, registra este recurso una sola vez como **Módulo JavaScript**. Es posible que debas habilitar el modo avanzado de tu perfil para ver los recursos.

```text
/octopus_spain/octopus-invoice-card.js?v=0.1.0
```

Añade **Consumo Octopus** o **Facturas Octopus** desde el selector de tarjetas. Ambas tienen editor visual. En modo YAML puedes pegar los siguientes ejemplos como tarjetas manuales. Comprueba en **Herramientas para desarrolladores → Estados** los identificadores asignados a tu suministro.

### Consumo y coste

```yaml
type: custom:octopus-energy-card
entity: sensor.octopus_energy_spain_series_de_medicion
title: Consumo Octopus
days: 7
```

Alterna entre 7 y 31 días. Pulsa una barra o usa las flechas para ver el detalle de una fecha. El gráfico distingue días sin lectura, días con consumo cero y días sin desglose horario. Muestra el coste de Octopus cuando cubre todas las lecturas mostradas. Si solo hay una estimación completa, la identifica como tal. Si falta información, muestra un guion.

### Facturas y PDF

```yaml
type: custom:octopus-invoice-card
entity: sensor.octopus_energy_spain_facturas
title: Facturas Octopus
limit: 6
```

`limit` admite de 1 a 12 facturas. Pulsa la fila para descargar el documento. La tarjeta indica si falta el PDF, si la factura está anulada o retenida y si se está mostrando una copia anterior de los datos. El botón de actualizar solicita una consulta completa.

También puedes usar [ejemplos de Mushroom y ApexCharts](docs/lovelace.md). Son opcionales.

## Entidades y automatización

Cada suministro incluye 48 sensores y 4 sensores binarios. Los productos opcionales pueden quedar sin valor cuando no están contratados o la cuenta no tiene acceso.

| Grupo | Qué consultar |
| --- | --- |
| Tarifa | Producto, vigencia, energía, potencia P1 y P2, compensación de excedentes y ventana Sun Club |
| Precio | Periodo actual (`punta`, `llano`, `valle`), precio efectivo en €/kWh y próximo cambio real de precio |
| Lecturas | Fecha de la última lectura, retraso en días, consumo y coste del último día, ventanas de 7 y 31 días y medias diarias |
| Periodos | Consumo punta, llano y valle del último día y del mes natural en curso |
| Facturación | Último importe, emisión, periodo facturado, saldo eléctrico, créditos Sun Club y recomendaciones |
| Servicios opcionales | Saldo y relaciones de Solar Wallet, dispositivos y cargas planificadas de Intelligent Go |
| Diagnóstico | Puntos de medición, cobertura de las series y sensor binario **Problema de datos** |

El sensor **Próximo cambio de precio** devuelve una fecha y hora. Sus atributos `next_price_eur_kwh` y `next_period` permiten anticipar el siguiente tramo. Puede quedar en `unknown` si el precio es fijo o no hay otro cambio conocido antes del fin del contrato.

**Problema de datos** se activa ante errores parciales, páginas truncadas, desfases entre el total diario y la suma horaria o una tarifa fuera de vigencia. El retraso normal de la distribuidora se muestra por separado. Revisa `stale_sections`, `incomplete_hourly_days` y `outside_agreement` para identificar la causa.

## Cómo se calculan los datos

- **Horario.** El calendario es `Europe/Madrid`. El modelo 2.0TD cubre Península y Baleares. Aplica fines de semana y festivos nacionales de fecha fija que corresponden según la [Circular 3/2020, artículo 7](https://www.boe.es/buscar/act.php?id=BOE-A-2020-1066#a7). No contempla los horarios específicos de Ceuta y Melilla ni el huso canario.
- **Consumo.** Kraken puede entregar varias filas para un día. Se suman antes de calcular totales y medias. Los últimos 7 y 31 días terminan en la lectura diaria completa más reciente. Los huecos no cuentan como ceros. El mes en curso sigue el calendario local.
- **Coste.** El coste recibido de Kraken y el estimado se publican por separado. La estimación suma la energía horaria a los precios del contrato vigente para días cubiertos y conciliados. Excluye potencia, impuestos, alquiler y ajustes de factura. Consulta los contadores de cobertura si faltan días o ha cambiado el contrato.
- **[Sun Club](https://octopusenergy.es/sun-club).** Si el producto confirma la promoción, el precio efectivo y el coste estimado reflejan el crédito del 45 % entre las 12:00 y las 18:00. El abono se aplica posteriormente. El precio antes del crédito figura en `price_before_credit`.
- **Actualización.** La integración consulta 35 días de datos para absorber el retraso de publicación. Comprueba las lecturas cada hora y renueva todos los grupos al arrancar y a las 00:00, 06:00, 12:00 y 18:00. Si las lecturas diarias no cambian y el desglose está completo, reutiliza las horas entre revisiones completas. Los precios cambian con el reloj local. Puedes forzar una revisión con `homeassistant.update_entity` sobre una entidad de la integración.

El sensor de series sirve para paneles y automatizaciones. La integración no importa estadísticas de consumo al panel Energía ni sustituye un contador en tiempo real.

## Acciones

En **Herramientas para desarrolladores → Acciones** puedes consultar una respuesta directamente. En un script usa `response_variable`. Si tienes varias entradas, selecciona el suministro con `config_entry_id`. El identificador de factura también permite resolver un suministro inequívoco.

```yaml
action: octopus_spain.get_measurements
data:
  start_date: "2026-04-01"
  end_date: "2026-05-01"
  frequency: day_interval
response_variable: mediciones_octopus
```

La fecha inicial se incluye y la final se excluye. Este ejemplo devuelve abril completo. Por defecto se consultan los 31 días anteriores a la medianoche de hace dos días, en horario de Madrid.

| Acción bajo `octopus_spain.` | Entrada y resultado |
| --- | --- |
| `get_measurements` | `day_interval` o `hour_interval`. También admite los nombres anteriores en mayúsculas. Devuelve puntos, series y cobertura. |
| `get_invoices` | `limit` de 1 a 24, por defecto 12. Devuelve facturas con referencias abreviadas. |
| `get_latest_invoice_document` | Devuelve un enlace temporal a la última factura sin anular. |
| `get_invoice_document_by_index` | `index` de 0 a 23. Para los índices más antiguos carga antes la lista ampliada mediante `get_invoices`. |
| `get_invoice_document` | `invoice_id_hash` de una factura conocida. Devuelve su enlace temporal. |

## Privacidad y diagnóstico

Home Assistant guarda el correo, la contraseña y las referencias necesarias en la entrada de configuración. Protege también las copias de seguridad de tu instalación. Los tokens de Kraken permanecen en memoria. Las entidades muestran importes, consumos y fechas que pueden ser privados.

Para descargar una factura desde el panel, la tarjeta utiliza una ruta autenticada de Home Assistant y comprueba el permiso de lectura del sensor. Las acciones de documentos devuelven un enlace temporal sensible. Evita copiarlo a notificaciones, registros o informes públicos y revisa las trazas de automatización antes de compartirlas.

Si faltan datos, comprueba el sensor de diagnóstico y descarga los diagnósticos de la entrada. Incluyen contadores, tiempos y grupos afectados. Para comunicar un fallo utiliza [Issues](https://github.com/chrislopez24/ha_octopus_spain/issues) sin adjuntar facturas, credenciales ni datos de tu suministro.

[Referencia de Kraken y criterios de cálculo](docs/octopus-spain-graphql-api.md) · [Desarrollo y pruebas](CONTRIBUTING.md) · [Auditoría técnica](docs/octopus-spain-integration-audit.md)
