"""Check the native CLI's outgoing message in a network-isolated fixture."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import uuid

def check_prompt():
    seen=[]
    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            raw=self.rfile.read(int(self.headers['Content-Length']))
            if self.path.split('?')[0]=='/v1/messages':
                messages=json.dumps(json.loads(raw)['messages'])
                if 'offline-checkpoint-probe' in messages:
                    seen.append(messages)
            # End the request at the inference boundary.
            self.send_response(400)
            self.send_header('Content-Type','application/json')
            self.end_headers()
            self.wfile.write(b'{"type":"error","error":{"type":"invalid_request_error","message":"fixture stop"}}')
    with ThreadingHTTPServer(('127.0.0.1',0),Endpoint) as server:
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        env=dict(os.environ,ANTHROPIC_API_KEY='offline-fixture',
                 ANTHROPIC_BASE_URL='http://127.0.0.1:'+str(server.server_port))
        env.pop('CLAUDE_PLUGIN_ROOT',None)
        sid=str(uuid.uuid4())
        try:
            for used in (29,30,31):
                seen.clear()
                invoke(config['statusLine']['command'],dict(session_id=sid,context_window=dict(used_percentage=used)))
                result=subprocess.run(['claude','-p','offline-checkpoint-probe','--session-id',sid,
                    '--strict-mcp-config','--setting-sources','user','--no-session-persistence'],
                    env=env,timeout=12,capture_output=True,text=True)
                assert seen,(used,result.stderr[-200:],result.stdout[-200:])
                for message in seen:
                    assert message.count('Claude context reached ')==int(used==30),used
                    if used==30:
                        assert '30% used' in message and '--claude-transition' in message
        finally:
            server.shutdown()
            thread.join()
check_prompt()
