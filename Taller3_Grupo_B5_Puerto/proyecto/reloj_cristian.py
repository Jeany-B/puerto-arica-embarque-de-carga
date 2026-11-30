"""Sincronizacion de relojes con el algoritmo de Cristian (Clase 10).
El orquestador le pregunta la hora a cada servicio (GET /hora), mide cuanto demoro la ida y vuelta (RTT) y
estima la diferencia entre el reloj del servicio y el suyo. De varias muestras se queda con la de MENOR RTT.
  offset estimado = hora_servidor + RTT/2 - t_recibido      (positivo = el servicio va adelantado)"""
import threading
import time

from cfg import CFG, url
from mini import ServicioNoDisponible, llamar_servicio

MUESTRAS = 5
_estado = {}                  # id del servicio -> {'offset', 'rtt', 'rtts', 'muestras'}
_m = threading.Lock()


def medir(i):
    """Una muestra: pide GET /hora al servicio i. Devuelve (rtt, offset) de ESA muestra."""
    inicio = time.monotonic()
    codigo, datos = llamar_servicio(url(i, '/hora'), 'GET', None, 2)
    rtt = time.monotonic() - inicio
    recibido = time.time()
    if codigo != 200 or not isinstance(datos, dict) or not isinstance(datos.get('hora'), (int, float)):
        raise ServicioNoDisponible('El servicio no entrego su hora')
    return rtt, datos['hora'] + rtt / 2 - recibido  # hora estimada del servicio menos hora local


def estimar(muestras):
    """muestras: lista de (rtt, offset). Devuelve la (rtt, offset) de MENOR rtt (la mas confiable)."""
    return min(muestras, key=lambda muestra: muestra[0])


def sincronizar():
    """Mide MUESTRAS veces a cada servicio y guarda en _estado[id] el resultado:
       {'offset': ..., 'rtt': ..., 'rtts': [todos los rtt], 'muestras': cantidad}.
       Los servicios pueden estar todavia arrancando: reintenta hasta tener las muestras."""
    for i, servicio in enumerate(CFG['servicios']):
        muestras = []
        limite = time.monotonic() + 20
        while len(muestras) < MUESTRAS and time.monotonic() < limite:
            try:
                muestras.append(medir(i))
            except ServicioNoDisponible:
                time.sleep(0.5)
        if muestras:
            rtt, offset = estimar(muestras)
            with _m:
                _estado[servicio['id']] = {
                    'offset': offset, 'rtt': rtt,
                    'rtts': [muestra[0] for muestra in muestras], 'muestras': len(muestras),
                }


def informe():
    with _m:
        return {'servicios': dict(_estado)}
