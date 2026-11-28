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

- José implementó las operaciones de los servicios, la idempotencia y el bloqueo por recurso y por operación (HU-01 a HU-03).
- Jeany implementó el gateway, la bitácora, los eventos por WebSocket y la estimación de desfases con Cristian (HU-04 a HU-06). Coordina la documentación.
- Álvaro implementó la ejecución de la saga, las compensaciones y la recuperación al reiniciar el orquestador (HU-07 a HU-09).

## Saga, commit en dos fases y particiones de red

Cada servicio administra sus propios cupos en SQLite o en un archivo JSON. La saga confirma cada reserva localmente y deja constancia del avance en la bitácora. Si la tercera reserva falla, el orquestador pide liberar la segunda y luego la primera. Durante ese intervalo otro cliente puede observar menos cupos disponibles. El beneficio es que cada servicio puede soltar sus bloqueos al terminar su operación local. Un commit en dos fases (2PC) requeriría que los tres almacenes pudieran preparar una transacción duradera y esperar una decisión común. Si se pierde contacto con el coordinador después de la preparación, los participantes pueden quedar bloqueados. Además, en este embarque hay efectos con reglas distintas: una vez emitida la orden, una falla de notificación se trata mediante reintentos.

Si se corta la red mientras un servicio reserva, el timeout deja dos posibilidades: la petición pudo perderse o el servicio pudo descontar el cupo y perderse la respuesta. En términos de CAP, durante esa partición el orquestador no puede garantizar a la vez una respuesta disponible y una vista global inmediatamente consistente. Puede seguir mostrando el último avance registrado. Para resolver una reserva incierta pide liberar el mismo identificador de embarque. Si la liberación llega primero, el servicio rechaza la reserva tardía; si llega después, devuelve el cupo una sola vez. Esa reconciliación depende de que el servicio vuelva a responder y confirme la compensación.
