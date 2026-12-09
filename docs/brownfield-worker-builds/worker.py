import hashlib
import json
import signal
import subprocess
from pathlib import Path

from PIL import ImageFont
from runtime_state import WORKER_HEALTH_PORT, role_workspace, serve_health, stop_on_sigterm

JQ = Path("/usr/local/bin/jq")
FONT = Path("/usr/local/share/fonts/DejaVuSans.ttf")
FIXTURE = Path(__file__).with_name("fixture.json")


def _run_fixture(work: Path) -> None:
    jq_version = subprocess.check_output([JQ, "--version"], text=True, timeout=5).strip()
    label = subprocess.check_output(
        [JQ, "-er", '.documentId + ":" + .role', FIXTURE], text=True, timeout=5
    ).strip()
    font = ImageFont.truetype(str(FONT), size=16)
    if font.getmask(label).getbbox() is None:
        raise ValueError("Fixture produced no rendered glyphs")

    result = json.dumps(
        {
            "label": label,
            "jqVersion": jq_version,
            "jqSha256": hashlib.sha256(JQ.read_bytes()).hexdigest(),
            "fontName": font.getname(),
            "fontPath": str(FONT),
            "fontSha256": hashlib.sha256(FONT.read_bytes()).hexdigest(),
        }
    )
    (work / "result.json").write_text(result, encoding="utf-8")
    print(result, flush=True)


def _main() -> None:
    signal.signal(signal.SIGTERM, stop_on_sigterm)
    with role_workspace("worker") as work:
        _run_fixture(work)
        serve_health(WORKER_HEALTH_PORT)


if __name__ == "__main__":
    _main()
