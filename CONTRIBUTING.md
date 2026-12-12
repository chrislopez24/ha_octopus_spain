# Desarrollo y pruebas

## Pruebas sin cuenta

Usa un entorno virtual con Python 3.13 o 3.14 y Node.js 22. Ejecuta los comandos desde la raíz del proyecto.

```sh
python -m pip install aiohttp pytest "ruff==0.17.7" tzdata
python -m pytest -q
node --check custom_components/octopus_spain/www/octopus-invoice-card.js
node --test tests/test_cards.js
ruff check
python tools/benchmark_measurements.py
python tools/package_release.py
```

Cuando Home Assistant no está instalado, `tests/conftest.py` sustituye solo los tipos necesarios para las pruebas unitarias. `tests/test_ha_runtime.py` se omite en ese entorno. Para probar el registro de acciones, permisos, configuración, migración y descarga por HTTP, instala Home Assistant en un entorno limpio. La CI usa Linux con Python 3.13 para Core 2025.1.0 y Python 3.14 para Core 2026.12.2.

```sh
python -m pip install "homeassistant==2026.12.2" pytest tzdata
python -m pytest -q
```

Las pruebas normales usan respuestas sintéticas y un servidor HTTP local. El benchmark mide la mediana del cálculo en Python y el pico de asignaciones, sin tiempo de red. Para comparar cambios, usa el mismo intérprete, equipo y conjunto de datos. El flujo [Validate](.github/workflows/validate.yml) comprueba las dos versiones de Core, las tarjetas, el paquete y el [validador oficial hassfest](https://github.com/home-assistant/actions/tree/master/hassfest).

## Comprobaciones opcionales con una cuenta real

Solo si tienes autorización de la cuenta, copia `.env.example` a `.env` en la raíz y rellena `OCTOPUS_EMAIL` y `OCTOPUS_PASSWORD`. Ejecuta cada herramienta por separado según necesites. `--help` funciona sin credenciales.

| Comando | Finalidad |
| --- | --- |
| `python tools/smoke_test_api.py` | Comprobar sesión, contrato y facturación mediante el cliente de la integración |
| `python tools/verify_ha_mapping.py` | Verificar cobertura diaria y horaria, costes y productos opcionales de la ventana del panel |
| `python tools/probe_octopus_endpoints.py` | Comprobar operaciones adicionales de Kraken y generar el informe local ignorado por Git |
| `python tools/smoke_test_web_flow.py` | Comprobar el flujo web opcional de Octopus, independiente del acceso habitual desde Home Assistant |

No publiques credenciales, correos, direcciones, CUPS, referencias de cuenta, capturas HAR, tokens, cookies, enlaces firmados, PDFs o importes de una cuenta real. El informe `docs/octopus-spain-api-probe-results.json` sigue siendo privado aunque contenga resúmenes. No adjuntes ese archivo a un issue. Usa datos inventados en las pruebas y revisa el contenido de los archivos preparados para Git.

## Dónde hacer cada cambio

- [Operaciones](custom_components/octopus_spain/graphql_queries.py) y [cliente](custom_components/octopus_spain/api.py) para sesión, límites, facturas, paginación y peticiones.
- [Conversión de respuestas](custom_components/octopus_spain/mappers.py), [mediciones](custom_components/octopus_spain/measurements.py) y [precios](custom_components/octopus_spain/pricing.py) para reglas de negocio comprobables sin Home Assistant.
- [Coordinador](custom_components/octopus_spain/coordinator.py), [sensores](custom_components/octopus_spain/sensor.py) y [sensores binarios](custom_components/octopus_spain/binary_sensor.py) para estado y actualización.
- [Acciones](custom_components/octopus_spain/services.py) y [descarga de PDF](custom_components/octopus_spain/frontend.py) para acceso bajo demanda.
- [Tarjetas](custom_components/octopus_spain/www/octopus-invoice-card.js) para los dos componentes web. Comprueba los estados vacío, incompleto, sin permisos y sin conexión en tema claro y oscuro.
- [Cadenas](custom_components/octopus_spain/strings.json) y [traducciones](custom_components/octopus_spain/translations) para el asistente de alta, entidades, selectores, acciones y errores.

## Publicación

1. Revisa `manifest.json`, `CHANGELOG.md`, el parámetro de versión del módulo en `README.md` y las pruebas. Marketplace sigue leyendo `hacs.json` en la raíz para repositorios personalizados.
2. Genera `dist/octopus_spain-<versión>.zip` con `python tools/package_release.py`. El ZIP mantiene el directorio `custom_components/octopus_spain` y excluye cachés y archivos privados.
3. Tras validar el commit, publica una release estable `v<versión>` sobre ese mismo commit. Marketplace instala la carpeta de la integración desde la referencia de GitHub. El ZIP adjunto sirve para instalación manual.
4. Actualiza la información del repositorio en Marketplace, instala la versión, comprueba la configuración y reinicia Core. Verifica la versión cargada, las entidades anteriores, los diagnósticos y el recurso del panel.
