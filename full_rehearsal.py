"""Test standalone-to-managed CLI migration with synthetic history and a loopback provider."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import tomllib
import uuid

from bundle import require
from full_setup import assemble, materialize, prepare_shared


class Responses(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        if self.path!='/v1/responses':
            self.send_error(404)
            return
        request=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.inputs.append(json.dumps(request['input']))
        key=uuid.uuid4().hex
        message=dict(id='msg_'+key,type='message',role='assistant',status='completed',
                     content=[dict(type='output_text',text='fixture-'+key,annotations=[])])
        response=dict(id='resp_'+key,object='response',model=request['model'],output=[])
        events=[dict(type='response.created',response={**response,'status':'in_progress'}),
                dict(type='response.output_item.added',output_index=0,item={**message,'content':[]}),
                dict(type='response.output_item.done',output_index=0,item=message),
                dict(type='response.completed',response={**response,'status':'completed','output':[message]})]
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.end_headers()
        for event in events:
            self.wfile.write(('data: '+json.dumps(event)+'\n\n').encode())


def run(root,server,toolchain=None):
    home=root/'home'
    codex=root/'separate-codex'
    project=root/'work'
    for p in (home,codex,project):
        p.mkdir()
    (home/'.codex').symlink_to(codex)
    launcher=home/'.local/bin/codex'
    launcher.parent.mkdir(parents=True)
    from isolated import native_binary
    previous=native_binary('codex')
    launcher.symlink_to(previous.resolve(strict=True))
    staging=root/'staging'
    staging.mkdir()
    files,release=assemble(staging)
    repo=root/'installer'
    materialize(files,repo)
    preview=prepare_shared(home,'balanced')
    require(not preview.exists(),'Dry-run created shared files')
    shared=prepare_shared(home,'balanced',apply=True)
    require(shared==preview and shared.name==release.name,'Unexpected shared release')
    env=dict(HOME=str(home),CODEX_HOME=str(codex),PATH=f'{launcher.parent}:/usr/bin:/bin',
             GIT_CONFIG_NOSYSTEM='1',RUST_LOG='error',NO_PROXY='127.0.0.1,localhost')
    if toolchain:
        env['CODEX_SETUP_DATA_HOME']=str(toolchain)
    else:
        subprocess.run([repo/'bin/bootstrap'],env=env,cwd=project,check=True,timeout=600)
    node=(toolchain or home/'.local/share/codex-setup')/'toolchains/current/node/bin/node'
    settings=codex/'config.toml'
    settings.write_text('model = "gpt-6.2-sol"\nmodel_reasoning_effort = "medium"\n'
                        'model_provider = "fixture"\n[model_providers.fixture]\nname = "fixture"\n'
                        f'base_url = "http://127.0.0.1:{server.server_port}/v1"\nwire_api = "responses"\n'
                        'request_max_retries = 0\nstream_max_retries = 0\n')
    dev=codex/'dev-net.config.toml'
    dev.write_text('model_reasoning_effort = "medium"\n')
    saved=[tomllib.loads(p.read_text()) for p in (settings,dev)]
    def invoke(*args,fail=False):
        result=subprocess.run(args,cwd=project,env=env,capture_output=True,text=True,
                              stdin=subprocess.DEVNULL,timeout=100)
        if bool(result.returncode)!=fail:
            raise RuntimeError(f'{Path(args[0]).name} failed: {result.stderr[-850:]} {result.stdout[-400:]}')
        return result.stdout
    def setup(*args,**kwargs):
        print('Rehearsing',*args,flush=True)
        return invoke(repo/'bin/codex-setup',*args,**kwargs)
    def chat(prompt,key=None):
        resume=['resume'] if key else []
        start=len(server.inputs)
        output=invoke(launcher,'exec',*resume,'--skip-git-repo-check','--json','--strict-config',
                      *([key] if key else []),prompt)
        events=[json.loads(line) for line in output.splitlines()]
        require(any(e['type']=='turn.completed' for e in events),'No completed local turn')
        actual=next(e['thread_id'] for e in events if e['type']=='thread.started')
        turns=server.inputs[start:]
        print('Local requests',[(prompt in t,marker in t) for t in turns],
              'matching thread',key is None or actual==key,flush=True)
        require(key is None or actual==key,'Codex opened a different thread')
        require(any(prompt in t and marker in t for t in turns),'No local request with both prompts')
        return actual
    marker='migration-'+uuid.uuid4().hex
    version=invoke(launcher,'--version')
    thread=chat(marker)
    print('Synthetic standalone session created',flush=True)
    flags=['--migrate-codex-launcher','--migrate-managed-config']
    setup('install','--dry-run',fail=True)
    setup('install','--dry-run',*flags)
    require(launcher.is_symlink() and not (codex/'.codex-setup/state.json').exists(),'Dry-run mutated installation')
    print(setup('install',*flags).strip())
    print(setup('doctor').strip())
    require(not launcher.is_symlink() and invoke(launcher,'--version')==version,'CLI version changed')
    require((shared/'handoff.py').is_file(),'Missing shared helper')
    chat('resume fixture',thread)
    print('Managed CLI resumed original session with prior input',flush=True)
    print(invoke(node,repo/'scripts/browser-smoke.mjs').strip())
    print(setup('rollback').strip())
    require(prepare_shared(home,'balanced',apply=True)==shared,'Shared runtime changed on rollback')
    require(launcher.is_symlink() and launcher.resolve()==previous.resolve(),'Launcher rollback failed')
    require([tomllib.loads(p.read_text()) for p in (settings,dev)]==saved,'Configuration rollback failed')
    chat('resume after rollback',thread)
    print('Standalone CLI resumed same session after rollback')


def rehearse(toolchain=None):
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(('127.0.0.1',0),Responses) as server:
        server.inputs=[]
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            run(Path(tmp).resolve(),server,toolchain)
        finally:
            server.shutdown()


if __name__=='__main__':
    rehearse()
