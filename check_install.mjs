// List what would stop an install or update, using the installer's own checks. Writes nothing.
import path from 'node:path'
import {fileURLToPath} from 'node:url'
import {Lifecycle} from './lib/lifecycle.mjs'

const [userHome,codexHome,dataHome,migrate]=process.argv.slice(2)
const lifecycle=new Lifecycle({repoRoot:path.dirname(fileURLToPath(import.meta.url)),userHome,codexHome,dataHome,
  dryRun:true,output:{error:()=>{},log:()=>{}}})
const key=r=>`${r.targetRoot}:${r.target}`
const attempt=async run=>{ try { await run() } catch(e) { return e.message } }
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
      problems.push({path:lifecycle.resourcePath(artifact),message,remaining,managed:Boolean(old),
        launcher:key(artifact)==='local_bin:codex' && Boolean(old?.displacedSymlink)})
    }
    for(const old of previous.values()){
      const message=await attempt(()=>lifecycle.prepareRelease({artifacts:[]},{resources:[old]}))
      if(message) problems.push({path:lifecycle.resourcePath(old),message,remaining:message,managed:true})
    }
  }
}
console.log(JSON.stringify(problems))
