# Plan de historias de usuario · Puerto de Arica

**Entrega:** domingo 13 de diciembre de 2026, 23:59. **Defensa:** lunes 14 de diciembre, en el horario del grupo. El trabajo se desarrolla sobre la carpeta `proyecto/` de la plantilla, con Python 3.9 o superior y su biblioteca estándar.

## Reparto y coordinación

| Integrante | Responsabilidad técnica | Responsabilidad de cierre |
|---|---|---|
| José | Cupos, idempotencia y concurrencia en `servicio.py` y `bloqueo.py`. | Coordina la corrida final y la entrega. |
| Jeany | Entrada HTTP en `gateway.py`, sincronización en `reloj_cristian.py` y funciones `registrar`, `difundir` y `al_conectar` de `orquestador.py`. | Integra los aportes del grupo en el README. |
| Álvaro | Ejecución, compensación y recuperación en `llamar_paso`, `correr_saga` y `recuperar` de `orquestador.py`. | Coordina el ensayo de fallas con los tres integrantes. |

El reparto conserva juntas la reserva y su liberación, que necesitan los mismos bloqueos. En el archivo compartido, Jeany garantiza que los eventos queden en disco y Álvaro garantiza que contengan lo necesario para retomar la saga. Ambos acuerdan el formato de los eventos antes de implementar la recuperación. Cada integrante comprueba sus historias y aporta al cierre. Los cinco módulos de la tabla son los únicos archivos Python editables. El contrato de `config.json`, el verificador y los demás módulos se usan tal como se entregaron.

## José · Servicios y concurrencia

### HU-01 · Reservar recursos sin gastar dos veces el mismo cupo

Como encargado de recursos, quiero aceptar una reserva completa o rechazarla entera para que los cupos reflejen lo efectivamente asignado.

- [ ] Con un `id_embarque` y uno o dos recursos distintos disponibles, `reservar` devuelve 200 y `RESERVADO`. El almacén del servicio descuenta una unidad de cada recurso. Repetir la operación conserva los cupos (05).
- [ ] Si uno de los recursos está agotado, devuelve 409 con `sin_cupo`; el otro conserva su cupo y el mismo identificador conserva el rechazo en un reintento. Una lista vacía, con nombres repetidos o con más de dos recursos recibe 400. Los errores incluyen `error` y `mensaje`.

### HU-02 · Liberar una reserva y respetar una orden emitida

Como operador del puerto, quiero que cada servicio reconozca las solicitudes repetidas o tardías para poder compensar y confirmar con seguridad.

- [ ] Liberar una reserva devuelve 200 y `LIBERADO`, y repone una vez los recursos registrados. Repetir la liberación o liberar una reserva rechazada conserva los cupos (06).
- [ ] Si la liberación llega primero, se registra sin sumar cupos. Una reserva posterior con ese identificador recibe 409 y `op_liberada` (07).
- [ ] Emitir y notificar devuelven 200 con `EMITIDO` y `NOTIFICADO`, respectivamente. Repetir cualquiera de las acciones conserva su efecto. Emitir una operación liberada devuelve 409 con `op_liberada`; liberar una emitida o notificada devuelve 409 con `no_compensable`.

### HU-03 · Atender reservas simultáneas sin sobreventa ni interbloqueos

Como encargado de turnos, quiero que las solicitudes que compiten por recursos terminen con cupos coherentes, incluso si los piden en orden inverso.

- [ ] La lectura y actualización del cupo y del registro de operación quedan protegidas por claves de recurso y operación. `con_bloqueos` toma las claves en un orden común y las libera aun si la función protegida falla.
- [ ] Seis reservas cruzadas de los pares `[x,y]` y `[y,x]` terminan en menos de cinco segundos. Ambos recursos conservan igual disponibilidad dentro de su capacidad (09).
- [ ] Con la saga integrada, de doce solicitudes simultáneas para los mismos tres recursos nuevos completan exactamente tres. Cada servicio conserva su capacidad inicial menos tres (08).

## Jeany · Gateway, eventos y relojes

### HU-04 · Crear y consultar un embarque por el gateway

Como cliente del puerto, quiero enviar una solicitud y consultar su avance con el mismo identificador.

