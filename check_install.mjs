// List what would stop an install or update, using the installer's own checks. Writes nothing.
import fs from 'node:fs/promises'
import path from 'node:path'
import {fileURLToPath} from 'node:url'
import {isDeepStrictEqual} from 'node:util'
import {parseConfig} from './lib/config.mjs'
import {Lifecycle} from './lib/lifecycle.mjs'

const [userHome,codexHome,dataHome,migrate]=process.argv.slice(2)
const lifecycle=new Lifecycle({repoRoot:path.dirname(fileURLToPath(import.meta.url)),userHome,codexHome,dataHome,
  dryRun:true,output:{error:()=>{},log:()=>{}}})
const key=r=>`${r.targetRoot}:${r.target}`
const attempt=async run=>{
  try { await run() } catch(e) {
    // This Node cannot run the checks. That says nothing about the user's files.
    if(e instanceof ReferenceError || e instanceof TypeError) throw e
    return e.message
  }
}
// Name the managed settings that no longer have the installed value, such as a model picked later.
async function changedSettings(old,file){
  if(old?.kind!=='toml-merge') return []
  try {
    const live=parseConfig(old.kind,await fs.readFile(file,'utf8'),'config')
    return old.managedPaths.filter(e=>!isDeepStrictEqual(e.path.reduce((v,k)=>v?.[k],live),e.value))
      .map(e=>`${e.path.join('.')} = ${JSON.stringify(e.value)}`)
  } catch { return [] }
}
// Another Codex installer can replace the managed command with its own link.
async function launcherState(artifact,old){
  if(key(artifact)!=='local_bin:codex' || !old) return
  const {snapshot}=await lifecycle.inspectFileLeaf(lifecycle.resourcePath(old),'launcher')
  if(snapshot.type==='missing' || isDeepStrictEqual(snapshot,old.displacedSymlink)) return 'repairable'
  if(snapshot.type==='symlink') return 'linked'
}
const problems=[]
const rootProblem=await attempt(()=>lifecycle.preflightRoots())
if(rootProblem) problems.push({message:rootProblem})
else {
  let state,release
  const failed=await attempt(async()=>{ state=await lifecycle.state({optional:true}); release=await lifecycle.release() })
  if(failed) problems.push({message:failed})
  else {
    const previous=new Map((state?.resources ?? []).map(r=>[key(r),r]))
    for(const artifact of release.artifacts){
      const old=previous.get(key(artifact))
      previous.delete(key(artifact))
      const prepare=migrateManagedConfig=>attempt(()=>lifecycle.prepareResource(artifact,old,{migrateManagedConfig}))
      const message=await prepare(migrate==='true')
      if(!message) continue
      // An update cannot replace user settings, so only a first install offers that.
      const remaining=state ? message : await prepare(true)
      const file=lifecycle.resourcePath(artifact)
      problems.push({path:file,message,remaining,managed:Boolean(old),
        settings:await changedSettings(old,file),launcher:await launcherState(artifact,old)})
    }
    for(const old of previous.values()){
      const message=await attempt(()=>lifecycle.prepareRelease({artifacts:[]},{resources:[old]}))
      if(message) problems.push({path:lifecycle.resourcePath(old),message,remaining:message,managed:true})
    }
  }
}
console.log(JSON.stringify(problems))
