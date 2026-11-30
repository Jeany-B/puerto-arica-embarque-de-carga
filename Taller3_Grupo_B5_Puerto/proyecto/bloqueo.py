"""Bloqueo por clave: las funciones que usan la misma clave se ejecutan de a una.
Claves distintas pueden ejecutarse a la vez.

OJO con el interbloqueo (deadlock): si una operacion necesita varias claves y dos operaciones las piden
en distinto orden ([a, b] y [b, a]), cada una puede quedarse esperando a la otra para siempre."""
import threading

_candados = {}
_maestro = threading.Lock()   # protege el diccionario _candados mientras se crean candados nuevos


def _candado(clave):
    with _maestro:
        if clave not in _candados:
            _candados[clave] = threading.Lock()
        return _candados[clave]


def con_bloqueos(claves, funcion):
    """Toma TODAS las claves de la lista y recien ahi ejecuta funcion(). Devuelve lo que ella devuelva.
    Dos llamadas con claves en distinto orden no deben quedarse trabadas entre si."""
    # orden fijo y sin repetidos para evitar interbloqueos entre reservas cruzadas
    candados = [_candado(clave) for clave in sorted(set(claves))]
    adquiridos = []
    try:
        for candado in candados:
            candado.acquire()
            adquiridos.append(candado)
        return funcion()
    finally:
        for candado in reversed(adquiridos):
            candado.release()
