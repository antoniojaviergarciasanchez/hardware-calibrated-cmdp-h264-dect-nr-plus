"""Write the analysis report and compact tables from calculated outputs."""
from pathlib import Path
import csv
import json

ROOT = Path(__file__).resolve().parent


def table(headers, rows):
    return '\n'.join([' | '.join(headers), ' | '.join('---' for _ in headers)] + [' | '.join(str(x) for x in row) for row in rows])


def main():
    rows = json.loads((ROOT/'results/transport_summary.json').read_text())
    sensitivity = json.loads((ROOT/'results/transport_sensitivity.json').read_text())
    inputs = json.loads((ROOT/'synthetic_inputs.json').read_text())
    planner = list(csv.DictReader((ROOT/'planner_emulation_summary.csv').open()))
    labels = {'static': 'Estática', 'dynamic': 'Dinámica'}
    t = table(['Escena', 'H', 'Imágenes sintéticas', 'SPI medio ms', 'Cola/agrupación/radio restantes ms', 'Transporte medio ms', 'Transporte p95 ms', 'Transporte máximo ms'], [
        [labels[r['scene']],r['horizon'],r['synthetic_images'],f"{r['mean_spi_elapsed_ms']:.4f}",f"{r['mean_tx_tail_after_spi_ms']:.4f}",f"{r['mean_transport_latency_ms']:.4f}",f"{r['p95_transport_latency_ms']:.4f}",f"{r['max_transport_latency_ms']:.4f}"] for r in rows])
    e = table(['Escena', 'H', 'Duración s', 'Tiempo asignado a paquetes PHY s', 'E cámara J', 'E ESP J', 'E Nordic J', 'Subtotal J', 'Potencia media W', 'Subtotal prorrateado J/imagen'], [
        [labels[r['scene']],r['horizon'],int(r['duration_s']),f"{r['allocated_tx_duration_s_in_window']:.6f}",f"{r['camera_reference_energy_J_in_window']:.3f}",f"{r['esp_reference_energy_J_in_window']:.3f}",f"{r['nrf_reference_energy_J_in_window']:.6f}",f"{r['component_reference_energy_J_in_window']:.6f}",f"{r['component_reference_average_power_W']:.6f}",f"{r['amortized_reference_energy_J_per_synthetic_image']:.6f}"] for r in rows])
    p = table(['Escena', 'H', 'Mediana virtual por decisión ms', 'Intervalo de decisión s', 'Demanda CPU media virtual/intervalo %'], [
        [labels[r['scene']],r['horizon'],f"{float(r['median_guest_planner_ms']):.3f}",r['assumed_decision_period_s'],f"{float(r['equivalent_mean_one_core_demand_pct_if_periodic']):.2f}"] for r in planner])
    s = table(['Escena', 'H', 'SPI us/registro', 'Registros SPS/PPS adicionales/IDR', 'Transporte medio ms', 'Subtotal J'], [
        [labels[r['scene']],r['horizon'],r['spi_record_service_us_assumption'],r['extra_parameter_records_per_idr_assumption'],f"{r['mean_transport_latency_ms']:.4f}",f"{r['component_reference_energy_J_in_window']:.6f}"] for r in sensitivity])
    text = f'''CÁMARA → ESP32-P4 → nRF9151: TIEMPO Y ENERGÍA POR HORIZONTE
26 de noviembre de 2026

RESULTADO Y ALCANCE

Se calcularon seis reproducciones del transporte con las secuencias archivadas
H=1/2/3 de las escenas estática y dinámica. Se usa la calibración a0 y el catálogo
original de 432 acciones, igual que en las seis ejecuciones previas del planificador
C en el emulador. Las acciones cambian según las secuencias guardadas.

El resultado cuantificado es disponibilidad de H.264 en el ESP → final del último
paquete PHY que contiene la imagen. NO es una medición ni una predicción validada
del intervalo completo desde exposición/captura de la cámara. Los tiempos de
captura, ISP, conversión, codificación, empaquetado y contención con el planificador
no están identificados en los registros disponibles. La latencia completa se expresa:

L_captura_TX = L_captura_hasta_H264_disponible + L_transporte.

El primer término no está cuantificado. Las tablas de energía son escenarios de
componentes durante toda la observación, no consumo eléctrico medido ni energía
incremental del algoritmo por H. Ningún resultado acredita ejecución física o
cumplimiento de plazos del controlador en el dron. Las cifras decimales se conservan
para reproducibilidad numérica; no expresan precisión experimental.

CADENA Y DATOS DEL FIRMWARE

OV2710 RAW10 → MIPI/ISP → conversión a entrada del codificador → H.264 → H264D
en cola ESP → SPI → agregación H4DX en Nordic → cola TX → transmisión DECT NR+.
La UART921600 corresponde al receptor terrestre y se excluye de este extremo TX.

Captura configurada:1280x720 a25fps; periodo nominal40ms. MIPI de una vía a800Mbit/s:
1280*720*10/800000000=11.52ms de serialización ideal del payload RAW10, sin protocolo
ni blanking. Estos11.52ms no se suman al periodo40ms: adquisición y transporte se
solapan. Tampoco40ms es una medición de latencia captura→buffer.

SPI:64bytes a8MHz=64us por registro. Se añaden110us de esperas explícitas del código
(50+20+20+20), dando174us/registro como supuesto principal. Se omiten otros costes
del controlador, CRC, interrupciones, RTOS y polling.

H4DX:8+64*A bytes. A10→648bytes→8subslots; A8→520bytes→7subslots en MCS4.
Un subslot es10ms/48 con mu=1. Duraciones asignadas:1.666667ms y1.458333ms,
respectivamente. Se incluye la guarda del paquete; no se identifica tiempo RF-on
exacto. Las solicitudes TX se separan2.1ms y el timeout ideal de agregación es10ms.
Se supone comienzo inmediato de cada solicitud admitida y éxito de todas ellas;
no se simulan arranque/cierre del módem, retransmisiones, ACK ni RX.

El firmware estándar original tiene perfil fijo y A10; no contiene el planificador
ni la adaptación dinámica. Las acciones con A8 representan una extensión simulada,
no una funcionalidad ejecutada en ese firmware. La reproducción supone disponibles
las decisiones archivadas al principio de cada ventana, sin coste de cálculo
insertado en el calendario. No reoptimiza acciones con el nuevo modelo PHY.

ENTRADAS Y PAQUETIZACIÓN

Se reprodujeron72 transiciones y4595 trabajos de imagen. Cada estado y resultado
es idéntico con y sin instrumentación; diferencia máxima frente a los CSV:
2.2737367544323206e-13. Estas llegadas representan imágenes disponibles según el
modelo calibrado; no son todas las capturas RAW ni una traza del tráfico original.
Se asigna el timestamp sintético a la disponibilidad de H.264, sin imputar un tiempo
de codificación inventado.

Se representa cada imagen por un NAL y se añaden dos registros cortos SPS/PPS por
IDR. La fragmentación real se hace por NAL: suma de ceil(bytes_NAL/54), por lo que
el número exacto de registros requiere la traza NAL real. Los datos agregados no
resuelven si los bytes de parámetros ya están incluidos; se presenta sensibilidad
con cero registros adicionales. Todos los registros transmitidos se contabilizan.

TIEMPOS CALCULADOS DE TRANSPORTE

{t}

SPI medio es el intervalo hasta recibir el último registro en Nordic. La columna
restante mide el tiempo adicional hasta completar el último paquete, incluyendo
agrupación y espera. El SPI y la radio trabajan simultáneamente con registros
anteriores; no se suman sus tiempos ocupados totales. La suma de las dos columnas
sí coincide exactamente con la latencia del camino de cada imagen.

El p95 se calcula entre imágenes sintéticas, mediante interpolación lineal; no es
un p95 de medidas de hardware ni un máximo entre repeticiones independientes.

ENERGÍA DE REFERENCIA DE LOS COMPONENTES

Se conserva el escenario previo de cámara y firmware estándar:
P_cámara =0.090*3.3 +(0.060+0.020)*1.8 =0.441W.
P_ESP =0.123*3.3 =0.4059W.
P_Nordic_TX =0.235*3.7 =0.8695W.
P_Nordic_espera =0.037*3.7 =0.1369W.

E_ref =(0.441+0.4059+0.1369)*T +(0.8695-0.1369)*T_TX
      =0.9838*T +0.7326*T_TX, en julios con tiempos en segundos.

{e}

El denominador J/imagen es el número de imágenes sintéticas que completan TX:
distribuye el consumo de toda la observación, incluida la espera, entre imágenes.
No es energía marginal ni una medición individual de captura/codificación. En los
seis casos todas las imágenes completan TX antes del límite de observación.

La cámara usa corrientes tabuladas y tensiones asumidas, sin caracterización de
este módulo a720p25. El escenario ESP corresponde a un consumo TÍPICO listado de
dos núcleos con accesos de32bits y relojes periféricos habilitados a360MHz, convertido
con3.3V asumidos. No es el consumo caracterizado de H.264 ni de un horizonte.
La tabla ESP no explicita tensión/temperatura de medida y advierte consumo adicional
por flash/PSRAM. Nordic usa corrientes típicas LOW_LATENCY a19dBm,3.7V,25°C.
Se aplica corriente TX durante toda la duración PHY incluida la guarda: aproximación
de energía, no forma de onda eléctrica verificada. Se omiten transitorios y los
consumos de placa/regulación, memorias externas no cubiertas, núcleo de aplicación
Nordic y periféricos no caracterizados dentro de estas referencias de módem.

El subtotal simultáneo0.441+0.4059+0.8695=1.7164W es un escenario de referencia,
no un máximo físico. Los valores medios de esta tabla tampoco acreditan consumo
real/autonomía del dron ni ahorro entre horizontes. Como P_ESP se mantiene constante
para todos los H, sus diferencias reflejan exclusivamente el tráfico de radio.

RELACIÓN CON EL CÁLCULO DEL PLANIFICADOR

{p}

Estos datos proceden del reloj virtual del emulador ESP32-P4. No están calibrados
contra la placa física y no se añaden a la latencia de todas las imágenes. El
planificador toma una decisión por ventana5s/15s, no una por imagen. En ese reloj
virtual, las demandas medias H2/H3 superan un núcleo disponible por intervalo.
Por tanto no se presenta la reproducción de acciones archivadas como validación
de un lazo de control integrado capaz de ejecutar todos los H a ese ritmo.

La energía previa del intervalo del planificador utilizaba0.3036W por tiempo
virtual. NO se suma aquí a P_ESP*T porque volvería a contar consumo del mismo chip.
Para distinguir coste energético CPU entre H hacen falta tiempos físicos y una
referencia caracterizada con/sin planificador mientras se captura y codifica,
o un modelo de potencia por estados validado.

RELACIÓN CON LAS LATENCIAS DEL ARTÍCULO

El modelo original usa servicio H4DX450kbit/s, trabajos de imagen completos y UART
del receptor; suma350.4126206752743ms de desfase calibrado. Ese desfase no identifica
el tiempo del sensor ni del codificador. Los nuevos tiempos por paquetes no
sustituyen las latencias publicadas ni representan una mejora medida de la red.
Se cambia el extremo observado y la descripción del transporte para responder al
recorrido hasta TX. No se recalibra el modelo ni se afirma ningún nuevo residuo.

SENSIBILIDAD A LOS SUPUESTOS DE TRANSPORTE

{s}

Son escenarios alternativos, no intervalos de confianza ni cotas del error total.

COMPROBACIONES Y REPRODUCCIÓN

python3 generate_inputs.py
python3 simulate_transport.py
python3 build_report.py

La referencia mínima y las fuentes firmware pertinentes se adjuntan. La simulación
comprueba conservación exacta de registros, límites de cola, ausencia de condiciones
de descarte, no solapamiento de transmisiones y suma de etapas por imagen. Se
ejecutaron seis casos principales y dieciocho sensibilidades. Se incluyen CSV de
cada imagen y paquete, entradas sintéticas, verificaciones y hashes de las fuentes.
No se modificaron carta, manuscrito, modelo archivado ni firmware original.

PARA COMPLETAR EL INTERVALO FÍSICO CAPTURA→TX

Se requieren timestamps sincronizados por imagen de captura/buffer disponible,
inicio/fin de conversión y codificación, último registro SPI y final de la operación
DECT. La telemetría encode_ms existente cubre solo esp_h264_enc_process(), y no se
localizaron valores registrados. También debe definirse y ejecutar la política de
planificación simultánea con captura/códec (núcleo, prioridad, momento de aplicación
y tratamiento de decisiones tardías). Para energía hacen falta medidas de las
alimentaciones o un modelo por estados calibrado. La estructura del cálculo y los
resultados parciales anteriores quedan preparados para incorporar estos datos.

FUENTES

OV2710, tabla8-3 (documento del fabricante alojado por distribuidor):
https://datasheet.lcsc.com/datasheet/pdf/150dd16379e14e79a1cf4a66dac6cfbc.pdf?productCode=C114923
Módulo HDF2710 documentado por Espressif:
https://dl.espressif.com/AE/esp-dev-kits/HDF2710-47-MIPI-V2.0.pdf
ESP32-P4 revisión1.3, tabla5-7:
https://documentation.espressif.com/esp32-p4-chip-revision-v1.3_datasheet_en.pdf
Nordic, consumo DECT:
https://docs.nordicsemi.com/r/bundle/ps_nrf9151/page/_tmp/alta.nrf9151/autodita/application.current/parameters.id_current_dect_nr.html
Nordic, condiciones eléctricas:
https://docs.nordicsemi.com/r/bundle/ps_nrf9151/page/chapters/current_consumption/doc/frontpage.html
ETSI TS103636-3 V1.5.1, apartados4.3,4.4,5.1:
https://www.etsi.org/deliver/etsi_ts/103600_103699/10363603/01.05.01_60/ts_10363603v010501p.pdf
'''
    (ROOT/'Informe_captura_ESP_Nordic_H_ES.txt').write_text(text)
    compact = []
    for r in rows:
        compact.append({k:r[k] for k in ['scene','horizon','duration_s','synthetic_images','mean_transport_latency_ms','p95_transport_latency_ms','max_transport_latency_ms','component_reference_average_power_W','component_reference_energy_J_in_window','amortized_reference_energy_J_per_synthetic_image']})
    with (ROOT/'Resultados_resumidos.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(compact[0]));w.writeheader();w.writerows(compact)
    print('Report and compact tables written; no source evidence changed.')


if __name__ == '__main__':
    main()
