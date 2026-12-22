#!/usr/bin/env node
import {execFileSync,spawnSync} from 'node:child_process'
import {createHash} from 'node:crypto'
import {lstatSync, readFileSync, realpathSync, writeFileSync} from 'node:fs'
import {join} from 'node:path'
import {fileURLToPath} from 'node:url'
import {parseArgs} from 'node:util'

const home=fileURLToPath(new URL('.',import.meta.url))
const core=join(home,'core')
const scripts=join(core,'scripts')
const start=join(scripts,'start-audit.mjs')
const wrapper='scripts/start-repo-audit.sh'
const checker='scripts/check-audit-profiles.py'
const pins={[wrapper]:'4c6004fab25120d94cfccc31d64608f0dab3f77c',[checker]:'b888529c7235cd41770b7e58bb1dc4332985fed0'}
const hash=b=>createHash('sha256').update(b).digest('hex')
const guard=(ok,msg)=>{if(!ok) throw Error(msg)}
const present=p=>lstatSync(p,{throwIfNoEntry:false})!==undefined
function regular(p) {
  guard(realpathSync(p)===p && lstatSync(p).isFile(),'Expected regular non-symlink file: '+p)
  return readFileSync(p)
}

export function verifyCore(dir=core) {
  const raw=regular(join(home,'manifest.json'))
  const manifest=JSON.parse(raw)
  for(const [name,digest] of Object.entries(manifest.files)){
    guard(!name.split('/').includes('..') && hash(regular(join(dir,name)))===digest,'Audit package drift: '+name)
  }
  return {revision:manifest.revision,manifest:hash(raw),files:Object.keys(manifest.files).length}
}

const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>!k.startsWith('GIT_') && !['NODE_OPTIONS','BASH_ENV','ENV','PYTHONPATH','PYTHONHOME'].includes(k)))
env.GIT_OPTIONAL_LOCKS='0'
env.PYTHONDONTWRITEBYTECODE='1'
function call(cmd,args,cwd) {
  return execFileSync(cmd,args,{cwd,env,encoding:'utf8',stdio:['ignore','pipe','inherit'],maxBuffer:8*1024*1024}).trimEnd()
}
const git=(root,...args)=>call('git',args,root)

function tracked(root,name) {
  regular(join(root,name))
  const oid=git(root,'hash-object','--no-filters','--',name)
  guard(git(root,'ls-files','--stage','--',name).split('\t')[0].endsWith(' '+oid+' 0'),
        'Expected staged bytes for '+name)
  return oid
}

export function route(root,profile) {
  guard(['commit','pr','platform'].includes(profile),'Expected commit, pr or platform')
  const has=name=>present(join(root,name))
  guard(!has(profile),'Root path shadows the named profile')
  const wrapped=has(wrapper)||has(checker)||git(root,'ls-files','--',wrapper,checker)!==''
  const pi=has('.pi/audit')||git(root,'ls-files','--','.pi/audit')!==''
  const neutral=has('.audit/profiles')||git(root,'ls-files','--','.audit/profiles')!==''
  guard(!(pi && (wrapped||neutral)),'Ambiguous project audit layouts')
  for(const local of ['.pi','.claude','.audit']){
    guard(!has(local+'/local/audit.overrides.yaml'),'Local override requires explicit compatibility review: '+local)
  }
  if(wrapped){
    for(const [name,oid] of Object.entries(pins))
      guard(tracked(root,name)===oid,'Unrecognized repository audit wrapper or checker: '+name)
    guard(neutral,'Missing required neutral profiles')
  }
  guard(!has('.claude/audit') || neutral,'Legacy Claude profiles require explicit migration')
  const config=pi?'.pi/audit':'.audit'
  const artifacts=pi?'.pi/local/audits':'.audit/local/audits'
  const ignore=spawnSync('git',['check-ignore','-v','--',artifacts+'/workflow-readiness/audit.yml'],{cwd:root,env,encoding:'utf8'})
  guard(ignore.status===0 && !ignore.stdout.split('\t')[0].includes(':!'),'Audit artifacts must already be ignored')
  const ignoreSource=ignore.stdout.split(':')[0]
  const kind=wrapped?'repository-wrapper':pi?'pi':neutral?'neutral':'defaults'
  if(kind!=='defaults') tracked(root,config+'/profiles/'+profile+'.yaml')
  if(!wrapped) guard(profile!=='platform','Cross-repository platform audits require a dedicated validated adapter')
  if(pi){
    const {parseYamlSubset}=verifiedHelpers
    const policy=parseYamlSubset(regular(join(root,config,'profiles',profile+'.yaml')).toString())
    guard(policy.name===profile && Array.isArray(policy.fragments) && policy.fragments.length &&
          Object.keys(policy).every(k=>['name','description','type','fragments'].includes(k)) &&
          (!policy.type || policy.type===profile),'Unsupported Pi profile')
    for(const path of policy.fragments){
      guard(/^prompts\/[a-zA-Z0-9._-]+\.md$/.test(path),'Invalid Pi fragment')
      tracked(root,config+'/'+path)
    }
  }
  return {kind,config,artifacts,ignoreSource}
}

