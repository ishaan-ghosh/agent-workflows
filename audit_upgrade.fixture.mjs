// Local synthetic metadata only. No live reviewers or user worktrees.
import {execFileSync} from 'node:child_process';
import {readFile,writeFile,mkdir} from 'node:fs/promises';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
import assert from 'node:assert/strict';

const [phase,base]=process.argv.slice(2);
const projectRoot=join(process.cwd(),'fixture-project');
const state=join(process.cwd(),'fixture-audit.json');
const helper=name=>import(pathToFileURL(join(base,'scripts',name+'.mjs')));
const {recordAuditStage}=await helper('record-stage');
const stage=phase==='before'?'primary':'peer';
const record=auditYmlPath=>recordAuditStage({auditYmlPath,stage,tool:'synthetic-test',
    model:'fixture',sessionId:'inert-'+stage});
if(phase==='before'){
    await mkdir(projectRoot);
    const git=(...args)=>execFileSync('git',args,{cwd:projectRoot});
    git('init','-q');
    await writeFile(join(projectRoot,'.gitignore'),'.audit/local/\n.claude/local/\n');
    await writeFile(join(projectRoot,'module.txt'),'base\n');
    git('add','.');
    git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','base');
    await writeFile(join(projectRoot,'module.txt'),'candidate\n');
    const {startAudit}=await helper('start-audit');
    const result=await startAudit({projectRoot,profile:'commit',auditId:'migration-fixture',env:{}});
    await writeFile(result.primaryInitialPath,'Synthetic primary report for migration testing only.\n');
    await record(result.auditYmlPath);
    await writeFile(state,JSON.stringify(result));
}else{
    assert.equal(phase,'after');
    const {auditYmlPath,peerReviewPath,primaryInitialPath}=JSON.parse(await readFile(state,'utf8'));
    const {parseYamlSubset}=await helper('start-audit');
    const read=async()=>parseYamlSubset(await readFile(auditYmlPath,'utf8'));
    const before=await read();
    const original=await readFile(primaryInitialPath);
    await writeFile(peerReviewPath,'Synthetic peer report for migration testing only.\n');
    await record(auditYmlPath);
    const after=await read();
    assert.deepEqual(after.reviewers.primary,before.reviewers.primary);
    assert.ok(after.reviewers.peer.completed_at);
    assert.deepEqual(after.artifacts.root,before.artifacts.root);
    assert.deepEqual(await readFile(primaryInitialPath),original);
    assert.equal(after.status,'in_progress');
    console.log('Legacy primary preserved. Peer recorded on same synthetic audit.');
}
