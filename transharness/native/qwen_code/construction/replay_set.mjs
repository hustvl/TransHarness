import fs from 'node:fs';
import {replay} from '../runtime/replay.mjs';
import {loadHosts} from '../runtime/host.mjs';
let input=''; for await(const chunk of process.stdin) input+=chunk;
const request=JSON.parse(input), results={};
for(const path of request.paths) {
  try { const result=replay(JSON.parse(fs.readFileSync(path,'utf8')), request.manifest?loadHosts(request.manifest):[], {collectEvents:false});
    results[path]={activations:result.activations};
  } catch(e) {results[path]={error:String(e)};}
}
process.stdout.write(JSON.stringify(results));
