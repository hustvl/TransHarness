"""Replay thresholds and independent semantic review in native Qwen sessions."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import traceback
from transharness.evolution.selection import threshold, read_review
from .common import (
    PACKAGE,
    REPO,
    DEFAULT_IMAGE,
    CANDIDATE_FILES,
    sha,
    write_json,
    snapshot,
    freeze_code,
    code_hashes,
    verify_frozen,
)
from .session import run_phase, load_key, batch

RULES = PACKAGE / "selection-rules.json"


def prepare(root, source, image=DEFAULT_IMAGE, rules_path=RULES):
    if root.exists():
        raise FileExistsError(root)
    source = source.resolve()
    proposal = verify_frozen(source)
    rules = json.loads(rules_path.read_text())
    if rules != json.loads(RULES.read_text()):
        raise ValueError("Selection rules must match the published rules")
    root.mkdir(parents=True)
    freeze_code(root)
    shutil.copyfile(rules_path, root / "selection-rules.json")
    shutil.copyfile(source / "baseline-settings.json", root / "baseline-settings.json")
    inputs = {
        str(p.relative_to(root)): sha(p)
        for p in (root / "baseline-settings.json", root / "selection-rules.json")
    }
    pairs = {}
    for pair in proposal["pairs"]:
        path = source / pair / "summary.json"
        if not path.is_file():
            pairs[pair] = {
                "threshold": {
                    "passed": False,
                    "failed": ["proposal did not finish (no summary.json)"],
                }
            }
            continue
        summary = json.loads(path.read_text())
        dest = root / pair
        dest.mkdir()
        shutil.copyfile(path, dest / "source-summary.json")
        inputs[f"{pair}/source-summary.json"] = sha(dest / "source-summary.json")
        if not summary.get("materialized"):
            pairs[pair] = {
                "threshold": {"passed": False, "failed": ["no materialized patch"]}
            }
            continue
        pairs[pair] = {
            "threshold": threshold(summary["final"], rules),
            "review_outcome": summary.get("review_outcome"),
            "last_session": json.loads(
                (source / pair / "final/bundle.json").read_text()
            )["last_session"],
        }
        if pairs[pair]["threshold"]["passed"]:
            snapshot(source / pair / "final/candidate", dest / "candidate")
            shutil.copytree(source / pair / "pair", dest / "pair")
            write_json(
                dest / "candidate/provenance.json",
                {
                    "last_session": pairs[pair]["last_session"],
                    "proposal_review_outcome": summary.get("review_outcome"),
                },
            )
            for p in sorted(dest.rglob("*")):
                if p.is_file():
                    inputs[str(p.relative_to(root))] = sha(p)
    manifest = {
        **{
            k: proposal[k]
            for k in (
                "agent",
                "model",
                "endpoint",
                "runtime",
                "runtime_manifest_sha256",
                "key_env",
            )
        },
        "stage": "selection",
        "rules": rules,
        "source": str(source),
        "source_variant": proposal["variant"],
        "image": image,
        "review": [p for p, e in pairs.items() if e["threshold"]["passed"]],
        "code_sha256": code_hashes(),
        "input_sha256": inputs,
        "historical_replay": (
            "final model-visible text and canonical result order; no hook journal"
        ),
    }
    write_json(root / "thresholds.json", pairs)
    manifest["input_sha256"]["thresholds.json"] = sha(root / "thresholds.json")
    write_json(root / "manifest.json", manifest)
    return manifest


def review_pair(root, pair, image=DEFAULT_IMAGE, **kwargs):
    m = verify_frozen(root)
    directory = root / pair
    baseline = json.loads((root / "baseline-settings.json").read_text())
    summary = run_phase(
        root,
        directory,
        "selector",
        baseline,
        image,
        candidate=directory / "candidate",
        **kwargs,
    )
    summary.update(
        pair=pair, model=m["model"], **read_review(directory / "selector/out")
    )
    write_json(directory / "summary.json", summary)
    return summary


def finish(root):
    manifest = verify_frozen(root)
    pairs = {}
    for pair, record in json.loads((root / "thresholds.json").read_text()).items():
        entry = dict(record)
        entry["selected"] = False
        if record["threshold"]["passed"]:
            path = root / pair / "summary.json"
            summary = (
                json.loads(path.read_text())
                if path.is_file()
                else {"protocol_error": "review did not run"}
            )
            entry["semantic"] = {
                k: summary[k]
                for k in (
                    "verdicts",
                    "passed",
                    "protocol_error",
                    "exit_status",
                    "model",
                    "usage",
                )
                if k in summary
            }
            review = read_review(root / pair / "selector/out", manifest["rules"]["semantic_checks"])
            entry["selected"] = (
                summary.get("exit_status") == "finished"
                and "protocol_error" not in summary
                and summary.get("passed") is True
                and review.get("passed") is True
            )
        pairs[pair] = entry
    result = {
        "source": manifest["source"],
        "rules": manifest["rules"]["version"],
        "review_model": manifest["model"],
        "selected": [p for p, e in pairs.items() if e["selected"]],
        "pairs": pairs,
    }
    write_json(root / "selection.json", result)
    return result


def build_bundle(root, output, name):
    from .bundle import build

    selection = finish(root)
    if not selection["selected"]:
        raise ValueError("nothing selected")
    return build(
        Path(selection["source"]),
        selection["selected"],
        output,
        name,
        selection_root=root,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--source", type=Path)
    p.add_argument("--prepare", action="store_true")
    p.add_argument("--pair")
    p.add_argument("--batch", type=int)
    p.add_argument("--finish", action="store_true")
    p.add_argument("--bundle", type=Path)
    p.add_argument("--bundle-name")
    p.add_argument("--image", default=DEFAULT_IMAGE)
    p.add_argument(
        "--credentials", type=Path, default=Path(".env")
    )
    a = p.parse_args()
    root = a.root.resolve()
    if a.prepare:
        if a.source is None:
            p.error("--prepare needs --source")
        print(json.dumps(prepare(root, a.source, image=a.image), ensure_ascii=False))
    if (a.pair or a.batch or a.finish or a.bundle) and PACKAGE.resolve() != (
        root / "code/transharness/native/qwen_code/construction"
    ).resolve():
        arguments = [v for v in sys.argv[1:] if v != "--prepare"]
        arguments[arguments.index("--root") + 1] = str(root)
        if "--credentials" in arguments:
            arguments[arguments.index("--credentials") + 1] = str(
                a.credentials.resolve()
            )
        else:
            arguments += ["--credentials", str(a.credentials.resolve())]
        if "--source" in arguments:
            position = arguments.index("--source")
            del arguments[position : position + 2]
        subprocess.run(
            [sys.executable, "-m", "transharness.native.qwen_code.construction.selection", *arguments],
            cwd=root / "code",
            check=True,
        )
        return
    if a.pair:
        load_key(a.credentials)
        try:
            print(json.dumps(review_pair(root, a.pair, a.image), ensure_ascii=False))
        except Exception:
            (root / a.pair / "failure.txt").write_text(traceback.format_exc())
            raise
    if a.batch:
        m = verify_frozen(root)
        batch(
            root,
            m["review"],
            a.batch,
            "transharness.native.qwen_code.construction.selection",
            a.credentials.resolve(),
            a.image,
        )
    if a.finish or a.batch:
        print(json.dumps(finish(root), ensure_ascii=False))
    if a.bundle:
        if not a.bundle_name:
            p.error("--bundle needs --bundle-name")
        print(
            json.dumps(
                build_bundle(root, a.bundle.resolve(), a.bundle_name),
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