const engine={...verifyCore(),launcher:hash(regular(fileURLToPath(import.meta.url)))}
const verifiedHelpers=await import('./core/scripts/start-audit.mjs')
const binding='workflow-engine.json'
function bind(result,root,id,layout){
  guard(result.auditDir===join(root,layout.artifacts,id),'Unexpected audit location')
  const meta=verifiedHelpers.parseYamlSubset(regular(result.auditYmlPath).toString())
  const pin={engine,id,root,snapshot:meta.target.snapshot_sha256}
  writeFileSync(join(result.auditDir,binding),JSON.stringify(pin)+'\n',{flag:'wx',mode:0o600})
  return {...result,engine}
}
const flags={
  start:['target','base','head'],
  record:['stage','tool','model','session-id','dispatch-id','artifact','prompt','reviewer-key','scope'],
  finalize:['status'],
  doctor:[]
}

function main([action,id,...args]) {
  guard(Object.hasOwn(flags,action),'Usage: node audit/cli.mjs doctor [profile] | start ID --profile NAME | record ID [options] | finalize ID --status STATUS')
  if(action==='doctor' && id==='--engine') return engine
  const root=realpathSync(git(process.cwd(),'rev-parse','--show-toplevel'))
  if(action==='doctor'){
    guard(args.length===0,'Unexpected arguments')
    return {engine,root,...route(root,id||'commit')}
  }
  guard(/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,119}$/.test(id||''),'Invalid audit ID')
  const names=action==='start'?['profile',...flags.start]:flags[action]
  const {values}=parseArgs({args,options:Object.fromEntries(names.map(k=>[k,{type:'string'}]))})
  const opts=flags[action].flatMap(k=>values[k]===undefined?[]:['--'+k,values[k]])
  if(action==='record') guard(['primary','peer','critique','final-diff','verification'].includes(values.stage),'Select an explicit review stage')
  if(action==='finalize') guard(['passed','passed_with_deferred','blocked'].includes(values.status),'Select an explicit final status')
  if(action==='start'){
    const profile=values.profile
    const layout=route(root,profile)
    if(profile==='pr') guard(values.base && values.head,'PR requires explicit base and head')
    const common=['--audit-id',id,...opts]
    if(layout.kind==='repository-wrapper'){
      return bind(JSON.parse(call('bash',[join(root,wrapper),start,profile,...common],root)),root,id,layout)
    }
    const config=layout.kind==='pi'?['--audit-config-root',layout.config]:[]
    return bind(JSON.parse(call(process.execPath,[start,'--project-root',root,'--profile',profile,
      '--artifact-root',join(root,layout.artifacts),'--no-auto-exclude',...config,...common],root)),root,id,layout)
  }
  const candidates=['.audit/local/audits','.pi/local/audits'].map(a=>join(root,a,id)).filter(present)
  guard(candidates.length===1,'Expected one audit directory for this ID')
  const dir=candidates[0]
  const meta=verifiedHelpers.parseYamlSubset(regular(join(dir,'audit.yml')).toString())
  guard(regular(join(dir,binding)).toString().trim()===JSON.stringify({engine,id,root,snapshot:meta.target.snapshot_sha256}),
        'Engine or target changed. Keep this audit on its original version.')
  guard(meta.id===id && meta.target?.cwd===root && dir===join(root,route(root,meta.profile.name).artifacts,id),
        'Audit does not belong to the selected worktree and profile')
  const helper=action==='record'?'record-stage.mjs':'finalize-audit.mjs'
  return JSON.parse(call(process.execPath,[join(scripts,helper),'--audit-dir',dir,...opts],root))
}

if(process.argv[1]===fileURLToPath(import.meta.url)){
  try{console.log(JSON.stringify(main(process.argv.slice(2)),null,2))}
  catch(error){console.error(error.status?'Audit helper rejected the operation':error.message);process.exitCode=1}
}
