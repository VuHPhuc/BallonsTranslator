import os
import os.path as osp
import sys
import unittest

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from qtpy.QtWidgets import QApplication, QDialog
from qtpy.QtCore import Qt, QMutex

from ballontranslator.utils.config import pcfg
from ballontranslator.utils.folder_history import FolderHistoryManager
from ballontranslator.utils import shared
from ballontranslator.utils.font_registry import FontRegistry
from ballontranslator.utils.lock import RUNTIME_LOCKS


class TestFolderLauncherDialogUI(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)
        shared.FONT_REGISTRY = FontRegistry()
        RUNTIME_LOCKS['model_loading'] = QMutex()

    def test_launcher_dialog_selection_and_shortcuts(self):
        from ballontranslator.ui.folder_launcher_dialog import FolderLauncherDialog
        dialog = FolderLauncherDialog()
        try:
            # Verify initial components
            self.assertEqual(dialog.width(), 940)
            self.assertEqual(dialog.height(), 610)
            self.assertIsNotNone(dialog.search_input)
            self.assertIsNotNone(dialog.browse_btn)
            self.assertIsNotNone(dialog.clear_btn)

            # Test selecting a folder
            test_path = 'D:/test_manga_chapter'
            dialog.on_select_folder(test_path)
            self.assertEqual(dialog.selected_folder, test_path)
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_drag_title_and_card_clicks(self):
        from ballontranslator.ui.folder_launcher_dialog import (
            FolderLauncherDialog,
            FolderCardItemWidget,
        )
        from ballontranslator.utils.folder_history import FolderHistoryItem
        from qtpy.QtGui import QMouseEvent
        from qtpy.QtCore import QPoint, QPointF

        dialog = FolderLauncherDialog()
        try:
            # Title bar allows drag, but buttons inside title bar do not
            self.assertTrue(dialog._can_drag_title(dialog.title_bar))
            self.assertFalse(dialog._can_drag_title(dialog.close_button))
            self.assertFalse(dialog._can_drag_title(dialog.browse_btn))
            self.assertFalse(dialog._can_drag_title(dialog.clear_btn))
            self.assertFalse(dialog._can_drag_title(dialog.search_input))

            # Test FolderCardItemWidget click
            import tempfile
            temp_dir = tempfile.TemporaryDirectory()
            self.addCleanup(temp_dir.cleanup)
            existing_path = temp_dir.name.replace('\\', '/')
            item = FolderHistoryItem(
                path=existing_path,
                name='test_path',
                last_opened=100.0,
                starred=False,
                page_count=10,
                cover_image=None,
            )
            card = FolderCardItemWidget(item)
            clicked_paths = []
            card.folder_clicked.connect(clicked_paths.append)

            # Not dragged by dialog
            self.assertFalse(dialog._can_drag_title(card))

            # Simulate click on card body (not star, not delete)
            pos = QPoint(100, 30)
            press_evt = QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                QPointF(pos),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            card.mousePressEvent(press_evt)

            release_evt = QMouseEvent(
                QMouseEvent.Type.MouseButtonRelease,
                QPointF(pos),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            card.mouseReleaseEvent(release_evt)

            self.assertEqual(clicked_paths, [existing_path])

            # Clicking a folder that no longer exists asks where it went.
            missing = FolderCardItemWidget(FolderHistoryItem(path='D:/no/such/chapter', name='chapter'))
            opened, relocating = [], []
            missing.folder_clicked.connect(opened.append)
            missing.relocate_requested.connect(relocating.append)
            missing.mousePressEvent(press_evt)
            missing.mouseReleaseEvent(release_evt)
            self.assertEqual((opened, relocating), ([], ['D:/no/such/chapter']))
            missing.deleteLater()
            card.deleteLater()
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_card_shows_translation_progress_from_project(self):
        import tempfile
        import numpy as np
        from ballontranslator.ui.folder_launcher_dialog import (
            FolderCardItemWidget,
            TranslationProgressIndicator,
        )
        from ballontranslator.utils.folder_history import FolderHistoryItem
        from ballontranslator.utils.io_utils import imwrite
        from ballontranslator.utils.proj_imgtrans import ProjImgTrans

        with tempfile.TemporaryDirectory() as temp_dir:
            folder = osp.join(temp_dir, 'chapter_02')
            os.makedirs(folder)
            for name in ('001.png', '002.png'):
                imwrite(osp.join(folder, name), np.full((8, 8, 3), 255, np.uint8))
            project = ProjImgTrans()
            project.load(folder)
            project.mark_translation_finished('001.png', 'Vietnamese')
            project.save()

            translated = FolderCardItemWidget(FolderHistoryItem(path=folder, name='chapter_02'))
            never_opened = FolderCardItemWidget(
                FolderHistoryItem(path=temp_dir, name=osp.basename(temp_dir))
            )
            try:
                indicator = translated.findChild(TranslationProgressIndicator)
                self.assertIsNotNone(indicator)
                self.assertEqual(tuple(indicator.progress), (1, 2))
                self.assertEqual(indicator.toolTip(), '1/2 trang đã dịch')
                self.assertFalse(translated.grab().isNull())
                self.assertIsNone(never_opened.findChild(TranslationProgressIndicator))
            finally:
                translated.deleteLater()
                never_opened.deleteLater()

    def test_row_context_menu_actions(self):
        import tempfile
        from unittest.mock import patch
        from qtpy.QtCore import QPoint
        from qtpy.QtGui import QContextMenuEvent
        from qtpy.QtWidgets import QMenu
        from ballontranslator.ui.folder_launcher_dialog import FolderLauncherDialog

        class ScriptedMenu(QMenu):
            """Returns the action named by ``pick`` instead of blocking."""
            pick = ''
            shown = {}

            def exec(self, *args):
                ScriptedMenu.shown = {
                    a.text(): (a.isEnabled(), a.isVisible())
                    for a in self.actions() if not a.isSeparator()
                }
                return next((a for a in self.actions() if a.text() == self.pick), None)

        def open_menu(dialog, path, pick):
            card = next(c for c in dialog._cards if c.item.path == path)
            ScriptedMenu.pick = pick
            event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(20, 20), QPoint(20, 20))
            card.contextMenuEvent(event)

        with tempfile.TemporaryDirectory() as temp_dir:
            here = osp.join(temp_dir, 'here').replace('\\', '/')
            moved_to = osp.join(temp_dir, 'moved').replace('\\', '/')
            gone = osp.join(temp_dir, 'gone').replace('\\', '/')
            os.makedirs(here)
            os.makedirs(moved_to)
            manager = FolderHistoryManager(file_path=osp.join(temp_dir, 'history.json'))
            manager.add_or_update(here)
            manager.add_or_update(gone, starred=True)

            with patch.object(FolderHistoryManager, '_instance', manager), \
                    patch('ballontranslator.ui.folder_launcher_dialog.QMenu', ScriptedMenu):
                dialog = FolderLauncherDialog()
                try:
                    here = manager.get_items(query='here')[0].path
                    gone = manager.get_items(query='gone')[0].path

                    open_menu(dialog, here, 'Sao chép đường dẫn')
                    self.assertEqual(QApplication.clipboard().text(), osp.normpath(here))
                    self.assertFalse(ScriptedMenu.shown['Tìm lại thư mục…'][1])

                    opened = []
                    dialog.on_select_folder = opened.append
                    dialog.refresh_list()
                    open_menu(dialog, here, 'Mở chapter')
                    self.assertEqual(opened, [here])

                    open_menu(dialog, here, 'Gắn sao')
                    self.assertTrue(manager.get_items(query='here')[0].starred)

                    # A missing folder cannot be opened but can be re-linked.
                    with patch(
                        'ballontranslator.ui.folder_launcher_dialog.QFileDialog.getExistingDirectory',
                        return_value=moved_to,
                    ):
                        open_menu(dialog, gone, 'Tìm lại thư mục…')
                    self.assertFalse(ScriptedMenu.shown['Mở chapter'][0])
                    self.assertTrue(ScriptedMenu.shown['Tìm lại thư mục…'][1])
                    names = {item.name: item.starred for item in manager.get_items()}
                    self.assertEqual(names, {'here': True, 'moved': True})
                    self.assertTrue(any(c.item.name == 'moved' for c in dialog._cards))

                    open_menu(dialog, manager.get_items(query='moved')[0].path, 'Xóa khỏi lịch sử')
                    self.assertEqual([i.name for i in manager.get_items()], ['here'])
                finally:
                    dialog.close()
                    dialog.deleteLater()
                    QApplication.processEvents()

    def test_arrow_keys_choose_the_row_enter_opens(self):
        import tempfile
        from unittest.mock import patch
        from qtpy.QtTest import QTest
        from ballontranslator.ui.folder_launcher_dialog import FolderLauncherDialog

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = FolderHistoryManager(file_path=osp.join(temp_dir, 'history.json'))
            for order, name in enumerate(('ch1', 'ch2', 'ch3')):
                folder = osp.join(temp_dir, name)
                os.makedirs(folder)
                manager.add_or_update(folder)
                manager.get_items(query=name)[0].last_opened = 100 - order  # ch1 first
            paths = {item.name: item.path for item in manager.get_items()}

            with patch.object(FolderHistoryManager, '_instance', manager):
                dialog = FolderLauncherDialog()
                dialog.show()
                try:
                    current = lambda: [c.item.name for c in dialog._cards if c.property('current')]
                    self.assertEqual(current(), ['ch1'])

                    QTest.keyClick(dialog.search_input, Qt.Key.Key_Down)
                    self.assertEqual(current(), ['ch2'])
                    for _ in range(3):
                        QTest.keyClick(dialog.search_input, Qt.Key.Key_Down)
                    self.assertEqual(current(), ['ch3'])
                    QTest.keyClick(dialog.search_input, Qt.Key.Key_Up)
                    self.assertEqual(current(), ['ch2'])

                    # Starring rebuilds the list; the chosen row stays chosen.
                    dialog._on_star_toggled(paths['ch2'], True)
                    self.assertEqual(current(), ['ch2'])

                    # Filtering away the chosen row moves to the first match.
                    QTest.keyClicks(dialog.search_input, 'ch3')
                    self.assertEqual(current(), ['ch3'])
                    QTest.keyClick(dialog.search_input, Qt.Key.Key_Return)
                    self.assertEqual(dialog.selected_folder, paths['ch3'])
                finally:
                    dialog.close()
                    dialog.deleteLater()
                    QApplication.processEvents()

    def test_dropping_a_folder_or_page_opens_its_folder(self):
        import tempfile
        from unittest.mock import patch
        from qtpy.QtCore import QMimeData, QPoint, QPointF, QUrl
        from qtpy.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent
        from ballontranslator.ui.folder_launcher_dialog import FolderLauncherDialog

        def mime_for(*urls):
            mime = QMimeData()
            mime.setUrls(list(urls))
            return mime

        copy = Qt.DropAction.CopyAction
        left = Qt.MouseButton.LeftButton
        no_mod = Qt.KeyboardModifier.NoModifier

        with tempfile.TemporaryDirectory() as temp_dir:
            chapter = osp.join(temp_dir, 'chapter 7')
            os.makedirs(chapter)
            page = osp.join(chapter, '001.png')
            open(page, 'wb').close()
            manager = FolderHistoryManager(file_path=osp.join(temp_dir, 'history.json'))

            with patch.object(FolderHistoryManager, '_instance', manager):
                dialog = FolderLauncherDialog()
                try:
                    self.assertFalse(dialog.search_input.acceptDrops())

                    web = mime_for(QUrl('https://example.com/a.png'))
                    enter = QDragEnterEvent(QPoint(5, 5), copy, web, left, no_mod)
                    dialog.dragEnterEvent(enter)
                    self.assertFalse(enter.isAccepted())

                    folder_drag = mime_for(QUrl.fromLocalFile(chapter))
                    enter = QDragEnterEvent(QPoint(5, 5), copy, folder_drag, left, no_mod)
                    dialog.dragEnterEvent(enter)
                    self.assertTrue(enter.isAccepted())
                    self.assertTrue(dialog.right_panel.property('drop_active'))
                    self.assertEqual(dialog.title_lbl.text(), 'Thả thư mục vào đây để mở')
                    dialog.dragLeaveEvent(QDragLeaveEvent())
                    self.assertFalse(dialog.right_panel.property('drop_active'))
                    self.assertEqual(dialog.title_lbl.text(), 'Chọn chapter để tiếp tục dịch')

                    # Dropping a page image opens the chapter that holds it.
                    page_drop = mime_for(QUrl.fromLocalFile(page))
                    dialog.dropEvent(QDropEvent(QPointF(5, 5), copy, page_drop, left, no_mod))
                    self.assertEqual(osp.normpath(dialog.selected_folder), osp.normpath(chapter))
                    self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                finally:
                    dialog.close()
                    dialog.deleteLater()
                    QApplication.processEvents()

    def test_launcher_dialog_reject_on_close(self):
        from ballontranslator.ui.folder_launcher_dialog import FolderLauncherDialog
        dialog = FolderLauncherDialog()
        try:
            self.assertIsNone(dialog.selected_folder)
            dialog.close_button.click()
            self.assertIsNone(dialog.selected_folder)
            self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_mainwindow_has_clean_workspace(self):
        # MainWindow registers its view widgets globally, so a process can
        # build it only once; the folder-opening checks share this window and
        # close it while the temporary project still exists. Closing saves the
        # config, so config and history are redirected to the temp folder.
        import tempfile
        from unittest import mock
        import numpy as np
        from ballontranslator.ui.mainwindow import MainWindow
        from ballontranslator.utils import proj_imgtrans
        from ballontranslator.utils.io_utils import imwrite

        with tempfile.TemporaryDirectory() as tmp:
            proj_dir = osp.join(tmp, 'chapter')
            os.makedirs(proj_dir)
            for name in ('001.png', '002.png'):
                imwrite(osp.join(proj_dir, name), np.full((32, 24, 3), 255, np.uint8))
            history = FolderHistoryManager(file_path=osp.join(tmp, 'history.json'))
            temp_config = mock.patch.object(shared, 'CONFIG_PATH', osp.join(tmp, 'config.json'))
            temp_history = mock.patch.object(FolderHistoryManager, '_instance', history)
            # No startup network update check from a test window.
            no_update_check = mock.patch.object(pcfg, 'check_update_on_startup', False)
            # The window publishes its canvas and text manager as module
            # globals; later tests must not reach them once it is deleted.
            from ballontranslator.ui import shared_widget as SW
            shared_widgets = mock.patch.multiple(SW, canvas=SW.canvas, st_manager=SW.st_manager)
            for patcher in (temp_config, temp_history, no_update_check, shared_widgets):
                patcher.start()
                self.addCleanup(patcher.stop)
            win = MainWindow(self.app, pcfg, open_dir='')
            try:
                # Main window central widget is comicTransSplitter
                self.assertEqual(win.centralStackWidget.currentWidget(), win.comicTransSplitter)
                # showFolderHistoryDialog method is present and callable
                self.assertTrue(callable(win.showFolderHistoryDialog))

                # Opening a folder decodes its first page exactly once.
                with mock.patch.object(proj_imgtrans, 'imread', wraps=proj_imgtrans.imread) as imread_spy:
                    win.OpenProj(proj_dir)
                first_page = osp.normpath(osp.join(proj_dir, '001.png'))
                page_reads = [
                    call for call in imread_spy.call_args_list
                    if osp.normpath(call.args[0]) == first_page
                ]
                self.assertEqual(len(page_reads), 1)
                self.assertEqual(win.imgtrans_proj.current_img, '001.png')
                self.assertEqual(win.pageList.currentItem().text(), '001.png')
                self.assertEqual(win.imgtrans_proj.img_array.shape[:2], (32, 24))

                # Switching pages after opening still loads the new page.
                win.pageList.setCurrentRow(1)
                self.assertEqual(win.imgtrans_proj.current_img, '002.png')
                self.assertIsNotNone(win.imgtrans_proj.img_array)

                # Choosing the open folder again in the library reloads it,
                # so pages deleted or added outside the app are picked up.
                os.remove(osp.join(proj_dir, '001.png'))
                imwrite(osp.join(proj_dir, '003.png'), np.full((32, 24, 3), 255, np.uint8))
                launcher = mock.MagicMock()
                launcher.exec_.return_value = QDialog.DialogCode.Accepted
                launcher.selected_folder = proj_dir
                with mock.patch(
                    'ballontranslator.ui.folder_launcher_dialog.FolderLauncherDialog',
                    return_value=launcher,
                ):
                    win.showFolderHistoryDialog()
                self.assertEqual(list(win.imgtrans_proj.pages), ['002.png', '003.png'])
                self.assertEqual(
                    [win.pageList.item(row).text() for row in range(win.pageList.count())],
                    ['002.png', '003.png'],
                )

                # Deleting a page in Explorer reloads the open folder by itself.
                from qtpy.QtTest import QTest
                os.remove(osp.join(proj_dir, '002.png'))
                for _ in range(100):
                    if list(win.imgtrans_proj.pages) == ['003.png']:
                        break
                    QTest.qWait(50)
                self.assertEqual(list(win.imgtrans_proj.pages), ['003.png'])
                self.assertEqual(win.pageList.count(), 1)

                # With the option off, the page list waits for a manual reopen.
                with mock.patch.object(pcfg, 'auto_reload_project_folder', False):
                    imwrite(osp.join(proj_dir, '004.png'), np.full((32, 24, 3), 255, np.uint8))
                    QTest.qWait(1200)
                    self.assertEqual(list(win.imgtrans_proj.pages), ['003.png'])
            finally:
                win.close()
                win.deleteLater()
            self.assertTrue(osp.exists(osp.join(tmp, 'config.json')))

    def test_launch_exits_when_folder_dialog_rejected(self):
        from unittest import mock
        from ballontranslator import launch

        mock_dialog = mock.MagicMock()
        mock_dialog.exec_.return_value = QDialog.DialogCode.Rejected
        mock_dialog.selected_folder = None

        with mock.patch.object(launch.args, 'headless', False), \
             mock.patch.object(launch.args, 'proj_dir', ''), \
             mock.patch('ballontranslator.ui.folder_launcher_dialog.FolderLauncherDialog', return_value=mock_dialog), \
             mock.patch('ballontranslator.ui.mainwindow.MainWindow') as mock_main_win:
            # Recreate minimal mocks needed by main()
            with mock.patch('ballontranslator.launch.ensure_resource_theme_files'), \
                 mock.patch('ballontranslator.utils.core_requirements.ensure_core_requirements', return_value=False), \
                 mock.patch('ballontranslator.utils.network_mirrors.auto_fill_network_mirrors', return_value=False):
                # When dialog is rejected (e.g. user clicked X), main should return 0 and MainWindow should NOT be created
                exit_code = launch.main()
                self.assertEqual(exit_code, 0)
                mock_main_win.assert_not_called()

    def test_launch_opens_chosen_folder_when_accepted(self):
        from unittest import mock
        from ballontranslator import launch

        mock_dialog = mock.MagicMock()
        mock_dialog.exec_.return_value = QDialog.DialogCode.Accepted
        mock_dialog.selected_folder = 'D:/test_folder_manga'

        mock_instance = mock.MagicMock()
        mock_instance.restart_signal = mock.MagicMock()

        with mock.patch.object(launch.args, 'headless', False), \
             mock.patch.object(launch.args, 'proj_dir', ''), \
             mock.patch('ballontranslator.ui.folder_launcher_dialog.FolderLauncherDialog', return_value=mock_dialog), \
             mock.patch('ballontranslator.ui.mainwindow.MainWindow', return_value=mock_instance) as mock_main_win:
            with mock.patch('ballontranslator.launch.ensure_resource_theme_files'), \
                 mock.patch('ballontranslator.utils.core_requirements.ensure_core_requirements', return_value=False), \
                 mock.patch('ballontranslator.utils.network_mirrors.auto_fill_network_mirrors', return_value=False), \
                 mock.patch.object(self.app, 'exec', return_value=0):
                exit_code = launch.main()
                self.assertEqual(exit_code, 0)
                mock_main_win.assert_called_once()
                self.assertEqual(mock_main_win.call_args.kwargs.get('open_dir'), 'D:/test_folder_manga')
                mock_instance.show.assert_called_once()


if __name__ == '__main__':
    unittest.main()
