"""Candidate load/replay checker, deliberately without a reward or promotion stage."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import subprocess
import shutil
from transharness.native.deepseek.construction.bundle import ModuleBundle
from .generation import GenerationStore
from transharness.native.zcode.construction.backend import build, register, write_json, HERE

class ReplayEvidenceError(ValueError):
    """A requested effect needs facts absent from the recorded trajectory."""

def check(out: Path, parent: ModuleBundle, library: Path, zcode: Path, destination: Path, traces: list[Path], node: str='node') -> dict:
    if destination.exists(): raise FileExistsError(destination)
    destination.mkdir(parents=True)
    metadata=json.loads((out/'patch.json').read_text())
    name,slot=metadata['name'],metadata['slot']
    staged_library = destination/'library'
    if library.exists(): shutil.copytree(library, staged_library)
    else: staged_library.mkdir()
    provenance=register(staged_library,slot,name,out/'candidate.ts')
    child=parent.add_one(bundle_id=metadata.get('bundle_id',name),slot=slot,variant=name)
    store=GenerationStore(destination/'generations')
    store.write_bundle(parent);store.write_bundle(child)
    frozen=destination/'bundle'
    manifest=build(child,staged_library,frozen,zcode,node,parent)
    replay=[]
    for index,trace in enumerate(traces):
        target=destination/f'replay-{index:04d}.json'
        process = subprocess.run([node,str(HERE/'runner.mjs'),'replay',str(zcode),str(frozen),str(trace),str(target)],capture_output=True,text=True)
        if process.returncode and target.is_file():
            failure = json.loads(target.read_text()).get('error', {})
            if failure.get('code') == 'UNSUPPORTED_REPLAY_FACT':
                raise ReplayEvidenceError(failure['message'])
        process.check_returncode()
        value=json.loads(target.read_text())
        replay.append({'input':str(trace),'output':str(target),'interventions':value['evolution']['audit']})
    result={'schemaVersion':1,'bundleDigest':manifest['digest'],'child':child.to_dict(),'provenance':provenance,'gateBuildReplayPassed':True,'replay':replay,'promoted':False,'effectivenessEvaluated':False}
    write_json(destination/'check.json',result);return result

def main() -> None:
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True);p.add_argument('--parent',type=Path,required=True);p.add_argument('--library',type=Path,required=True);p.add_argument('--zcode',type=Path,required=True);p.add_argument('--destination',type=Path,required=True);p.add_argument('--trace',type=Path,action='append',default=[]);p.add_argument('--node',default='node');a=p.parse_args()
    result=check(a.out.resolve(),ModuleBundle.from_dict(json.loads(a.parent.read_text())),a.library.resolve(),a.zcode.resolve(),a.destination.resolve(),[p.resolve() for p in a.trace],a.node)
    print(json.dumps({'bundleDigest':result['bundleDigest'],'gateBuildReplayPassed':True,'promoted':False,'effectivenessEvaluated':False}))
if __name__=='__main__':main()
