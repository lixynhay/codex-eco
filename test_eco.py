import os
import json, tempfile, subprocess, sys, unittest, shutil
from pathlib import Path
from unittest.mock import patch
import server

class Eco(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        for f in ['winavd/scripts/start-avd.ps1','winavd/stop-avd.bat','winavd/README.md',
                  'emulator/source.properties','.android/avd/WinAVD.avd/config.ini',
                  '.android/private.ps1','system-images/data.md','winavd/secret.ps1','disk.img']:
            p=self.root/f
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_text('WinAVD запуск adb ramdisk',encoding='utf-8')
    def test_stdio(self):
        msg={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'eco_context','arguments':dict(root=str(self.root),query='WinAVD adb ramdisk')}}
        reply=subprocess.check_output([sys.executable,server.__file__],env=dict(os.environ,ECO_TELEMETRY="0"),input=(json.dumps(msg)+'\n').encode())
        text=json.loads(reply)['result']['content'][0]['text']
        print(text)
        for term in ('mode=folder','start-avd.ps1','stop-avd.bat','README.md','config.ini','source.properties','запуск'):
            self.assertIn(term,text)
        for term in ('private.ps1','data.md','secret.ps1','disk.img'):
            self.assertNotIn(term,text)
    @unittest.skipUnless(shutil.which('git'),'Git unavailable')
    def test_tracked(self):
        subprocess.check_call(['git','init','-q',str(self.root)])
        subprocess.check_call(['git','-C',str(self.root),'add','winavd/README.md'])
        text=server.context(self.root,'adb')
        self.assertIn('mode=git',text)
        self.assertIn('README.md',text)
        self.assertNotIn('stop-avd.bat',text)
        with patch('server.shutil.which',return_value=None):
            with self.assertRaises(ValueError):
                server.context(self.root,'adb')
    def test_limits(self):
        (self.root/'run.cmd').write_text('adb '+'a'*190+'\n'+('adb\n'*500),encoding='utf-16')
        with patch('server.shutil.which',return_value=None):
            text=server.context(self.root,'adb',1000)
        self.assertIn('run.cmd',text)
        self.assertLessEqual(len(text),1000)
        self.assertIn(f'chars={len(text):05}',text)
    def test_links(self):
        p=self.root/'link.ps1'
        try:
            p.symlink_to(self.root/'winavd/secret.ps1')
        except OSError:
            self.skipTest('No symlink privileges')
        self.assertNotIn('link.ps1',server.context(self.root,'adb'))

if __name__=='__main__':
    unittest.main()
