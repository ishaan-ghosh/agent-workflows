import test from 'node:test'
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {readFileSync,writeFileSync,mkdirSync,mkdtempSync,rmSync,cpSync,existsSync,realpathSync,symlinkSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {dirname,join} from 'node:path'
import {fileURLToPath} from 'node:url'
import {verifyCore} from './cli.mjs'

const engine=fileURLToPath(new URL('cli.mjs',import.meta.url))
const config=join(dirname(engine),'..','.local','audit-projects.json')
const pins=process.env.CHECK_LOCAL_PINS && existsSync(config) ? JSON.parse(readFileSync(config,'utf8')) : {}
const git=(cwd,...args)=>execFileSync('git',args,{cwd,encoding:'utf8'})
function invoke(root,...args){
  return JSON.parse(execFileSync(process.execPath,[engine,...args],{cwd:root,encoding:'utf8',stdio:'pipe'}))
}
function write(root,path,text){
  mkdirSync(dirname(join(root,path)),{recursive:true})
  writeFileSync(join(root,path),text)
}
function fixture(t,project){
  const root=mkdtempSync(join(realpathSync(tmpdir()),'shared audit-'))
  t.after(()=>rmSync(root,{recursive:true,force:true}))
  git(root,'init','-q')
  if(project){
    const repo=join(dirname(engine),'..','..',project)
    const pin=pins[project].revision
    const paths=pins[project].wrapped?['.audit','scripts/start-repo-audit.sh','scripts/check-audit-profiles.py']:['.pi/audit','.gitignore']
    for(const path of git(repo,'ls-tree','-r','--name-only','-z',pin,'--',...paths).split('\0').filter(Boolean)){
      write(root,path,git(repo,'show',pin+':'+path))
    }
  }else write(root,'.gitignore','.audit/local/\n')
  for(const name of ['AGENTS.md','CONTEXT.md','backend/test.txt']) write(root,name,'fixture\n')
  for(const msg of ['base','change']){
    write(root,'seed',msg+'\n')
    git(root,'add','.')
    git(root,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false','commit','-qm',msg)
  }
  return root
}

function cycle(root,kind){
  const cwd=join(root,'backend')
  const doctor=invoke(cwd,'doctor')
  assert.equal(doctor.kind,kind)
  const r=invoke(cwd,'start','fixture','--profile','commit')
  assert.equal(r.auditDir,join(root,doctor.artifacts,'fixture'))
  const read=()=>readFileSync(r.auditYmlPath,'utf8')
  assert.match(read(),/git-worktree-v2/)
  assert.throws(()=>invoke(root,'finalize','fixture','--status','passed'))
  for(const [stage,path,tool] of [
    ['primary',r.primaryInitialPath,'claude-fixture'],['peer',r.peerReviewPath,'codex-fixture'],
    ['critique',r.critiqueReviewPath,'codex-fixture'],['final-diff',r.finalDiffReviewPath,'claude-fixture']
  ]){
    if(stage==='critique'){
      assert.match(readFileSync(r.critiquePromptPath,'utf8'),/critique of the initial review/)
      assert.throws(()=>invoke(cwd,'record','fixture','--stage','final-diff'),/critique/)
      writeFileSync(path,'primary-initial.md | supported | Synthetic control passed.\npeer-review.md | mixed | Synthetic gap.\n')
    }else writeFileSync(path,'Synthetic '+stage+' report\n')
    invoke(cwd,'record','fixture','--stage',stage,'--tool',tool,'--model','fixture-only','--session-id',stage+'-fixture')
  }
  writeFileSync(r.findingsPath,'[]\n')
  writeFileSync(r.receiptPath,'Synthetic test only. No findings.\n')
  write(root,'seed','drift\n')
  assert.throws(()=>invoke(cwd,'finalize','fixture','--status','passed'),/snapshot changed/i)
  write(root,'seed','change\n')
  invoke(cwd,'finalize','fixture','--status','passed')
  assert.match(read(),/status: "?passed/)
  assert.match(read(),/receipt_sha256/)
  assert.throws(()=>invoke(cwd,'finalize','fixture','--status','passed'))
  assert.throws(()=>invoke(cwd,'start','bad','--profile','pr'))
  const pr=invoke(cwd,'start','pull','--profile','pr','--base','HEAD~1','--head','HEAD')
  assert.match(readFileSync(pr.critiquePromptPath,'utf8'),/critique of the initial review/)
  assert.equal(git(root,'status','--porcelain'),'')
}

test('defaults support a complete synthetic lifecycle',t=>cycle(fixture(t),'defaults'))
test('both client skill paths in a temporary home resolve one shared engine',t=>{
  const root=fixture(t)
  const home=mkdtempSync(join(realpathSync(tmpdir()),'shared clients-'))
  t.after(()=>rmSync(home,{recursive:true,force:true}))
  const launchers=['.agents','.claude'].map(client=>{
    const slot=join(home,client,'skills','shared-audit')
    mkdirSync(dirname(slot),{recursive:true})
    symlinkSync(join(dirname(engine),'..',client,'skills','shared-audit'),slot,'dir')
    const actual=realpathSync(slot)
    assert.ok(existsSync(join(actual,'SKILL.md')))
    return join(actual,'..','..','audit','cli.mjs')
  })
  assert.deepEqual(launchers,[engine,engine])
  const from=(n,...args)=>execFileSync(process.execPath,[launchers[n],...args],{cwd:root,
    env:{...process.env,HOME:home},stdio:'pipe',encoding:'utf8'})
  const r=JSON.parse(from(0,'start','switch','--profile','commit'))
  writeFileSync(r.primaryInitialPath,'Fixture only\n')
  from(1,'record','switch','--stage','primary','--tool','fixture','--model','fixture','--session-id','synthetic')
  writeFileSync(join(r.auditDir,'workflow-engine.json'),'{}')
  assert.throws(()=>from(0,'finalize','switch','--status','passed'),/Engine or target changed/)
})
test('package manifest rejects changed bytes',t=>{
  const copy=join(fixture(t),'copy')
  cpSync(join(dirname(engine),'core'),copy,{recursive:true})
  verifyCore(copy)
  write(copy,'scripts/snapshot.mjs','changed')
  assert.throws(()=>verifyCore(copy),/drift/)
})
test('missing ignore rule blocks before any Git mutation',t=>{
  const root=fixture(t)
  write(root,'.gitignore','')
  const exclude=join(root,'.git/info/exclude')
  const before=readFileSync(exclude)
  assert.throws(()=>invoke(root,'start','fixture','--profile','commit'),/already be ignored/)
  assert.deepEqual(readFileSync(exclude),before)
  assert.equal(existsSync(join(root,'.audit')),false)
})

for(const project of Object.keys(pins)){
  test('pinned local workflow '+project,{skip:!process.env.CHECK_LOCAL_PINS},t=>{
    const root=fixture(t,project)
    const wrapped=pins[project].wrapped
    cycle(root,wrapped?'repository-wrapper':'pi')
    if(wrapped){
      invoke(root,'start','platform-test','--profile','platform')
      write(root,'scripts/start-repo-audit.sh','exit 0\n')
      assert.throws(()=>invoke(root,'doctor'),/staged bytes/)
    }else{
      assert.throws(()=>invoke(root,'start','platform-test','--profile','platform'),/platform audits/)
      write(root,'.pi/local/audit.overrides.yaml','{}\n')
      assert.throws(()=>invoke(root,'doctor'),/override/)
    }
  })
}
