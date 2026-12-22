"""Run a native subscription CLI with no project mounts and provider-only HTTPS."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

IMAGE='sha256:e697c81897302a4c4333bade000d98038fbb21eb064f8ee1fd42d02ebcd9d337'
HOSTS={'claude':{'api.anthropic.com'},'codex':{'chatgpt.com'}}
BASE=['docker','run','--rm','-i','--pull=never','--network=none','--read-only',
      '--cap-drop=ALL','--security-opt=no-new-privileges','--pids-limit=96','--cpus=1',
      '--memory=1200m','--tmpfs','/tmp:rw,nosuid,nodev,size=128m']

async def forward(reader, writer):
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()

async def bridge(a,b,c,d):
    try:
        await asyncio.gather(forward(a,d),forward(c,b))
    finally:
        b.close()
        d.close()

async def relay(reader,writer,provider):
    try:
        head=await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'),8)
        method,target,version=head.split(b'\r\n')[0].decode('ascii').split()
        permitted={h+':443' for h in HOSTS[provider]}
        if method!='CONNECT' or target not in permitted:
            writer.write(b'HTTP/1.1 403 Forbidden\r\n\r\n')
            await writer.drain()
            return
        remote,stream=await asyncio.wait_for(asyncio.open_connection(target[:-4],443),10)
        writer.write(b'HTTP/1.1 200 Connection established\r\n\r\n')
        await writer.drain()
        await bridge(reader,writer,remote,stream)
    except (OSError,ValueError,asyncio.IncompleteReadError,asyncio.LimitOverrunError):
        pass
    finally:
        writer.close()

# The container has only loopback. Its local HTTPS proxy connects through a
# private Unix socket. No Docker socket, repository or evaluator is mounted.
BOOT=r"""
import os,sys,asyncio,socket,subprocess
os.chdir('/tmp')
if os.path.exists('/relay/AGENTS.md'):
    import shutil
    os.mkdir('/tmp/project')
    os.chdir('/tmp/project')
    for name in ('AGENTS.md','CLAUDE.md'):
        shutil.copyfile('/relay/'+name,name)
async def run():
    async def accept(a,b):
        c,d=await asyncio.open_unix_connection('/relay/connect')
        await bridge(a,b,c,d)
    assert [i[1] for i in socket.if_nameindex()]==['lo']
    assert not any(os.path.exists(x) for x in ['/var/run/docker.sock','/sdb-disk','/workspace','/root/.codex/auth.json'])
    server=await asyncio.start_server(accept,'127.0.0.1',8080)
    async with server:
        p=await asyncio.create_subprocess_exec(*sys.argv[1:])
        sys.exit(await p.wait())
asyncio.run(run())
"""

def native_binary(provider):
    """Mount just the executable, even after migrating to the managed launcher."""
    path=(Path.home()/'.local/bin'/provider).resolve(strict=True)
    if provider!='codex':
        return path
    with path.open('rb') as stream:
        head=stream.read(4096)
    if head.startswith(b'\x7fELF'):
        return path
    if b'toolchain=$data_root/toolchains/current' not in head:
        raise ValueError('Unsupported Codex launcher')
    data=Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')
    root=Path(os.environ.get('CODEX_SETUP_DATA_HOME') or data/'codex-setup')
    if not root.is_absolute():
        raise ValueError('Managed data root must be absolute')
    modules=root/'toolchains/current/app/node_modules/@openai'
    targets=list(modules.glob('codex-linux-*/vendor/*-linux-*/bin/codex'))
    if len(targets)!=1 or not os.access(targets[0],os.X_OK):
        raise ValueError('Expected one managed Linux Codex executable')
    binary=targets[0].resolve(strict=True)
    if not binary.is_relative_to(modules.resolve()) or not binary.is_file():
        raise ValueError('Unexpected managed binary path')
    with binary.open('rb') as stream:
        if stream.read(4)!=b'\x7fELF':
            raise ValueError('Expected a native Codex executable')
    return binary


def invocation(provider,relay_dir,args):
    import inspect
    credential={'claude':'.claude/.credentials.json','codex':'.codex/auth.json'}[provider]
    tool=native_binary(provider)
    auth=(Path.home()/credential).resolve(strict=True)
    uid,gid=os.getuid(),os.getgid()
    mount=lambda path,target: ['--mount',f'type=bind,src={path},dst={target},readonly']
    cmd=BASE+['--user',f'{uid}:{gid}','--env','HOME=/worker',
        '--tmpfs',f'/worker:rw,uid={uid},gid={gid},mode=700,size=64m',
        '--tmpfs',f'/worker/.{provider}:rw,uid={uid},gid={gid},mode=700,size=64m',
        '-e','HTTPS_PROXY=http://127.0.0.1:8080','-e','HTTP_PROXY=http://127.0.0.1:8080',
        '-e','CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1','-e','DISABLE_AUTOUPDATER=1',
        '-e','CLAUDE_CODE_DISABLE_AUTO_MEMORY=1','-e','CODEX_HOME=/worker/.codex']
    if provider=='codex' and (Path(relay_dir)/'tools').exists():
        host=tool.with_name('codex-code-mode-host').resolve(strict=True)
        cmd+=mount(host,'/usr/local/bin/codex-code-mode-host')
    return (cmd+mount(tool,'/usr/local/bin/'+provider)+mount(auth,'/worker/'+credential)
            +mount(relay_dir,'/relay')+[IMAGE,'python','-I','-c',
            inspect.getsource(forward)+inspect.getsource(bridge)+BOOT,provider,*args])

async def invoke(provider,args,prompt='',timeout=180,workspace=None):
    from contextlib import AsyncExitStack
    with tempfile.TemporaryDirectory(dir='/tmp') as temp:
        server=await asyncio.start_unix_server(lambda r,w:relay(r,w,provider),path=temp+'/connect')
        async with server, AsyncExitStack() as stack:
            if workspace is not None:
                await stack.enter_async_context(await workspace.listen(Path(temp)))
            cmd=invocation(provider,temp,args)
            name='agent-cal-'+uuid.uuid4().hex
            cmd[2:2]=['--name',name]
            p=await asyncio.create_subprocess_exec(*cmd,stdin=-1,stdout=-1,stderr=-1)
            try:
                out,err=await asyncio.wait_for(p.communicate(prompt.encode()),timeout)
            finally:
                if p.returncode is None:
                    subprocess.run(['docker','kill',name],stdout=-3,stderr=-3,timeout=10)
                    await p.wait()
            if p.returncode:
                # Omit credentials and account details from diagnostics.
                msg=(err+out).lower()
                hints=[s for s in ['permission denied','read-only','unauthorized','login','rate limit',
                    'invalid','unknown','not found','error','proxy','failed','expired','model','permissionerror',
                    'auth','timeout','api key','connection','limit reached','certificate'] if s.encode() in msg]
                raise RuntimeError((provider,p.returncode,hints))
            return (out+err if args==['login','status'] else out).decode()

async def check(provider):
    if provider=='claude':
        info=json.loads(await invoke(provider,['auth','status','--json'],timeout=25))
        if not (info.get('loggedIn') and info.get('authMethod')=='claude.ai' and
                info.get('apiProvider')=='firstParty' and info.get('subscriptionType')=='max'):
            raise RuntimeError('Claude subscription required')
    else:
        # Codex login status writes to stderr. Validate it without logging identifiers.
        if 'Logged in using ChatGPT' not in await invoke(provider,['login','status'],timeout=25):
            raise RuntimeError('ChatGPT login required')

if __name__=='__main__':
    for provider in HOSTS:
        asyncio.run(check(provider))
        print(provider,'subscription verified')
