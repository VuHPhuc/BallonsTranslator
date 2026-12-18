import os
import os.path as osp
import tempfile
import unittest
import json
import time

from unittest.mock import patch

import numpy as np

from ballontranslator.utils.folder_history import (
    FolderHistoryItem,
    FolderHistoryManager,
    TranslationProgress,
    count_folder_images,
    read_translation_progress,
)
from ballontranslator.utils.io_utils import imwrite
from ballontranslator.utils.proj_imgtrans import ProjImgTrans
from ballontranslator.utils.textblock import TextBlock


class TestFolderHistoryManager(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.history_file = osp.join(self.temp_dir.name, 'test_history.json')
        self.manager = FolderHistoryManager(file_path=self.history_file)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_add_and_get_items(self):
        folder_a = osp.join(self.temp_dir.name, 'manga_a')
        folder_b = osp.join(self.temp_dir.name, 'manga_b')
        os.makedirs(folder_a, exist_ok=True)
        os.makedirs(folder_b, exist_ok=True)

        self.manager.add_or_update(folder_a, starred=False)
        self.manager.add_or_update(folder_b, starred=True)

        items = self.manager.get_items()
        self.assertEqual(len(items), 2)
        # Starred item must be prioritized at index 0
        self.assertTrue(items[0].starred)
        self.assertEqual(items[0].name, 'manga_b')
        self.assertFalse(items[1].starred)
        self.assertEqual(items[1].name, 'manga_a')

    def test_toggle_star(self):
        folder_a = osp.join(self.temp_dir.name, 'manga_a')
        os.makedirs(folder_a, exist_ok=True)
        self.manager.add_or_update(folder_a, starred=False)

        # Toggle to True
        new_state = self.manager.toggle_star(folder_a)
        self.assertTrue(new_state)
        items = self.manager.get_items()
        self.assertTrue(items[0].starred)

        # Toggle to False
        new_state = self.manager.toggle_star(folder_a)
        self.assertFalse(new_state)
        items = self.manager.get_items()
        self.assertFalse(items[0].starred)

    def test_clear_history_preserves_starred_items(self):
        """CRITICAL: Starred folders must NEVER be cleared by clear_history."""
        f1 = osp.join(self.temp_dir.name, 'f1')
        f2 = osp.join(self.temp_dir.name, 'f2')
        f3 = osp.join(self.temp_dir.name, 'f3')
        os.makedirs(f1, exist_ok=True)
        os.makedirs(f2, exist_ok=True)
        os.makedirs(f3, exist_ok=True)

        self.manager.add_or_update(f1, starred=True)
        self.manager.add_or_update(f2, starred=False)
        self.manager.add_or_update(f3, starred=True)

        self.assertEqual(len(self.manager.get_items()), 3)

        # Clear history
        removed = self.manager.clear_history()
        self.assertEqual(removed, 1)

        remaining = self.manager.get_items()
        self.assertEqual(len(remaining), 2)
        remaining_names = {item.name for item in remaining}
        self.assertEqual(remaining_names, {'f1', 'f3'})
        self.assertTrue(all(item.starred for item in remaining))

    def test_persistence_and_reloading(self):
        f1 = osp.join(self.temp_dir.name, 'manga1')
        os.makedirs(f1, exist_ok=True)
        self.manager.add_or_update(f1, starred=True)

        # Create new manager instance pointing to the same file
        new_manager = FolderHistoryManager(file_path=self.history_file)
        items = new_manager.get_items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].name, 'manga1')
        self.assertTrue(items[0].starred)

    def test_set_and_toggle_star_persistence(self):
        f1 = osp.join(self.temp_dir.name, 'manga_star_test')
        os.makedirs(f1, exist_ok=True)
        self.manager.add_or_update(f1, starred=False)

        # Explicitly set star
        self.manager.set_star(f1, True)
        self.assertTrue(self.manager.get_items()[0].starred)

        # Reload from disk
        reloaded = FolderHistoryManager(file_path=self.history_file)
        self.assertTrue(reloaded.get_items()[0].starred)

        # Toggle star to False
        self.manager.toggle_star(f1)
        self.assertFalse(self.manager.get_items()[0].starred)

        # Reload from disk
        reloaded2 = FolderHistoryManager(file_path=self.history_file)
        self.assertFalse(reloaded2.get_items()[0].starred)

    def test_search_and_filter_starred(self):
        f1 = osp.join(self.temp_dir.name, 'Naruto_01')
        f2 = osp.join(self.temp_dir.name, 'OnePiece_01')
        f3 = osp.join(self.temp_dir.name, 'Naruto_02')
        os.makedirs(f1, exist_ok=True)
        os.makedirs(f2, exist_ok=True)
        os.makedirs(f3, exist_ok=True)

        self.manager.add_or_update(f1, starred=True)
        self.manager.add_or_update(f2, starred=False)
        self.manager.add_or_update(f3, starred=False)

        # Filter starred only
        starred_items = self.manager.get_items(filter_starred=True)
        self.assertEqual(len(starred_items), 1)
        self.assertEqual(starred_items[0].name, 'Naruto_01')

        # Query search
        search_items = self.manager.get_items(query='Naruto')
        self.assertEqual(len(search_items), 2)
        search_names = {item.name for item in search_items}
        self.assertEqual(search_names, {'Naruto_01', 'Naruto_02'})

    def test_relocate_keeps_star_and_time(self):
        old = osp.join(self.temp_dir.name, 'old_place', 'ch1')
        new = osp.join(self.temp_dir.name, 'new_place', 'chapter 1')
        os.makedirs(new)
        imwrite(osp.join(new, '001.png'), np.full((4, 4, 3), 255, np.uint8))
        self.manager.add_or_update(old, starred=True)
        opened = self.manager.get_items()[0].last_opened

        item = self.manager.relocate(old, new)

        self.assertEqual(item.name, 'chapter 1')
        self.assertTrue(item.starred)
        self.assertEqual(item.last_opened, opened)
        self.assertEqual(item.page_count, 1)
        reloaded = FolderHistoryManager(file_path=self.history_file).get_items()
        self.assertEqual([i.name for i in reloaded], ['chapter 1'])
        self.assertIsNone(self.manager.relocate(old, new))

    def test_relocate_onto_existing_entry_merges(self):
        old = osp.join(self.temp_dir.name, 'gone')
        new = osp.join(self.temp_dir.name, 'here')
        os.makedirs(new)
        self.manager.add_or_update(old, starred=True)
        self.manager.add_or_update(new, starred=False)

        self.manager.relocate(old, new)

        items = self.manager.get_items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].name, 'here')
        self.assertTrue(items[0].starred)

