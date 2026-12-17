"""CI-only end-to-end PDF test. No API secrets: the provider is loopback-only."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

from check_windows import ROOT, wait_for, registered


class Fixture(BaseHTTPRequestHandler):
    calls = 0

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        content = request['messages'][-1]['content']
        markers = re.findall(r'\{M[0-9]+\}', content.split('\n\n')[-1])
        data = json.dumps(dict(id='response', object='chat.completion', created=int(time.time()),
            model='fixture', choices=[dict(index=0, finish_reason='stop', message=dict(role='assistant',
            content='模拟译文'+''.join(markers)))], usage=dict(prompt_tokens=80,completion_tokens=8,total_tokens=88))).encode()
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        Fixture.calls += 1


def run():
    assert os.environ.get('GITHUB_ACTIONS')=='true' and not registered()
    folder=Path(tempfile.mkdtemp(prefix='PDF check ')).resolve()
    with zipfile.ZipFile(ROOT/'dist/Paper-Translate-Windows-x64.zip') as z:
        z.extractall(folder)
    app=folder/'Paper Translate'
    home=Path(os.environ['LOCALAPPDATA'])/'Paper Translate'
    home.mkdir()
    os.environ['PAPER_TRANSLATE_HOME']=str(home)
    py=app/'python/python.exe'
    # The shipped runtime creates both environments at their final paths.
    subprocess.run([str(py),'-B','-c',
        'import runtime; runtime.prepare(False); runtime.prepare(True)'],cwd=app,check=True)
    engine=home/'.venv/Scripts/python.exe'
    pdf=folder/'双栏 & 公式 (3-4).pdf'
    subprocess.run([str(engine),'-c',"""
import hashlib,sys,pymupdf as p,urllib.request
data=urllib.request.urlopen('https://arxiv.org/pdf/1706.04040',timeout=60).read()
assert hashlib.sha256(data).hexdigest()=='3988342d215a3cd097bb7ce7fca5b5bb15b937bcfcdd782cf2a44c16f66ac7a4'
with p.open(stream=data,filetype='pdf')as src,p.open()as out:
 out.insert_pdf(src,from_page=2,to_page=3)
 out.save(sys.argv[1])
""",str(pdf)],check=True)
    server=ThreadingHTTPServer(('127.0.0.1',0),Fixture)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    config=dict(api_key='fixture',base_url=f'http://127.0.0.1:{server.server_port}/v1',
                model='fixture',settingsVersion=2,outputFormat='both',objectLayout=True,recognition=False)
    (home/'config.json').write_text(json.dumps(config))
    exe=app/'Paper Translate.exe'
    subprocess.Popen([str(exe)])
    wait_for(registered)
    print('Invoking registered PDF command', flush=True)
    execute=ctypes.windll.shell32.ShellExecuteW
    execute.restype=ctypes.c_void_p
    assert execute(None,'PaperTranslate',str(pdf),None,None,1)>32
    outputs=[pdf.with_name(pdf.stem+'-'+label+'.pdf') for label in ('译文','双语')]
    try:
        wait_for(lambda:all(p.is_file() for p in outputs),360)
        time.sleep(2)
        assert Fixture.calls>0
        subprocess.run([str(engine),'-c',"""
import pymupdf as p,sys
with p.open(sys.argv[1])as source,p.open(sys.argv[2])as mono,p.open(sys.argv[3])as dual:
 assert len(mono)==len(dual)==len(source)==2
 for j in range(2):
  assert source[j].rect==mono[j].rect and dual[j].rect.width>=2*source[j].rect.width
  assert '模拟译文' in mono[j].get_text() and '模拟译文' in dual[j].get_text()
  assert mono[j].get_pixmap().samples!=source[j].get_pixmap().samples
""",str(pdf),*map(str,outputs)],check=True)
        assert set(folder.iterdir())=={app,pdf,*outputs}
        print("Windows PDF end-to-end passed. Both outputs verified. Local provider calls:",Fixture.calls)
    finally:
        server.shutdown()
        print("Provider requests",Fixture.calls)
        subprocess.run(["taskkill","/IM","PaperTranslate.exe","/T","/F"],capture_output=True)


if __name__=='__main__':
    run()
