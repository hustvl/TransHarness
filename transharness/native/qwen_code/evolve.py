"""Expose the server's frozen native Qwen construction and selection workflow."""
import json
import os
from pathlib import Path
import subprocess
import sys

from .construction import session, selection, validate
from .runtime.runtime import verify


def evolve(args):
    if not args.config:
        raise ValueError("--config is required for native Qwen Code evolution")
    config = json.loads(args.config.read_text())
    if args.model or args.model_config or args.baseline_settings:
        raise ValueError("Qwen construction uses the native baseline captured in the source archive")
    runtime = Path(config["runtime"]).resolve(strict=True)
    verify(runtime, quiet=True)
    root = args.output.resolve()
    if root.exists():
        raise FileExistsError(root)
    proposal = root / "construction"
    manifest = session.prepare(proposal, pair_ids=args.pair, archive=args.archive.resolve(strict=True),
                               image=config.get("image", args.image), runtime=runtime)
    if not manifest["pairs"]:
        raise ValueError("No task has both a successful and an unsuccessful execution")
    if not args.run:
        return {"pairs": len(manifest["pairs"]), "prepared": str(proposal), "model_calls": 0}
    credentials = args.credentials.resolve()
    env = os.environ.copy()
    if env.get("OPENAI_API_KEY") and not env.get("QWEN_API_KEY"):
        from dotenv import dotenv_values

        env["QWEN_API_KEY"] = dotenv_values(credentials).get("QWEN_API_KEY") or env["OPENAI_API_KEY"]

    def run(module, *options):
        subprocess.run([sys.executable, "-m", module, *map(str, options)], cwd=proposal / "code", env=env, check=True)
    run(session.__name__, "--root", proposal, "--batch", args.concurrency,
        "--image", manifest["image"], "--credentials", credentials)
    stage = root / "selection"
    selection.prepare(stage, proposal, image=manifest["image"])
    run(selection.__name__, "--root", stage, "--batch", args.concurrency,
        "--image", manifest["image"], "--credentials", credentials, "--finish")
    selected = json.loads((stage / "selection.json").read_text())["selected"]
    if not selected:
        return {"pairs": len(manifest["pairs"]), "selected": [], "bundle": None}
    # Bundle construction and replay execute the frozen selection code as on the server.
    output = root / "bundle"
    run(selection.__name__, "--root", stage, "--bundle", output, "--bundle-name", args.name)
    run(validate.__name__, "--bundle", output, "--source", proposal, "--output", root / "validation")
    return {"pairs": len(manifest["pairs"]), "selected": selected, "bundle": str(output),
            "validation": str(root / "validation/combined-validation.json")}
