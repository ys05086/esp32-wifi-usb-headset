"""Check that the app sets the BLAS limit before audio imports, then restores it."""
import builtins
import os
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch


class StartupTests(unittest.TestCase):
    def test_numpy_limit_is_scoped_to_startup(self):
        class AudioImport(Exception):
            pass

        original_import = builtins.__import__
        key = 'OPENBLAS_NUM_THREADS'

        def observe(name, *args, **kwargs):
            if name == 'numpy':
                seen.append(os.environ.get(key))
                return None  # No array computation is needed during this check.
            if name in ('sounddevice', 'audio_quality', 'client'):
                raise AudioImport
            return original_import(name, *args, **kwargs)

        for initial in (None, '8'):
            with self.subTest(initial=initial), patch.dict(os.environ):
                os.environ.pop(key, None)
                if initial is not None:
                    os.environ[key] = initial
                seen = []
                with patch('builtins.__import__', observe), self.assertRaises(AudioImport):
                    runpy.run_path(str(Path(__file__).with_name('app.py')), run_name='__main__')
                self.assertEqual(seen, ['1'])
                self.assertEqual(os.environ.get(key), initial)
