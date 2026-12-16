import tempfile
import unittest
from pathlib import Path

from outputs import beside_source


class BesideTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.source = self.folder/'测试 Paper.PDF'
        self.source.write_bytes(b'%PDF-1.4 original')

    def fake(self, job, progress):
        self.scratch = Path(job['outputDir'])
        self.assertNotEqual(self.scratch,self.folder)
        for name in ['mono.pdf','dual.pdf','mineru.pdf','report.json']:
            (self.scratch/name).write_bytes(b'%PDF-1.4 test')
        return dict(output=str(self.scratch/'mono.pdf'),dual=str(self.scratch/'dual.pdf'),
                    mineru=str(self.scratch/'mineru.pdf'))

    def export(self, **options):
        out = beside_source(dict(pdf=str(self.source),**options),self.fake,None)
        self.assertFalse(self.scratch.exists())
        self.assertNotIn('mineru',out)
        self.assertEqual(out['output_dir'],str(self.folder))
        self.assertEqual(self.source.read_bytes(),b'%PDF-1.4 original')
        return out

    def test_default_repeat_and_collision(self):
        first = self.export()
        self.assertFalse(first['dual'])
        self.assertEqual(Path(first['output']).name,'测试 Paper-译文.pdf')
        Path(first['output']).write_bytes(b'previous')
        second = self.export()
        self.assertEqual(Path(second['output']).name,'测试 Paper-译文 (2).pdf')
        self.assertEqual(Path(first['output']).read_bytes(),b'previous')
        self.assertEqual(len(list(self.folder.iterdir())),3)

    def test_dual_and_both(self):
        dual = self.export(outputFormat='dual')
        self.assertFalse(dual['output'])
        self.assertEqual(Path(dual['dual']).name,'测试 Paper-双语.pdf')
        out = self.export(outputFormat='both')
        self.assertEqual(len(list(self.folder.iterdir())),4)
        self.assertTrue(Path(out['output']).is_file() and Path(out['dual']).is_file())

    def test_invalid_output_does_not_leave_partial_pair(self):
        def partial(job,progress):
            out = self.fake(job,progress)
            Path(out['dual']).write_bytes(b'error')
            return out
        with self.assertRaises(ValueError):
            beside_source(dict(pdf=str(self.source),outputFormat='both'),partial,None)
        self.assertFalse(self.scratch.exists())
        self.assertEqual(list(self.folder.iterdir()),[self.source])

    def test_engine_failure_cleans_scratch(self):
        def fail(job,progress):
            self.fake(job,progress)
            raise RuntimeError('stop')
        with self.assertRaises(RuntimeError):
            beside_source(dict(pdf=str(self.source)),fail,None)
        self.assertFalse(self.scratch.exists())
        self.assertEqual(list(self.folder.iterdir()),[self.source])
