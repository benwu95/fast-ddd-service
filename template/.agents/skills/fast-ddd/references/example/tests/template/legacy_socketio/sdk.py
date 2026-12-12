from importlib import import_module

_socketio = import_module("socketio")
ConnectionError = import_module("socketio.exceptions").ConnectionError
EngineIOServer = import_module("engineio").AsyncServer


def __getattr__(name: str) -> object:
    return getattr(_socketio, name)
