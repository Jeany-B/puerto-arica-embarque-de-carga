"""Un servicio del proyecto. Se arranca asi:   python3 servicio.py 0     (tambien 1 y 2)
Los tres servicios son el mismo programa: lo que cambia es config.json (nombre, puerto, cupos, tipo de BD).
Cada servicio guarda en SU almacen: cupos por recurso y el registro de cada operacion (por su id).

Estados de una operacion en un servicio:  RESERVADO -> LIBERADO | EMITIDO -> NOTIFICADO | RECHAZADO
Cada funcion devuelve (codigo_http, cuerpo_dict). Usa error(...) para los errores."""
import sys
import time

from almacen import Almacen
from bloqueo import con_bloqueos
from cfg import CAMPO_OP, CAMPO_REC, CFG, ruta
from mini import App, error

I = int(sys.argv[1]) if len(sys.argv) > 1 else 0
S = CFG['servicios'][I]
app = App(S['id'])
almacen = Almacen(S['bd'], S['id'])


def reservar(op, recursos):
    """Reserva 1 cupo de CADA recurso de la lista, todo o nada. recursos: lista de 1 o 2 nombres.
    Respuestas:  200 {'estado': 'RESERVADO'}  |  409 sin_cupo  |  409 op_liberada"""
    claves = ['op:' + op] + ['recurso:' + r for r in recursos]

    def ejecutar():
        anterior = almacen.leer_op(op)
        if anterior:  # operacion repetida o liberada antes de que llegara la reserva
            estado = anterior['estado']
            if estado == 'LIBERADO':
                return error(409, 'op_liberada', 'la operacion ya fue liberada')
            if estado == 'RECHAZADO':
                return error(409, 'sin_cupo', 'no hay cupo disponible')
            return 200, {'estado': estado}

        cupos = [almacen.leer_cupo(r, S['capacidad']) for r in recursos]
        if any(cupo <= 0 for cupo in cupos):
            almacen.guardar_op(op, {'estado': 'RECHAZADO', 'recursos': list(recursos)})
            return error(409, 'sin_cupo', 'no hay cupo disponible')

        for recurso, cupo in zip(recursos, cupos):
            almacen.guardar_cupo(recurso, cupo - 1)
        almacen.guardar_op(op, {'estado': 'RESERVADO', 'recursos': list(recursos)})
        return 200, {'estado': 'RESERVADO'}

    return con_bloqueos(claves, ejecutar)


def liberar(op, recursos):
    """Compensacion de reservar: devuelve los cupos. Debe poder repetirse sin efecto extra.
    Respuestas:  200 {'estado': 'LIBERADO'}  |  409 no_compensable (si ya se emitio)"""
    anterior = almacen.leer_op(op)
    recursos_registrados = anterior.get('recursos', []) if anterior else []
    recursos_bloqueo = set(recursos)
    recursos_bloqueo.update(recursos_registrados)
    claves = ['op:' + op] + ['recurso:' + r for r in recursos_bloqueo]

    def ejecutar():
        actual = almacen.leer_op(op)
        if actual and actual['estado'] in ('EMITIDO', 'NOTIFICADO'):
            return error(409, 'no_compensable', 'la operacion ya fue emitida')
        if actual and actual['estado'] == 'RESERVADO':
            for recurso in actual.get('recursos', []):
                cupo = almacen.leer_cupo(recurso, S['capacidad'])
                almacen.guardar_cupo(recurso, cupo + 1)
            actual['estado'] = 'LIBERADO'
            almacen.guardar_op(op, actual)
        elif not actual:  # si llega antes que reservar, queda anotada como LIBERADO
            almacen.guardar_op(op, {'estado': 'LIBERADO', 'recursos': list(recursos)})
        return 200, {'estado': 'LIBERADO'}

    return con_bloqueos(claves, ejecutar)


def emitir(op, recursos):
    """Paso pivote: despues de esto NO hay vuelta atras. Idempotente.
    Respuestas:  200 {'estado': 'EMITIDO'}  |  409 op_liberada (si ya se habia liberado)"""
    def ejecutar():
        anterior = almacen.leer_op(op)
        if anterior and anterior['estado'] == 'LIBERADO':
            return error(409, 'op_liberada', 'la operacion ya fue liberada')
        if anterior and anterior['estado'] in ('EMITIDO', 'NOTIFICADO'):
            return 200, {'estado': 'EMITIDO'}
        almacen.guardar_op(op, {
            'estado': 'EMITIDO',
            'recursos': anterior.get('recursos', list(recursos)) if anterior else list(recursos),
        })
        return 200, {'estado': 'EMITIDO'}

    return con_bloqueos(['op:' + op], ejecutar)


def notificar(op, recursos):
    """Ultimo paso: avisar. Se puede reintentar todas las veces que haga falta (idempotente).
    Respuesta:  200 {'estado': 'NOTIFICADO'}"""
    def ejecutar():
        anterior = almacen.leer_op(op)
        if not anterior or anterior['estado'] != 'NOTIFICADO':
            almacen.guardar_op(op, {
                'estado': 'NOTIFICADO',
                'recursos': anterior.get('recursos', list(recursos)) if anterior else list(recursos),
            })
        return 200, {'estado': 'NOTIFICADO'}

    return con_bloqueos(['op:' + op], ejecutar)


# ------------------------------------------------------------------ lo de abajo ya viene resuelto
def _registrar(accion, funcion):
    @app.post(ruta(I, accion))
    def manejador(s):
        c = s.cuerpo or {}
        op, recursos = c.get(CAMPO_OP), c.get(CAMPO_REC)
        if not isinstance(op, str) or not op:
            return error(400, 'falta_' + CAMPO_OP, 'falta el campo ' + CAMPO_OP)
        if accion == 'reservar' and (
                not isinstance(recursos, list) or not 1 <= len(recursos) <= 2
                or not all(isinstance(r, str) and r for r in recursos)
                or len(set(recursos)) != len(recursos)):
            return error(400, 'recursos_invalidos', CAMPO_REC + ' debe ser una lista de 1 o 2 nombres distintos')
        if not isinstance(recursos, list):
            recursos = []
        codigo, cuerpo = funcion(op, recursos)
        return codigo, cuerpo


for _accion, _funcion in (('reservar', reservar), ('liberar', liberar), ('emitir', emitir), ('notificar', notificar)):
    _registrar(_accion, _funcion)


@app.get('/salud')
def salud(s):
    return 200, {'servicio': S['id'], 'ok': True}


@app.get('/estado')
def estado(s):
    return 200, dict(almacen.volcado(), servicio=S['id'], capacidad=S['capacidad'])


@app.get('/hora')
def hora(s):
    """Hora de ESTE servidor (su reloj va desfasado: asi son los relojes fisicos, Clase 10)."""
    return 200, {'hora': time.time() + CFG['desfase'][I]}


if __name__ == '__main__':
    app.ejecutar(S['puerto'])