- [ ] Crear o consultar exige la `X-Clave` configurada. Una clave ausente o incorrecta recibe 401 (02). El alta recibe 400 ante un `cliente` vacío, una lista distinta de tres textos no vacíos o un `id_embarque` presente que no sea texto no vacío (03).
- [ ] El gateway reenvía `POST /solicitudes` a `POST /sagas`. Si falta el identificador, genera uno. Una creación devuelve 202 y repetir el identificador devuelve 200 con la misma operación.
- [ ] `GET /solicitudes/<id>` devuelve 200 con `op`, `estado`, `motivo` y `pasos`, o 404 si el identificador es desconocido. El reenvío incorpora `instancia` en las respuestas de tipo objeto. Si el orquestador no responde, crear o consultar devuelve 502.

### HU-05 · Seguir el embarque y recuperar eventos perdidos

Como operador de la pantalla, quiero ver los pasos en vivo y recuperar lo ocurrido durante una desconexión.

- [ ] Cada evento de la saga ocupa una línea JSON en `datos/bitacora.log` con operación, tipo, tiempo y `seq` creciente. Bajo el mismo cerrojo se asigna la secuencia, se persiste con `flush` y `fsync` y luego se difunde. La secuencia es común a todas las sagas.
- [ ] Al conectarse a `/ws`, la pantalla recibe primero un mensaje `estado` con la secuencia actual y el resumen de las sagas. Todas las pantallas conectadas reciben los eventos nuevos en el orden de la bitácora.
- [ ] Tras desconectarse en la secuencia N, al volver por `/ws?desde=N` recibe el estado inicial y después los eventos desde N+1, sin huecos ni duplicados. Se comprueba con la verificación 15.

### HU-06 · Estimar el desfase horario de cada servicio

Como operador, quiero consultar cuánto adelanta o atrasa el reloj de cada servicio respecto del orquestador.

- [ ] Al arrancar se consulta `GET /hora` y se reúnen las cinco muestras previstas por la plantilla para cada servicio, reintentando si todavía está arrancando. Cada muestra calcula el RTT de ida y vuelta y el desfase como `hora_servidor + RTT/2 - hora_local_de_recepción`.
- [ ] `GET /offsets` informa los tres servicios con su desfase, RTT elegido, lista de RTT y cantidad de muestras. Para cada uno hay al menos tres muestras, el desfase proviene de la muestra de menor RTT y su error absoluto es inferior a 0,2 segundos frente al desfase configurado (E1–E4).

## Álvaro · Saga y recuperación

### HU-07 · Completar un embarque y notificar a aduanas

Como cliente, quiero que mi embarque reserve los tres recursos, emita la orden y comunique el resultado.

- [ ] Se sigue `config.json` para elegir servicio, ruta y acción. En esta variante, las tres reservas van a `sitio`, `camion` y `grua`, en ese orden y con los recursos primero, segundo y tercero. La emisión va a `sitio` y la notificación a `camion`, ambas con el tercer recurso.
- [ ] Si los cinco pasos responden 200, la consulta termina en `COMPLETADA`, todos los pasos figuran `OK` y cada servicio consume exactamente un cupo (04). La bitácora muestra `inicio`, `paso_intento` y `paso_ok` por cada paso exitoso, y un `fin` con el estado final.
- [ ] El pivote se intenta una vez durante la ejecución normal. Tras emitir, la notificación admite hasta cuatro intentos separados por 0,3 s. Si falla dos veces y luego responde, termina `COMPLETADA` (13). Si se agotan los intentos, termina `COMPLETADA_SIN_NOTIFICAR` y conserva las reservas.

### HU-08 · Compensar ante un rechazo o una respuesta incierta

Como encargado de recursos, quiero recuperar los cupos comprometidos cuando el embarque no llega a confirmarse.

