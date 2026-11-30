"""El orquestador de la saga:   python3 orquestador.py
Recibe solicitudes (POST /sagas), ejecuta los pasos de CFG['pasos'] llamando a los servicios,
compensa si algo falla, guarda una bitacora en disco y avisa cada evento por WebSocket (/ws).

Reglas de la saga (iguales para todos los proyectos):
  * Cada llamada a un servicio usa el timeout CFG['timeout_paso'].  Resultado de una llamada:
      'OK' (codigo 200) | 'RECHAZO' (el servicio respondio otro codigo) | 'SIN_RESPUESTA' (timeout o caido)
  * Pasos 'reservar' (compensables): si fallan, se compensa lo ya hecho en orden inverso.
    Si fallo por SIN_RESPUESTA tambien se compensa ESE paso (no sabemos si alcanzo a ejecutarse).
  * Paso pivote ('emitir'): una sola llamada. Si falla, se compensan los pasos anteriores.
  * Ultimo paso ('notificar'): se reintenta hasta CFG['reintentos_final'] veces esperando
    CFG['espera_reintento'] segundos. Si no se logra, la saga termina COMPLETADA_SIN_NOTIFICAR.
  * Las compensaciones se reintentan (hasta CFG['reintentos_comp'] veces) hasta lograrlas.
  * Estado final:  COMPLETADA | COMPENSADA (fallo del paso 1 en adelante) | RECHAZADA (fallo del paso 0)
"""
import json
import os
import threading
import time

from cfg import CAMPO_OP, CAMPO_REC, CAMPO_SOL, CFG, DATOS, ruta, url
from mini import App, ServicioNoDisponible, error, llamar_servicio
import reloj_cristian

app = App('orquestador')
RUTA_BIT = os.path.join(DATOS, 'bitacora.log')
SAGAS = {}            # id de operacion -> saga (diccionario, ver nueva_saga)
EVENTOS = []          # todos los eventos, en orden (cada uno lleva su 'seq')
SEQ = 0               # ultimo numero de secuencia usado
CERROJO = threading.RLock()   # protege SEQ, EVENTOS, la bitacora y los envios por WebSocket


def nueva_saga(op, solicitante, recursos):
    return {'op': op, 'solicitante': solicitante, 'recursos': recursos, 'estado': 'EN_CURSO',
            'fallo': None, 'incierto': False, 'motivo': None,
            'pasos': [{'nombre': p['nombre'], 'estado': 'PENDIENTE'} for p in CFG['pasos']]}


def resumen(s):
    return {'op': s['op'], 'estado': s['estado'], 'motivo': s['motivo'],
            'pasos': [{'nombre': p['nombre'], 'estado': p['estado']} for p in s['pasos']]}


def anotar(entrada):
    """Gancho: agrega datos a cada evento antes de escribirlo (lo usa el modulo extra)."""
    pass


def hablar(i, accion, cuerpo):
    """Hace la llamada HTTP al servicio i. Devuelve (codigo, datos). Lanza ServicioNoDisponible."""
    codigo, datos = llamar_servicio(url(i, ruta(i, accion)), 'POST', cuerpo, espera=CFG['timeout_paso'])
    return codigo, datos


# ------------------------------------------------------------------ bitacora y WebSocket
def registrar(evento):
    """Agrega un evento a la bitacora y lo difunde. evento es un dict con al menos 'tipo' y 'op'."""
    global SEQ
    with CERROJO:
        entrada = dict(evento, seq=SEQ + 1, t=time.time())
        anotar(entrada)
        with open(RUTA_BIT, 'a', encoding='utf-8') as archivo:
            archivo.write(json.dumps(entrada, ensure_ascii=False) + '\n')
            archivo.flush()
            os.fsync(archivo.fileno())
        SEQ = entrada['seq']
        EVENTOS.append(entrada)
        difundir(entrada)
        return entrada


def difundir(entrada):
    """Manda el evento a todas las pantallas conectadas por WebSocket."""
    for conexion in app.conexiones():
        # solo envia eventos sueltos cuando al_conectar ya mando el estado inicial
        if getattr(conexion, 'estado_enviado', False):
            conexion.enviar(entrada)


def al_conectar(conexion):
    """Se llama cuando una pantalla se conecta a /ws.  conexion.consulta trae lo que vaya despues del ?"""
    with CERROJO:
        conexion.enviar({'tipo': 'estado', 'seq': SEQ, 'sagas': [resumen(s) for s in SAGAS.values()]})
        desde = conexion.consulta.get('desde')
        if desde is not None:
            try:
                ultimo = int(desde)
            except ValueError:
                conexion.cerrar()
                return
            for entrada in EVENTOS:
                if entrada['seq'] > ultimo:
                    conexion.enviar(entrada)
        conexion.estado_enviado = True


