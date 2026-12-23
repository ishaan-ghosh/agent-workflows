// Restore the managed launcher if it is missing or the original link is back. No new ownership or state edits.
import assert from 'node:assert/strict'
import path from 'node:path'
import {fileURLToPath} from 'node:url'
import {Lifecycle} from './lib/lifecycle.mjs'
import {stableJson} from './lib/atomic.mjs'

const [action,userHome,codexHome,dataHome]=process.argv.slice(2)
const apply=action==='repair-launcher'
const errors=[]
const lifecycle=new Lifecycle({
  repoRoot:path.dirname(fileURLToPath(import.meta.url)),userHome,codexHome,dataHome,
  dryRun:!apply,output:{error:message=>errors.push(message),log:()=>{}}
})
const isLauncher=r=>r.targetRoot==='local_bin' && r.target==='codex'
async function check(){
  const state=await lifecycle.state()
  const release=await lifecycle.release()
  const resource=state.resources.find(isLauncher)
  const launcher=release.artifacts.find(isLauncher)
  // The restored bytes must be exactly those the installed release recorded.
  // Older releases share this launcher and can be repaired before an update.
  if(!resource || !launcher ||
     resource.installedSha256!==launcher.sha256 || resource.mode!==launcher.mode)
    throw Error('No matching managed launcher')
  const destination=lifecycle.resourcePath(resource)
  const live=await lifecycle.inspectFileLeaf(destination,'launcher')
  if(stableJson(live.snapshot)===stableJson({type:'file',sha256:launcher.sha256,mode:launcher.mode})) {
    console.log('The managed launcher is already in place. Run doctor to check the rest.')
    return
  }
  if(live.snapshot.type!=='missing' &&
     (!resource.displacedSymlink || stableJson(live.snapshot)!==stableJson(resource.displacedSymlink)))
    throw Error(`${destination} is not the managed launcher or the link it replaced. Remove it if you do not need it, then try again.`)
  assert.equal(await lifecycle.doctor(),1)
  if(errors.length!==1 || errors[0]!=='doctor: invalid, missing, or drifted managed resource: local_bin:codex')
    throw Error('Expected only launcher drift. Run doctor before recovery.')
  if(apply){
    await lifecycle.assertPreparedLeaf({destination,beforeSnapshot:live.snapshot,beforeIdentity:live.identity},'launcher')
    await lifecycle.writeFileOutcome(destination,{type:'file'},launcher.contents,launcher.mode)
    assert.equal(await lifecycle.doctor(),0)
  }
  console.log(apply?'Restored exact managed launcher. Doctor passed.':'Only the launcher drifted and it can be repaired. No changes made.')
}
try {
  await lifecycle.preflightRoots()
  if(apply) await lifecycle.withLifecycleLock(check)
  else await check()
} catch(e) {
  console.error('Launcher recovery stopped:',e.message)
  process.exitCode=1
}
