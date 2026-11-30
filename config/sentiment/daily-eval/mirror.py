"""Copy complete, digest-checked forecast seals from CN02 to the local ledger."""

import argparse
import json
import os
import subprocess
from datetime import date
from hashlib import sha256
from pathlib import Path

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10"]
REMOTE = "/srv/agentdock/quanthus-ops/p11-759-daily-eval/sealed"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    root = args.destination
    root.mkdir(parents=True, exist_ok=True)
    files = subprocess.check_output(
        [*SSH, "CN02", f"find {REMOTE} -mindepth 2 -maxdepth 2 -name SEALED.json -print"],
        text=True,
    )
    for filename in files.splitlines():
        parent = Path(filename).parent
        session = date.fromisoformat(parent.name).isoformat()
        if parent != Path(REMOTE) / session:
            raise ValueError("MIRROR_REMOTE_PATH_MISMATCH")
        target = root / session
        if target.exists():
            continue
        tmp = root / f".{session}.copy"
        tmp.mkdir(exist_ok=True)
        subprocess.run(
            ["rsync", "-r", "-e", " ".join(SSH), f"CN02:{parent}/", str(tmp) + "/"], check=True
        )
        receipt = json.loads((tmp / "SEALED.json").read_bytes())
        if receipt["result_date"] != session:
            raise ValueError("MIRROR_SESSION_MISMATCH")
        for name, expected in receipt["members"].items():
            path = tmp / name
            if not path.resolve().is_relative_to(tmp.resolve()):
                raise ValueError("MIRROR_MEMBER_OUT_OF_SCOPE")
            if sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError("MIRROR_MEMBER_MISMATCH")
        tmp.rename(target)
        print(session, receipt["counts"], flush=True)


if __name__ == "__main__":
    main()