# ------------------------------------------------------------------ la saga
def llamar_paso(s, n, accion):
    """Ejecuta la accion ('reservar', 'liberar', 'emitir' o 'notificar') del paso n de la saga s.
    Devuelve 'OK', 'RECHAZO' o 'SIN_RESPUESTA' segun las reglas de arriba."""
    servicio = CFG['pasos'][n]['servicio']
    cuerpo = {CAMPO_OP: s['op'], CAMPO_REC: [s['recursos'][min(n, 2)]]}  # pasos 3 y 4 usan el 3er recurso
    try:
        codigo, _ = hablar(servicio, accion, cuerpo)
    except ServicioNoDisponible:
        return 'SIN_RESPUESTA'
    return 'OK' if codigo == 200 else 'RECHAZO'


def correr_saga(s):
    """Lleva la saga hasta un estado final. Tambien sirve para RETOMAR una saga a medias (ver recuperar):
    no repitas los pasos que ya estan OK, y si ya hay un fallo registrado (s['fallo']) sigue con la compensacion."""
    op = s['op']
    pasos = CFG['pasos']

    # fase 1: ejecucion de los pasos en orden si no hay un fallo registrado
    if s['fallo'] is None:
        for n, paso in enumerate(pasos):
            if s['pasos'][n]['estado'] == 'OK':
                continue
            with CERROJO:
                registrar({'tipo': 'paso_intento', 'op': op, 'paso': n, 'nombre': paso['nombre']})
            intentos = CFG['reintentos_final'] if paso.get('reintentable') else 1
            resultado = 'SIN_RESPUESTA'
            for intento in range(intentos):
                if intento > 0:
                    time.sleep(CFG['espera_reintento'])
                resultado = llamar_paso(s, n, paso['accion'])
                if resultado == 'OK':
                    break
            if resultado == 'OK':
                with CERROJO:
                    registrar({'tipo': 'paso_ok', 'op': op, 'paso': n, 'nombre': paso['nombre']})
                    s['pasos'][n]['estado'] = 'OK'
            elif paso.get('reintentable'):
                with CERROJO:
                    registrar({'tipo': 'fin', 'op': op, 'estado': 'COMPLETADA_SIN_NOTIFICAR'})
                    s['pasos'][n]['estado'] = 'FALLO'
                    s['motivo'] = resultado
                    s['estado'] = 'COMPLETADA_SIN_NOTIFICAR'
                return
            else:
                with CERROJO:
                    incierto = (resultado == 'SIN_RESPUESTA')
                    registrar({
                        'tipo': 'paso_fallo',
                        'op': op,
                        'paso': n,
                        'nombre': paso['nombre'],
                        'motivo': resultado,
                        'incierto': incierto,
                    })
                    s['pasos'][n]['estado'] = 'FALLO'
                    s['fallo'] = n
                    s['incierto'] = incierto
                    s['motivo'] = resultado
                break
        else:
            with CERROJO:
                registrar({'tipo': 'fin', 'op': op, 'estado': 'COMPLETADA'})
                s['estado'] = 'COMPLETADA'
            return

    # fase 2: compensacion en orden inverso desde el paso que fallo
    fallo = s['fallo']
    for n in range(fallo, -1, -1):
        paso = pasos[n]
        accion_comp = paso.get('compensa')
        if not accion_comp:
            continue
        estado_paso = s['pasos'][n]['estado']
        # si fallo por timeout (incierto), tambien se libera ese mismo paso antes que los anteriores
        if estado_paso == 'OK' or (n == fallo and s['incierto'] and estado_paso != 'COMPENSADO'):
            for intento in range(CFG['reintentos_comp']):
                if intento > 0:
                    time.sleep(CFG['espera_reintento'])
                if llamar_paso(s, n, accion_comp) == 'OK':
                    with CERROJO:
                        registrar({'tipo': 'comp_ok', 'op': op, 'paso': n, 'nombre': paso['nombre']})
                        s['pasos'][n]['estado'] = 'COMPENSADO'
                    break

    with CERROJO:
        estado_final = 'RECHAZADA' if fallo == 0 else 'COMPENSADA'
        registrar({'tipo': 'fin', 'op': op, 'estado': estado_final})
        s['estado'] = estado_final


