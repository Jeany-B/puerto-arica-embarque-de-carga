# Puerto de Arica: embarque de carga

Todo el contrato (rutas, campos, puertos, capacidades) vive en `config.json`: **no lo edites**.

## Cómo se corre

    python3 iniciar.py     # levanta todo y lo reinicia si algo se cae
    python3 prueba.py      # verificador automático; escribe salida.txt

## Archivos que debes completar (busca `TODO`)

- `bloqueo.py`, `servicio.py` (los 3 servicios son el mismo programa)
- `orquestador.py`, `gateway.py`
- `reloj_cristian.py` (módulo extra: Sincronización de relojes (Cristian))

Al terminar, **agrega al final de este README** los integrantes del grupo, el reparto de tareas y la comparación teórica pedida en el enunciado técnico.

Los demás archivos ya vienen resueltos y no se modifican (`mini.py`, `almacen.py`, `cfg.py`, `wscliente.py`, `pantalla.py`, `cliente.py`, `iniciar.py`, `prueba.py`).

## Servicios

| id | puerto | ruta base | BD | capacidad |
|---|---|---|---|---|
| grua | 4101 | /gruas | kv | 4 |
| sitio | 4102 | /sitios | sql | 3 |
| camion | 4103 | /camiones | kv | 4 |

## Integrantes y reparto

- **José Escalante:** operaciones de los servicios (`reservar`, `liberar`, `emitir`, `notificar`), idempotencia por `id_embarque` en `servicio.py` y bloqueo ordenado por claves en `bloqueo.py` (HU-01 a HU-03).
- **Jeany Aravena:** validación y reenvío en `gateway.py`, sincronización de relojes en `reloj_cristian.py`, y funciones `registrar`, `difundir` y `al_conectar` en `orquestador.py` (HU-04 a HU-06).
- **Álvaro Guarachi:** ejecución de pasos, reintentos, compensación inversa y recuperación desde bitácora en `llamar_paso`, `correr_saga` y `recuperar` de `orquestador.py` (HU-07 a HU-09).

## Saga, commit en dos fases y particiones de red

En este proyecto cada servicio maneja su propio almacén local (`sitio` en SQLite con capacidad 3; `grua` y `camion` en archivos JSON con capacidad 4) y atiende peticiones HTTP independientes. Se usa una **saga orquestada** en lugar de un **commit en dos fases (2PC)** porque 2PC es un protocolo bloqueante: obligaría a los tres servicios a preparar la transacción y mantener retenidos los candados de los recursos mientras esperan la decisión final del coordinador. Si el coordinador o un servicio demora o se cae después de la fase de preparación, esos recursos quedan bloqueados para los demás clientes. Con la saga, cada servicio toma sus candados locales en `con_bloqueos` solo durante su operación local, descuenta el cupo y libera el bloqueo de inmediato. El costo es que no hay aislamiento global entre pasos: por ejemplo, si una solicitud reserva el primer recurso en `sitio` (quedando con 2 cupos) y el segundo en `camion` (quedando con 3), pero el tercer paso en `grua` falla con `409 sin_cupo`, durante ese lapso otra solicitud concurrente ve menos cupos disponibles hasta que `correr_saga` ejecuta `liberar` en orden inverso (`camion` y luego `sitio`) y cierra la operación como `COMPENSADA` (o `RECHAZADA` si el rechazo ocurre en el paso 0). Además, el flujo distingue etapas que no se deshacen del mismo modo: una vez confirmado el paso 3 (`emitir`, pivote en `sitio`), la operación ya no es compensable (`409 no_compensable`), y si el paso 4 (`notificar` en `camion`) falla tras 4 intentos separados por 0,3 s, la saga termina en `COMPLETADA_SIN_NOTIFICAR` conservando las reservas.

En términos del **teorema CAP**, cuando se corta la red o un servicio tarda más de los 2,0 s de `timeout_paso` al reservar, se produce una partición de comunicación (`SIN_RESPUESTA`) con resultado incierto: el orquestador no puede saber si la petición se perdió antes de llegar o si el servicio alcanzó a descontar el cupo y solo se perdió la respuesta. Mientras dura el corte, no es posible asegurar simultáneamente disponibilidad para confirmar el embarque y consistencia inmediata de los cupos en todos los nodos; el orquestador expone el último avance persistido en `datos/bitacora.log`, registra `paso_fallo` con `incierto = True` y pasa a compensar comenzando por ese mismo paso incierto antes que los anteriores, reintentando `liberar` hasta 30 veces cada 0,3 s. Cuando el servicio responde, si `liberar` llega antes que la reserva demorada, deja anotado el `id_embarque` como `LIBERADO` sin sumar cupos para que la reserva tardía sea rechazada con `409 op_liberada`; si la reserva ya se había aplicado, `liberar` repone el cupo una sola vez gracias a la idempotencia del identificador.
