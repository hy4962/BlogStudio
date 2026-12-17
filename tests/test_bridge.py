import importlib.util, json, os, pathlib, subprocess, tempfile, threading, unittest, urllib.request, urllib.error
from http.server import ThreadingHTTPServer

class TestBridge(unittest.TestCase):
    def test_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp); repo=root/'repo'; repo.mkdir()
            def git(*args):
                return subprocess.check_output(['git','-C',str(repo),*args],stderr=subprocess.STDOUT).decode().strip()
            git('init','-b','main'); git('config','user.name','Test');git('config','user.email','test@example.invalid')
            path=repo/'posts'/'custom'/'example.md';path.parent.mkdir(parents=True)
            path.write_text('---\ntitle: Example\nimage: ""\n---\n\nHello\n')
            git('add','.');git('commit','-m','fixture')
            pw=root/'password.txt';pw.write_text('sample123456\n')
            env=dict(BLOG_REPO=str(repo),BLOG_CONTENT_ROOT='posts',BLOG_SITE_ORIGIN='https://admin.example.com',BLOG_ADMIN_PASSWORD_FILE=str(pw),BLOG_WEB_ROOT=str(pathlib.Path(__file__).resolve().parents[1]/'app/web'),BLOG_BRIDGE_TEMP=str(root/'temp'))
            from unittest.mock import patch
            with patch.dict(os.environ,env):
                spec=importlib.util.spec_from_file_location('bridge',pathlib.Path(__file__).resolve().parents[1]/'app/bridge.py')
                b=importlib.util.module_from_spec(spec);spec.loader.exec_module(b)
                self.assertTrue(pw.read_text().startswith(b.PASSWORD_TAG))
                self.assertEqual(b.create_categories(),[{'directory':'custom','label':'custom'}])
                server=ThreadingHTTPServer(('127.0.0.1',0),b.Handler)
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                base='http://127.0.0.1:'+str(server.server_port)
                class NoRedirect(urllib.request.HTTPRedirectHandler):
                    def redirect_request(self,*args,**kwargs):return None
                opener=urllib.request.build_opener(NoRedirect)
                cookie=''
                def request(url,data=None,origin='https://admin.example.com',form=False):
                    headers={'Origin':origin,'Cookie':cookie}
                    if data is not None:
                        headers['Content-Type']='application/x-www-form-urlencoded' if form else 'application/json'
                        data=data.encode() if form else json.dumps(data).encode()
                    try:r=opener.open(urllib.request.Request(base+url,data=data,headers=headers),timeout=5)
                    except urllib.error.HTTPError as e:r=e
                    with r:
                        body=r.read()
                        return r.code,r.headers,json.loads(body) if r.headers.get_content_type()=='application/json' else body
                try:
                    self.assertEqual(request('/api/status')[0],401)
                    self.assertEqual(request('/login','password=sample123456',origin='https://wrong.example.com',form=True)[0],403)
                    code,headers,_=request('/login','password=sample123456',form=True);self.assertEqual(code,303)
                    cookie=headers['Set-Cookie'].split(';')[0]
                    self.assertEqual(request('/api/status')[0],200)
                    payload={'category':'custom','slug':'new-article','title':'New article','published':'2026-01-01','description':'Example','tags':['Git'],'draft':False,'body':'Test body','cover':None}
                    action={'action':'create','payload':payload}
                    self.assertEqual(request('/api/execute',dict(action,ticket='bad'))[0],400)
                    code,_,data=request('/api/prepare',action);self.assertEqual(code,200,data)
                    new=repo/'posts/custom/new-article/index.md'
                    self.assertFalse(new.exists())
                    code,_,data=request('/api/execute',dict(action,ticket=data['ticket']));self.assertEqual(code,200,data)
                    self.assertTrue(new.exists()); self.assertIn('??',git('status','--porcelain'))
                    self.assertEqual(request('/api/prepare',action)[0],400)
                    self.assertIn('跳过',b.pull_latest('scheduled'))
                    commit={'action':'commit','payload':{'paths':['posts/custom/new-article/index.md'],'message':'Create test article'}}
                    code,_,data=request('/api/prepare',commit);self.assertEqual(code,200,data)
                    code,_,data=request('/api/execute',dict(commit,ticket=data['ticket']));self.assertEqual(code,200,data)
                    self.assertEqual(git('status','--porcelain'),'')
                    self.assertEqual(request('/api/password/change',{'current':'sample123456','new':'newpass123','confirm':'newpass123','confirmed':True})[0],200)
                    self.assertEqual(request('/api/status')[0],401)
                    code,_,_=request('/login','password=newpass123',form=True);self.assertEqual(code,303)
                finally:
                    server.shutdown();server.server_close();thread.join()