- [ ] Cada llamada usa el timeout de 2 s y distingue `OK` (200), `RECHAZO` (otro código) y `SIN_RESPUESTA` (timeout o caída). Un `paso_fallo` identifica el paso, el motivo y si el resultado fue incierto.
- [ ] Si la primera reserva rechaza por falta de cupo, termina `RECHAZADA` y los demás servicios conservan sus cupos (10). Si rechaza la tercera, se liberan la segunda y la primera, en ese orden (11). Si se rechaza el pivote, se liberan las tres en orden inverso (12). Estos dos últimos casos terminan en `COMPENSADA`.
- [ ] Si una reserva queda sin respuesta, se compensa también esa reserva antes de las anteriores. Cada liberación admite hasta 30 intentos con espera de 0,3 s y registra `comp_ok` al confirmarse. Tras una reserva tardía se comprueba que no quedan cupos retenidos (14).

### HU-09 · Retomar una saga tras reiniciar el orquestador

Como cliente, quiero consultar el desenlace de mi operación después de una caída sin tener que solicitar otro embarque.

- [ ] En el arranque se reconstruyen desde la bitácora las sagas, sus pasos, los fallos y los eventos. Una última línea JSON incompleta permite recuperar las líneas válidas anteriores. La próxima secuencia continúa desde el máximo recuperado.
- [ ] Solo se reanudan las sagas en curso. Una saga con un fallo registrado continúa compensando desde el punto pendiente. Los pasos o compensaciones ya confirmados conservan su estado.
- [ ] Si el orquestador cae después de las tres reservas, `iniciar.py` lo reinicia y la operación termina `COMPLETADA` con el mismo identificador y exactamente un cupo consumido por servicio (16).

## Historias de cierre compartido

| Historia y responsable | Criterios de aceptación |
|---|---|
| **HU-10 · Explicar las decisiones. Jeany coordina.** Como docente, quiero relacionar el diseño con el comportamiento que observo. | Al final del README de la plantilla figuran los tres integrantes, su reparto real y media página que responde por qué se usa una saga frente a 2PC y qué ocurre, en términos de CAP, al cortarse la red entre orquestador y servicio. José aporta el ejemplo de cupos y Álvaro el de timeout y compensación. Los tres revisan la explicación contra el código final. |
| **HU-11 · Entregar una versión reproducible. José coordina.** Como docente, quiero levantar el proyecto y contrastar sus resultados con la última corrida. | Desde `proyecto/`, el grupo ejecuta `python3 iniciar.py` y, en otra terminal, `python3 prueba.py`. Gateway, orquestador y los tres servicios responden 200 en `/salud` (01). La meta de aceptación son las 16 verificaciones de núcleo y las cuatro de Cristian en OK. El repositorio público incluye la carpeta completa, el README y el `salida.txt` generado con esa versión, con commits de los tres integrantes. José envía el enlace a `njorqueraa@gestion.uta.cl` antes del plazo, con el asunto «Taller 3 SD - Sección X - Grupo N - Apellidos» completado con los datos del grupo. La versión enviada queda cerrada. |
| **HU-12 · Defender el sistema en vivo. Álvaro coordina.** Como integrante que podría salir sorteado, quiero poder explicar cualquier módulo y demostrar cómo responde ante una falla. | En el computador de la defensa, los tres levantan la versión de entrega. Por turnos, cada uno predice qué ocurrirá ante un duplicado, una demora o una caída preparada por otro compañero, contrasta estado final, cupos y bitácora, y ubica el código responsable. Cada uno explica al menos una parte implementada por otra persona. |

## Dependencias entre historias de usuario