def recuperar():
    """Se llama al arrancar. Lee la bitacora (si existe), reconstruye SAGAS, SEQ y EVENTOS, y vuelve a
    lanzar (en hilos) las sagas que quedaron a medias."""
    global SEQ
    if not os.path.exists(RUTA_BIT):
        return
    with CERROJO:
        SAGAS.clear()
        EVENTOS.clear()
        SEQ = 0
        with open(RUTA_BIT, 'r', encoding='utf-8') as f:
            lineas = f.readlines()
        validas = []
        truncada = False
        for linea in lineas:
            texto = linea.strip()
            if not texto:
                continue
            try:
                entrada = json.loads(texto)
            except ValueError:  # ignora una ultima linea cortada si el proceso murio escribiendo
                truncada = True
                continue
            validas.append(texto)
            EVENTOS.append(entrada)
            seq = entrada.get('seq', 0)
            if isinstance(seq, int) and seq > SEQ:
                SEQ = seq
            op = entrada.get('op')
            tipo = entrada.get('tipo')
            if tipo == 'inicio' and op:
                sol = entrada.get('solicitante') or entrada.get(CAMPO_SOL, '')
                rec = entrada.get('recursos') or entrada.get(CAMPO_REC, [])
                SAGAS[op] = nueva_saga(op, sol, rec)
                continue
            saga = SAGAS.get(op)
            if not saga:
                continue
            if tipo == 'paso_ok':
                saga['pasos'][entrada['paso']]['estado'] = 'OK'
            elif tipo == 'paso_fallo':
                n = entrada['paso']
                saga['pasos'][n]['estado'] = 'FALLO'
                saga['fallo'] = n
                saga['incierto'] = bool(entrada.get('incierto', False))
                saga['motivo'] = entrada.get('motivo')
            elif tipo == 'comp_ok':
                saga['pasos'][entrada['paso']]['estado'] = 'COMPENSADO'
            elif tipo == 'fin':
                saga['estado'] = entrada['estado']
        if truncada or (lineas and not lineas[-1].endswith('\n')):
            with open(RUTA_BIT, 'w', encoding='utf-8') as f:
                if validas:
                    f.write('\n'.join(validas) + '\n')
                f.flush()
                os.fsync(f.fileno())
        pendientes = [s for s in SAGAS.values() if s['estado'] == 'EN_CURSO']

    for s in pendientes:
        threading.Thread(target=correr_saga, args=(s,), daemon=True).start()


# ------------------------------------------------------------------ lo de abajo ya viene resuelto
@app.get('/salud')
def salud(s):
    return 200, {'servicio': 'orquestador', 'ok': True, 'sagas': len(SAGAS)}


@app.post('/sagas')
def crear(s):
    c = s.cuerpo or {}
    op, sol, rec = c.get(CAMPO_OP), c.get(CAMPO_SOL), c.get(CAMPO_REC)
    if not (isinstance(op, str) and op and isinstance(sol, str) and sol and isinstance(rec, list)
            and len(rec) == 3 and all(isinstance(r, str) and r for r in rec)):
        return error(400, 'solicitud_invalida', 'se necesita %s, %s y %s (lista de 3)' % (CAMPO_OP, CAMPO_SOL, CAMPO_REC))
    with CERROJO:
        if op in SAGAS:                                 # mismo id: es la misma solicitud, no se repite
            return 200, resumen(SAGAS[op])
        saga = nueva_saga(op, sol, rec)
        SAGAS[op] = saga
        registrar({'tipo': 'inicio', 'op': op, 'solicitante': sol, 'recursos': rec})
    threading.Thread(target=correr_saga, args=(saga,), daemon=True).start()
    return 202, resumen(saga)


@app.get('/sagas/<op>')
def ver(s):
    saga = SAGAS.get(s.parametros['op'])
    return (200, resumen(saga)) if saga else error(404, 'saga_no_existe', 'no existe esa operacion')


@app.get('/sagas')
def listar(s):
    return 200, [resumen(x) for x in SAGAS.values()]


app.websocket('/ws', al_conectar)

@app.get('/offsets')
def offsets(s):
    return 200, reloj_cristian.informe()

if __name__ == '__main__':
    try:
        recuperar()
    except NotImplementedError:
        print('AVISO: recuperar() todavia no esta implementada; el orquestador arranca sin recuperar la bitacora', flush=True)
    threading.Thread(target=reloj_cristian.sincronizar, daemon=True).start()
    app.ejecutar(CFG['puertos']['orquestador'])
