#!/usr/bin/env python3
"""Check startup with a pairing IRK dated in an earlier month, using isolated state."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("aimdrop_native_smoke", ROOT / "scripts/native-smoke.py")
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)
# Foundation encodes JSON dates as seconds since 2001-01-01T00:00:00Z.
REFERENCE_DATE = 978307200
KEPT = ("version", "signingSeed", "serverID", "deviceID", "peers", "presentedName", "presentedAvatarDigest")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, default=ROOT / "dist/AimDrop.app")
    bundle = parser.parse_args().app.resolve() / "Contents"
    prototype = ROOT / ".build/airfolder-pairing-prototype"
    with tempfile.TemporaryDirectory(prefix="irk-renewal-", dir=ROOT / ".build") as folder:
        root = Path(folder)
        name = "AimDrop IRK Renewal Check"
        client_env = {**os.environ, "AIRFOLDER_PAIRING_STATE_DIR": str(root / "client"), "AIRFOLDER_EXPECTED_NAME": name}
        state = root / "state/Pairing/identity.json"
        worker = smoke.Worker(bundle, root, name)
        try:
            native = worker.event("ready")["native"]
            client = subprocess.Popen([prototype, "--client", str(native["prepair_port"]), str(native["pairing_port"])],
                                      cwd=ROOT, env=client_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True)
            output, _ = client.communicate(worker.event("pairing_pin")["code"] + "\n", timeout=20)
            assert client.returncode == 0, output
            worker.event("pairing_closed")
            worker.close()

            # macOS 27 Rapport derives the auth tag only for the current local
            # calendar month; 40 days back is always an earlier month.
            stale = dict(json.loads(state.read_bytes()), dateAdded=time.time() - REFERENCE_DATE - 40 * 86400)
            state.write_text(json.dumps(stale))
            worker = smoke.Worker(bundle, root, name)
            native = worker.event("ready")["native"]
            renewed = state.read_bytes()
            current = json.loads(renewed)
            if "native_irk_renewed" in worker.log_path.read_text():
                assert all(current[field] == stale[field] for field in KEPT), "Renewal changed more than the IRK date"
                assert current["irk"] != stale["irk"] and abs(current["dateAdded"] - (time.time() - REFERENCE_DATE)) < 120
                outcome = "re-dated only irk/dateAdded"
            else:
                assert current == stale, "Identity changed although its auth tag still worked"
                outcome = "kept the identity (this system still accepts the earlier month)"
            result = subprocess.run([prototype, "--reconnect", str(native["prepair_port"]), "normal"],
                                    cwd=ROOT, env=client_env, text=True, capture_output=True, timeout=35)
            assert result.returncode == 0 and "restart_pair_verify_http3=ok" in result.stdout, result.stdout
            assert "prepair_exchange=ready" not in worker.log_path.read_text(), "Renewal required a new PIN"
            worker.close()

            worker = smoke.Worker(bundle, root, name)
            worker.event("ready")
            assert state.read_bytes() == renewed, "Identity rewritten on a restart within the same month"
            print("PASS: earlier-month IRK starts the receiver; " + outcome
                  + "; PIN-paired client reconnects without a new PIN; no rewrite on restart")
        finally:
            worker.close()


if __name__ == "__main__":
    main()
