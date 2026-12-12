# Paneles con Mushroom y ApexCharts

Los ejemplos usan las entidades en español y requieren las tarjetas externas que se indican en cada sección. Para usar las [dos tarjetas incluidas en Octopus](../README.md#tarjetas-incluidas) basta con registrar el módulo de la integración.

![Composición de ejemplo con datos ficticios](images/octopus-dashboard-example.svg)

Los nombres pueden incluir sufijos cuando hay varios suministros. En **Herramientas para desarrolladores → Estados** puedes comprobar los identificadores reales. Los ejemplos no dependen de que la integración publique estadísticas acumuladas.

## Tarjetas Mushroom

Cada ejemplo se pega como tarjeta manual. Ajusta las entidades a tu instalación antes de guardarlo.

**Tarifa activa**

```yaml
type: custom:mushroom-template-card
entity: sensor.octopus_energy_spain_tarifa
primary: "{{ states('sensor.octopus_energy_spain_tarifa') }}"
secondary: >-
  {{ states('sensor.octopus_energy_spain_codigo_de_tarifa') }} ·
  hasta {{ states('sensor.octopus_energy_spain_tarifa_valida_hasta') }}
icon: mdi:octagram
icon_color: pink
layout: horizontal
grid_options:
  columns: 12
  rows: 1
```

**Último día y coste estimado**

```yaml
type: horizontal-stack
cards:
  - type: custom:mushroom-template-card
    entity: sensor.octopus_energy_spain_consumo_ultimo_dia_completo_disponible
    primary: >-
      {{ ((states('sensor.octopus_energy_spain_consumo_ultimo_dia_completo_disponible') | float | round(1)) ~ ' kWh') if is_number(states('sensor.octopus_energy_spain_consumo_ultimo_dia_completo_disponible')) else 'Sin datos' }}
    secondary: Último día completo
    icon: mdi:calendar-today
    icon_color: green
    layout: vertical

  - type: custom:mushroom-template-card
    entity: sensor.octopus_energy_spain_coste_estimado_ultimo_dia_completo_disponible
    primary: >-
      {{ ((states('sensor.octopus_energy_spain_coste_estimado_ultimo_dia_completo_disponible') | float | round(2)) ~ ' €') if is_number(states('sensor.octopus_energy_spain_coste_estimado_ultimo_dia_completo_disponible')) else 'Sin datos' }}
    secondary: Coste estimado
    icon: mdi:cash
    icon_color: amber
    layout: vertical
```

**Precio actual, Sun Club y potencia**

```yaml
type: vertical-stack
cards:
  - type: horizontal-stack
    cards:
      - type: custom:mushroom-template-card
        entity: sensor.octopus_energy_spain_precio_actual_energia
        primary: "{{ (states('sensor.octopus_energy_spain_precio_actual_energia') ~ ' €/kWh') if is_number(states('sensor.octopus_energy_spain_precio_actual_energia')) else 'Sin datos' }}"
        secondary: Energía
        icon: mdi:lightning-bolt
        icon_color: yellow
        layout: vertical

      - type: custom:mushroom-template-card
        entity: sensor.octopus_energy_spain_creditos_sun_club
        primary: "{{ ((states('sensor.octopus_energy_spain_creditos_sun_club') | float | round(2)) ~ ' €') if is_number(states('sensor.octopus_energy_spain_creditos_sun_club')) else 'Sin datos' }}"
        secondary: Sun Club
        icon: mdi:white-balance-sunny
        icon_color: yellow
        layout: vertical

  - type: horizontal-stack
    cards:
      - type: custom:mushroom-template-card
        entity: sensor.octopus_energy_spain_precio_potencia_periodo_1
        primary: "{{ (states('sensor.octopus_energy_spain_precio_potencia_periodo_1') ~ ' €/kW/d') if is_number(states('sensor.octopus_energy_spain_precio_potencia_periodo_1')) else 'Sin datos' }}"
        secondary: Potencia P1
        icon: mdi:transmission-tower
        icon_color: red
        layout: vertical

      - type: custom:mushroom-template-card
        entity: sensor.octopus_energy_spain_precio_potencia_periodo_2
        primary: "{{ (states('sensor.octopus_energy_spain_precio_potencia_periodo_2') ~ ' €/kW/d') if is_number(states('sensor.octopus_energy_spain_precio_potencia_periodo_2')) else 'Sin datos' }}"
        secondary: Potencia P2
        icon: mdi:transmission-tower
        icon_color: blue
        layout: vertical
```

**Ventana Sun Club**

```yaml
type: custom:mushroom-template-card
entity: binary_sensor.octopus_energy_spain_ventana_sun_club
primary: >-
  {% if is_state('binary_sensor.octopus_energy_spain_ventana_sun_club', 'on') %}
    Ventana Sun Club activa
  {% elif is_state('binary_sensor.octopus_energy_spain_ventana_sun_club', 'off') %}
    Sin ventana Sun Club
  {% else %}
    Sin datos
  {% endif %}
secondary: >-
  {{ states('sensor.octopus_energy_spain_facturas') }} facturas ·
  último periodo {{ state_attr('sensor.octopus_energy_spain_facturas', 'latest_period_start') }}
  a {{ state_attr('sensor.octopus_energy_spain_facturas', 'latest_period_end') }}
icon: mdi:white-balance-sunny
icon_color: >-
  {% if is_state('binary_sensor.octopus_energy_spain_ventana_sun_club', 'on') %}
    yellow
  {% else %}
    grey
  {% endif %}
layout: horizontal
grid_options:
  columns: 12
  rows: 1
```

**Consumo por periodos**

```yaml
type: horizontal-stack
cards:
  - type: custom:mushroom-template-card
    entity: sensor.octopus_energy_spain_consumo_mes_actual_punta
    primary: "{{ ((states('sensor.octopus_energy_spain_consumo_mes_actual_punta') | float | round(1)) ~ ' kWh') if is_number(states('sensor.octopus_energy_spain_consumo_mes_actual_punta')) else 'Sin datos' }}"
    secondary: Punta mes
    icon: mdi:weather-sunny-alert
    icon_color: red
    layout: vertical

  - type: custom:mushroom-template-card
    entity: sensor.octopus_energy_spain_consumo_mes_actual_llano
    primary: "{{ ((states('sensor.octopus_energy_spain_consumo_mes_actual_llano') | float | round(1)) ~ ' kWh') if is_number(states('sensor.octopus_energy_spain_consumo_mes_actual_llano')) else 'Sin datos' }}"
    secondary: Llano mes
    icon: mdi:weather-partly-cloudy
    icon_color: blue
    layout: vertical

  - type: custom:mushroom-template-card
    entity: sensor.octopus_energy_spain_consumo_mes_actual_valle
    primary: "{{ ((states('sensor.octopus_energy_spain_consumo_mes_actual_valle') | float | round(1)) ~ ' kWh') if is_number(states('sensor.octopus_energy_spain_consumo_mes_actual_valle')) else 'Sin datos' }}"
    secondary: Valle mes
    icon: mdi:weather-night
    icon_color: purple
    layout: vertical
```

<a id="graficas-apexcharts"></a>

## Gráficas ApexCharts

Las gráficas utilizan los atributos actuales del sensor de series. El historial de Home Assistant no necesita guardar una copia de esas listas.

**Consumo diario**

```yaml
type: custom:apexcharts-card
graph_span: 10d
span:
  end: day
header:
  show: true
  title: Consumo diario Octopus
  show_states: true
apex_config:
  chart:
    height: 210
    toolbar:
      show: false
  plotOptions:
    bar:
      borderRadius: 4
      columnWidth: 58%
  dataLabels:
    enabled: false
  legend:
    show: true
    position: bottom
yaxis:
  - min: 0
    decimals: 1
series:
  - entity: sensor.octopus_energy_spain_series_de_medicion
    name: kWh día
    type: column
    color: "#2ecc71"
    unit: kWh
    float_precision: 1
    show:
      in_header: false
    data_generator: |
      const rows = ((entity.attributes.series || {}).daily || []).slice(-7);
      return rows.map((row) => [
        new Date(`${row.date}T12:00:00`).getTime(),
        Number.isFinite(row.kwh) ? row.kwh : null
      ]);
  - entity: sensor.octopus_energy_spain_consumo_medio_diario_ultimos_7_dias
    name: Media 7d
    type: line
    color: "#3498db"
    unit: kWh/d
    stroke_width: 2
    float_precision: 1
    data_generator: |
      const value = Number(entity.state);
      if (!Number.isFinite(value)) return [];
      return [[start.getTime(), value], [end.getTime(), value]];
```

**Consumo diario por periodos**

```yaml
type: custom:apexcharts-card
graph_span: 17d
stacked: true
span:
  end: day
header:
  show: true
  title: Consumo diario por periodos
  show_states: false
apex_config:
  chart:
    height: 220
    toolbar:
      show: false
  plotOptions:
    bar:
      borderRadius: 4
      columnWidth: 62%
  dataLabels:
    enabled: false
  legend:
    show: true
    position: bottom
yaxis:
  - min: 0
    decimals: 1
series:
  - entity: sensor.octopus_energy_spain_series_de_medicion
    name: Punta
    type: column
    color: "#e74c3c"
    unit: kWh
    float_precision: 1
    data_generator: |
      const rows = ((entity.attributes.hourly_period_series || {}).daily || []).slice(-14);
      return rows.map((row) => [
        new Date(`${row.date}T12:00:00`).getTime(),
        Number.isFinite(row.punta_kwh) ? row.punta_kwh : null
      ]);
  - entity: sensor.octopus_energy_spain_series_de_medicion
    name: Llano
    type: column
    color: "#3498db"
    unit: kWh
    float_precision: 1
    data_generator: |
      const rows = ((entity.attributes.hourly_period_series || {}).daily || []).slice(-14);
      return rows.map((row) => [
        new Date(`${row.date}T12:00:00`).getTime(),
        Number.isFinite(row.llano_kwh) ? row.llano_kwh : null
      ]);
  - entity: sensor.octopus_energy_spain_series_de_medicion
    name: Valle
    type: column
    color: "#2ecc71"
    unit: kWh
    float_precision: 1
    data_generator: |
      const rows = ((entity.attributes.hourly_period_series || {}).daily || []).slice(-14);
      return rows.map((row) => [
        new Date(`${row.date}T12:00:00`).getTime(),
        Number.isFinite(row.valle_kwh) ? row.valle_kwh : null
      ]);
```

**Créditos Sun Club**

```yaml
type: custom:apexcharts-card
graph_span: 365d
span:
  end: day
header:
  show: true
  title: Créditos Sun Club recibidos
  show_states: true
apex_config:
  chart:
    height: 210
    toolbar:
      show: false
  plotOptions:
    bar:
      borderRadius: 4
      columnWidth: 44%
  dataLabels:
    enabled: false
  legend:
    show: false
yaxis:
  - min: 0
    decimals: 2
series:
  - entity: sensor.octopus_energy_spain_creditos_sun_club
    name: Sun Club
    type: column
    color: "#f1c40f"
    unit: €
    float_precision: 2
    data_generator: |
      const rows = (entity.attributes.recent_credits || [])
        .filter((row) => row.reason_code === "SUN_CLUB")
        .slice()
        .reverse();
      return rows.map((row) => [
        new Date(`${row.created_at}T12:00:00`).getTime(),
        Number.isFinite(row.amount) ? row.amount : null
      ]);
```

**Coste estimado diario**

```yaml
type: custom:apexcharts-card
graph_span: 10d
span:
  end: day
header:
  show: true
  title: Coste estimado diario
  show_states: true
yaxis:
  - min: 0
    decimals: 2
series:
  - entity: sensor.octopus_energy_spain_series_de_medicion
    name: € día
    type: column
    color: "#f1c40f"
    unit: €
    float_precision: 2
    show:
      in_header: false
    data_generator: |
      const costs = entity.attributes.estimated_cost_series_by_date || {};
      const rows = Object.keys(costs).sort().slice(-7);
      return rows.map((date) => [
        new Date(`${date}T12:00:00`).getTime(),
        Number.isFinite(costs[date]) ? costs[date] : null
      ]);
  - entity: sensor.octopus_energy_spain_coste_estimado_medio_diario_ultimos_7_dias
    name: Media 7d
    type: line
    color: "#e67e22"
    unit: €/d
    stroke_width: 2
    float_precision: 2
    data_generator: |
      const value = Number(entity.state);
      if (!Number.isFinite(value)) return [];
      return [[start.getTime(), value], [end.getTime(), value]];
```
