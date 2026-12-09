#!/usr/bin/env python3
"""Check endpoint resolution after a failed native actor call, using isolated state."""
import argparse
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("aimdrop_native_smoke", ROOT / "scripts/native-smoke.py")
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, default=ROOT / "dist/AimDrop.app")
    bundle = parser.parse_args().app.resolve() / "Contents"
    prototype = ROOT / ".build/airfolder-pairing-prototype"
    with tempfile.TemporaryDirectory(prefix="actor-reconnect-", dir=ROOT / ".build") as folder:
        root = Path(folder)
        name = "AimDrop Actor Reconnect Check"
        client_env = {**os.environ, "AIRFOLDER_PAIRING_STATE_DIR": str(root / "client"), "AIRFOLDER_EXPECTED_NAME": name}
        # The helper inherits the worker's environment. Its first resolution
        # fails as it did on a connection left stale by AWDL readdressing.
        os.environ["AIRFOLDER_PROBE_STALE_RESOLVE"] = "1"
        try:
            worker = smoke.Worker(bundle, root, name)
        finally:
            os.environ.pop("AIRFOLDER_PROBE_STALE_RESOLVE")
        try:
            native = worker.event("ready")["native"]
            client = subprocess.Popen([prototype, "--client", str(native["prepair_port"]), str(native["pairing_port"])],
                                      cwd=ROOT, env={**client_env, "AIRFOLDER_CLIENT_RESOLVE_AFTER_PAIRING": "1"},
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            output, _ = client.communicate(worker.event("pairing_pin")["code"] + "\n", timeout=30)
            assert client.returncode == 0 and "pin_pairing_resolve=ok" in output, output
            worker.event("pairing_closed")
            log = worker.log_path.read_text()
            assert log.count("native_file_endpoint_retry") == 1, "Failed call was not retried exactly once"
            result = subprocess.run([prototype, "--reconnect", str(native["prepair_port"]), "normal"],
                                    cwd=ROOT, env=client_env, text=True, capture_output=True, timeout=35)
            assert result.returncode == 0 and "restart_pair_verify_http3=ok" in result.stdout, result.stdout
            assert worker.log_path.read_text().count("native_file_endpoint_retry") == 1, "Healthy call was retried"
            print("PASS: a failed endpoint call after PIN pairing is retried once and delivered; "
                  "later PairVerify, resolution and HTTP3 need no retry")
        finally:
            worker.close()


if __name__ == "__main__":
    main()