| Historia de usuario | Dependencia | Por qué se necesita |
|---|---|---|
| HU-01 · Reservar recursos sin gastar dos veces el mismo cupo | HU-03 · Atender reservas simultáneas sin sobreventa ni interbloqueos | La reserva usa el bloqueo por clave para descontar cada cupo una sola vez. Basta con que funcione ese bloqueo. |
| HU-02 · Liberar una reserva y respetar una orden emitida | HU-01 · Reservar recursos sin gastar dos veces el mismo cupo | Para verificar la devolución de cupos y la emisión de una orden se parte de una reserva registrada. |
| HU-03 · Atender reservas simultáneas sin sobreventa ni interbloqueos | HU-01 · Reservar recursos sin gastar dos veces el mismo cupo<br>HU-04 · Crear y consultar un embarque por el gateway<br>HU-08 · Compensar ante un rechazo o una respuesta incierta | Las reservas cruzadas requieren la reserva individual. La prueba de doce embarques requiere además el gateway y el manejo de rechazos por falta de cupo. |
| HU-04 · Crear y consultar un embarque por el gateway | HU-05 · Seguir el embarque y recuperar eventos perdidos | Validar la clave y el cuerpo es independiente. Para aceptar una solicitud válida, el orquestador debe registrar el inicio de la saga. |
| HU-05 · Seguir el embarque y recuperar eventos perdidos | HU-07 · Completar un embarque y notificar a aduanas | El registro de eventos puede implementarse de inmediato. Para verificar la reconexión se necesita un embarque que genere eventos hasta su término. |
| HU-06 · Estimar el desfase horario de cada servicio |  |  |
| HU-07 · Completar un embarque y notificar a aduanas | HU-01 · Reservar recursos sin gastar dos veces el mismo cupo<br>HU-02 · Liberar una reserva y respetar una orden emitida<br>HU-05 · Seguir el embarque y recuperar eventos perdidos | El flujo exitoso reserva los recursos, emite la orden y notifica a aduanas. Cada paso necesita el registro de eventos de la bitácora. |
| HU-08 · Compensar ante un rechazo o una respuesta incierta | HU-02 · Liberar una reserva y respetar una orden emitida<br>HU-07 · Completar un embarque y notificar a aduanas | La saga debe identificar el paso fallido y liberar en orden inverso las reservas que corresponda. |
| HU-09 · Retomar una saga tras reiniciar el orquestador | HU-05 · Seguir el embarque y recuperar eventos perdidos<br>HU-07 · Completar un embarque y notificar a aduanas<br>HU-08 · Compensar ante un rechazo o una respuesta incierta | Al reiniciar, la bitácora indica qué pasos se confirmaron y si corresponde continuar el embarque o su compensación. |
| HU-10 · Explicar las decisiones | HU-07 · Completar un embarque y notificar a aduanas<br>HU-08 · Compensar ante un rechazo o una respuesta incierta | Para cerrar la comparación de saga, 2PC y CAP, el grupo contrasta su explicación con una ejecución exitosa y una falla de comunicación. |
| HU-11 · Entregar una versión reproducible | HU-03 · Atender reservas simultáneas sin sobreventa ni interbloqueos<br>HU-05 · Seguir el embarque y recuperar eventos perdidos<br>HU-06 · Estimar el desfase horario de cada servicio<br>HU-09 · Retomar una saga tras reiniciar el orquestador<br>HU-10 · Explicar las decisiones | La corrida final debe acreditar concurrencia, reconexión, relojes y recuperación sobre el flujo integrado. La entrega incluye el README revisado. |
| HU-12 · Defender el sistema en vivo | HU-11 · Entregar una versión reproducible | La demostración se realiza con la misma versión verificada que se entrega al docente. |

## Calendario propuesto

| Fechas | Hito comprobable |
|---|---|
| 27 nov. al 2 dic. | José prueba los servicios directamente. Jeany valida el gateway. Álvaro prepara la ejecución de pasos según la configuración. Jeany y Álvaro acuerdan los eventos de éxito, fallo y compensación que usará la recuperación. |
| 3 al 7 dic. | Integrar primero el embarque exitoso y luego rechazo, timeout y concurrencia. Conectar la pantalla y comprobar que lo emitido coincide con la bitácora. |
| 8 al 10 dic. | Verificar reinicio, reconexión y Cristian. Hacer una primera corrida completa y revisar juntos las fallas pendientes. |
| 11 y 12 dic. | Corregir los casos pendientes, completar el README, ensayar la defensa y generar la salida con la versión final. |
| 13 y 14 dic. | El domingo 13 queda como margen para verificar y enviar antes de las 23:59. El lunes 14 se presenta esa misma versión en la defensa. |

**Referencias del curso.** Contrato, secuencia de pasos, módulo Cristian y verificaciones en el [enunciado técnico](Taller3_Grupo_B5_Puerto/Taller3_Enunciado_Tecnico.pdf). Plazos, correo, commits y dinámica de defensa en las [instrucciones generales](Taller3_Grupo_B5_Puerto/Taller3_Instrucciones_Generales.pdf).
