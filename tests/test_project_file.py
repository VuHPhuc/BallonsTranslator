import os
import os.path as osp
import tempfile
import time
import unittest

import numpy as np

from ballontranslator.utils.folder_history import read_translation_progress
from ballontranslator.utils.io_utils import imwrite
from ballontranslator.utils.proj_imgtrans import ProjImgTrans
from ballontranslator.utils.project_file import find_project_file
from ballontranslator.utils.textblock import TextBlock


class TestRenamedFolderProject(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_dir = osp.join(self.temp_dir.name, 'ch1')
        os.makedirs(self.old_dir)
        for name in ('001.png', '002.png'):
            imwrite(osp.join(self.old_dir, name), np.full((8, 8, 3), 255, np.uint8))
        project = ProjImgTrans()
        project.load(self.old_dir)
        project.pages['001.png'] = [
            TextBlock(xyxy=[0, 0, 4, 4], text=['a'], translation='xin chào'),
        ]
        project.save()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _rename(self, new_name: str) -> str:
        new_dir = osp.join(self.temp_dir.name, new_name)
        os.rename(self.old_dir, new_dir)
        return new_dir

    def test_renamed_folder_keeps_its_project(self):
        new_dir = self._rename('Chapter 1')
        project = ProjImgTrans()

        with self.assertLogs('BallonTranslator', level='INFO'):
            new_project = project.load(new_dir)

        self.assertFalse(new_project)
        self.assertEqual(osp.basename(project.proj_path), 'imgtrans_ch1.json')
        self.assertEqual(project.pages['001.png'][0].translation, 'xin chào')
        self.assertEqual(tuple(read_translation_progress(new_dir)), (1, 2))

        # Saves go back to the same file; no second project appears.
        project.save()
        project_files = sorted(f for f in os.listdir(new_dir) if f.endswith('.json'))
        self.assertEqual(project_files, ['imgtrans_ch1.json'])

    def test_expected_name_wins_and_newest_earlier_file_is_used(self):
        new_dir = self._rename('ch1 final')
        older = osp.join(new_dir, 'imgtrans_ch1_draft.json')
        with open(osp.join(new_dir, 'imgtrans_ch1.json'), 'rb') as src, open(older, 'wb') as dst:
            dst.write(src.read())
        past = time.time() - 3600
        os.utime(older, (past, past))

        with self.assertLogs('BallonTranslator', level='WARNING'):
            self.assertEqual(osp.basename(find_project_file(new_dir)), 'imgtrans_ch1.json')

        expected = osp.join(new_dir, 'imgtrans_ch1 final.json')
        with open(expected, 'w', encoding='utf-8') as f:
            f.write('{}')
        self.assertEqual(find_project_file(new_dir), expected)

    def test_folder_without_any_project_starts_a_new_one(self):
        fresh = osp.join(self.temp_dir.name, 'fresh')
        os.makedirs(fresh)
        imwrite(osp.join(fresh, '001.png'), np.full((8, 8, 3), 255, np.uint8))

        project = ProjImgTrans()
        self.assertTrue(project.load(fresh))
        self.assertTrue(osp.exists(osp.join(fresh, 'imgtrans_fresh.json')))


if __name__ == '__main__':
    unittest.main()
