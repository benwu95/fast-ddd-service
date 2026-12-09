import signal

from runtime_state import API_PORT, role_workspace, serve_health, stop_on_sigterm


def _main() -> None:
    signal.signal(signal.SIGTERM, stop_on_sigterm)
    with role_workspace("api") as work:
        (work / "started").touch()
        serve_health(API_PORT)


if __name__ == "__main__":
    _main()