class TestTranslationProgress(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.folder = osp.join(self.temp_dir.name, 'chapter_01')
        os.makedirs(self.folder)
        for name in ('001.png', '002.png', '003.png', '004.png'):
            imwrite(osp.join(self.folder, name), np.full((8, 8, 3), 255, np.uint8))
        self.project = ProjImgTrans()
        self.project.load(self.folder)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_folder_without_project_has_no_progress(self):
        empty = osp.join(self.temp_dir.name, 'never_opened')
        os.makedirs(empty)
        self.assertIsNone(read_translation_progress(empty))

    def test_counts_pipeline_and_hand_translated_pages(self):
        self.assertEqual(read_translation_progress(self.folder), TranslationProgress(0, 4))

        # Pipeline-finished page, even without text blocks.
        self.project.mark_translation_finished('001.png', 'Vietnamese')
        # Hand-translated page: every block has a translation, no pipeline flag.
        self.project.pages['002.png'] = [
            TextBlock(xyxy=[0, 0, 4, 4], text=['a'], translation='xin chào'),
            TextBlock(xyxy=[4, 4, 8, 8], text=['b'], translation='tạm biệt'),
        ]
        # Partly translated page does not count.
        self.project.pages['003.png'] = [
            TextBlock(xyxy=[0, 0, 4, 4], text=['a'], translation='xong'),
            TextBlock(xyxy=[4, 4, 8, 8], text=['b'], translation='  '),
        ]
        self.project.save()

        progress = read_translation_progress(self.folder)
        self.assertEqual(progress, TranslationProgress(2, 4))
        self.assertFalse(progress.complete)

    def test_rereads_only_after_the_project_changes(self):
        self.assertEqual(read_translation_progress(self.folder).translated, 0)
        with patch('ballontranslator.utils.folder_history.json.load', wraps=json.load) as spy:
            read_translation_progress(self.folder)
            self.assertEqual(spy.call_count, 0)

            for name in self.project.pages:
                self.project.mark_translation_finished(name, 'Vietnamese')
            self.project.save()
            progress = read_translation_progress(self.folder)
            self.assertEqual(spy.call_count, 1)
        self.assertTrue(progress.complete)

    def test_malformed_project_warns_and_keeps_file(self):
        proj_path = self.project.proj_path
        with open(proj_path, 'w', encoding='utf-8') as f:
            f.write('{not json')
        with self.assertLogs('BallonTranslator', level='WARNING'):
            self.assertIsNone(read_translation_progress(self.folder))
        with open(proj_path, 'r', encoding='utf-8') as f:
            self.assertEqual(f.read(), '{not json')


if __name__ == '__main__':
    unittest.main()
