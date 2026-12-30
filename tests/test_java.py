"""The parts of the port's Java code that need no Android, run on this computer."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = ROOT / 'tools/apk/src/dev/opluscam/port'
LAB = ROOT / 'tools/apk/lab/dev/opluscam/port'
# test -> the classes it needs
TESTS = {'ExposureTest': [PORT / 'Exposure.java'], 'ProbeFileTest': [LAB / 'ProbeFile.java']}


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'needs a JDK')
class Java(unittest.TestCase):
    def test_all(self):
        with tempfile.TemporaryDirectory() as out:
            files = [ROOT / 'tests/java' / f'{t}.java' for t in TESTS]
            files += {c for classes in TESTS.values() for c in classes}
            build = subprocess.run(['javac', '-d', out, *map(str, files)], capture_output=True, text=True)
            self.assertEqual(build.returncode, 0, build.stderr)
            for t in TESTS:
                with self.subTest(t):
                    run = subprocess.run(['java', '-cp', out, f'dev.opluscam.port.{t}'], capture_output=True, text=True)
                    self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == '__main__':
    unittest.main()
