"""Export a policy collection with the runtime files needed by Mini-SWE."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

from transharness.evaluation.launch import safe_bundle


def export(source: Path, output: Path):
    metadata=safe_bundle(source)
    if metadata.get('harness', 'mini-swe') != 'mini-swe':
        raise ValueError('This exporter targets Mini-SWE; use the matching native harness adapter')
    if output.exists():raise FileExistsError(output)
    output.mkdir(parents=True)
    for relative in metadata['plugin_sha256']:
        target=output/relative;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source/relative,target)
    package=Path(__file__).resolve().parents[1]
    code={}
    for relative in ['__init__.py','runtime/__init__.py','runtime/api.py','runtime/adapter.py','runtime/check.py','runtime/trajectory.py']:
        target=output/'code/transharness'/relative
        target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(package/relative,target)
        code['transharness/'+relative]=hashlib.sha256(target.read_bytes()).hexdigest()
    target=output/'code/mini_bundle.py';shutil.copyfile(package/'evaluation/mini_bundle.py',target)
    code['mini_bundle.py']=hashlib.sha256(target.read_bytes()).hexdigest()
    metadata['code_sha256']=code
    (output/'bundle.json').write_text(json.dumps(metadata,indent=2)+'\n')
    safe_bundle(output)
    return metadata


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();export(args.source.resolve(),args.output.resolve())


if __name__=='__main__':main()
