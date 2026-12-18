import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from ballontranslator.utils import updater
from ballontranslator.utils.config import ProgramConfig
from ballontranslator.utils.logger import logger as LOGGER


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ['git', *args], cwd=str(cwd), check=True, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ).stdout.strip()


def _commit(repo: Path, name: str, text: str, message: str) -> str:
    (repo / name).write_text(text, encoding='utf8')
    _git(repo, 'add', name)
    _git(repo, 'commit', '-q', '-m', message)
    return _git(repo, 'rev-parse', 'HEAD')


@unittest.skipIf(shutil.which('git') is None, 'git is not installed')
class GitBranchUpdaterTests(unittest.TestCase):
    """An install that is a git clone follows a pushed branch of its remote."""

    def setUp(self) -> None:
        # Git marks object files read-only; Windows cleanup must not fail on them.
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        tmp = Path(self._tmp.name)
        self.remote = tmp / 'remote.git'
        self.author = tmp / 'author'
        self.app = tmp / 'app'
        _git(tmp, 'init', '-q', '--bare', str(self.remote))
        _git(tmp, 'init', '-q', '-b', 'dev', str(self.author))
        for repo in (self.author,):
            _git(repo, 'config', 'user.name', 'Author')
            _git(repo, 'config', 'user.email', 'author@example.invalid')
            _git(repo, 'config', 'core.autocrlf', 'false')
        _commit(self.author, 'pyproject.toml', '[project]\nversion = "1.5.27"\n', 'initial')
        _git(self.author, 'remote', 'add', 'origin', str(self.remote))
        _git(self.author, 'push', '-q', 'origin', 'dev')
        _git(tmp, 'clone', '-q', '-b', 'dev', str(self.remote), str(self.app))
        _git(self.app, 'config', 'user.name', 'User')
        _git(self.app, 'config', 'user.email', 'user@example.invalid')
        _git(self.app, 'config', 'core.autocrlf', 'false')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make_updater(self) -> updater.BallonsTranslatorUpdater:
        return updater.BallonsTranslatorUpdater(
            program_path=str(self.app),
            cache_dir=str(self.app / '.btrans_cache'),
            git_remote='origin',
            git_branch='dev',
        )

    def push_from_author(self, name: str, text: str, message: str) -> str:
        commit = _commit(self.author, name, text, message)
        _git(self.author, 'push', '-q', 'origin', 'dev')
        return commit

    def test_pushed_commit_is_offered_and_installed_by_fast_forward(self) -> None:
        pushed = self.push_from_author('feature.py', 'NEW = 1\n', 'Add a feature')
        upd = self.make_updater()

        result = upd.check_latest_release()

        self.assertEqual(result.status, 'available')
        self.assertEqual(result.release_info.git_commit, pushed)
        self.assertIn('Add a feature', result.release_info.body)
        self.assertEqual(result.latest_version, f'origin/dev ({pushed[:7]})')
        self.assertFalse((self.app / 'feature.py').exists(), 'checking must not change files')

        applied = upd.apply_update(result.release_info, result.current_version)

        self.assertEqual(applied.status, 'updated')
        self.assertEqual(_git(self.app, 'rev-parse', 'HEAD'), pushed)
        self.assertEqual((self.app / 'feature.py').read_text(encoding='utf8'), 'NEW = 1\n')

    def test_up_to_date_when_nothing_was_pushed(self) -> None:
        result = self.make_updater().check_latest_release()

        self.assertEqual(result.status, 'up_to_date')
        self.assertIsNone(result.release_info)

    def test_local_commits_block_the_update_without_touching_files(self) -> None:
        self.push_from_author('feature.py', 'NEW = 1\n', 'Add a feature')
        local = _commit(self.app, 'mine.py', 'MINE = 1\n', 'Local work')

        with self.assertRaisesRegex(RuntimeError, '1 commit'):
            self.make_updater().check_latest_release()

        self.assertEqual(_git(self.app, 'rev-parse', 'HEAD'), local)
        self.assertFalse((self.app / 'feature.py').exists())

    def test_uncommitted_changes_block_installing(self) -> None:
        self.push_from_author('pyproject.toml', '[project]\nversion = "1.5.28"\n', 'Bump')
        upd = self.make_updater()
        result = upd.check_latest_release()
        before = _git(self.app, 'rev-parse', 'HEAD')
        (self.app / 'pyproject.toml').write_text('[project]\nversion = "local"\n', encoding='utf8')

        with self.assertRaisesRegex(RuntimeError, 'pyproject.toml'):
            upd.apply_update(result.release_info, result.current_version)

        self.assertEqual(_git(self.app, 'rev-parse', 'HEAD'), before)
        self.assertIn('local', (self.app / 'pyproject.toml').read_text(encoding='utf8'))

    def test_disabled_git_source_keeps_the_release_check(self) -> None:
        class ReleaseOnly(updater.BallonsTranslatorUpdater):
            def query_latest_release(self) -> updater.ReleaseInfo:
                return updater.ReleaseInfo('v1.5.27', '1.5.27', 'u', 'z')

        self.push_from_author('feature.py', 'NEW = 1\n', 'Add a feature')
        upd = ReleaseOnly(program_path=str(self.app), cache_dir=str(self.app / '.btrans_cache'))

        self.assertFalse(upd.uses_git_branch())
        self.assertEqual(upd.check_latest_release().status, 'up_to_date')


class GitUpdateConfigTests(unittest.TestCase):
    def test_defaults_follow_origin_dev(self) -> None:
        cfg = ProgramConfig()
        self.assertTrue(cfg.update_from_git_branch)
        self.assertEqual((cfg.update_git_remote, cfg.update_git_branch), ('origin', 'dev'))

    def test_invalid_values_fall_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / 'config.json'
            path.write_text(json.dumps({
                'update_from_git_branch': 'yes',
                'update_git_remote': '--upload-pack=x',
                'update_git_branch': 'my branch',
            }), encoding='utf8')
            with self.assertLogs(LOGGER, level='WARNING') as logs:
                cfg = ProgramConfig.load(str(path))
        warnings = '\n'.join(logs.output)
        for key in ('update_from_git_branch', 'update_git_remote', 'update_git_branch'):
            self.assertIn(key, warnings)
        self.assertTrue(cfg.update_from_git_branch)
        self.assertEqual((cfg.update_git_remote, cfg.update_git_branch), ('origin', 'dev'))

    def test_valid_values_are_kept(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / 'config.json'
            path.write_text(json.dumps({
                'update_from_git_branch': False,
                'update_git_remote': 'upstream',
                'update_git_branch': 'release/1.6',
            }), encoding='utf8')
            cfg = ProgramConfig.load(str(path))
        self.assertFalse(cfg.update_from_git_branch)
        self.assertEqual((cfg.update_git_remote, cfg.update_git_branch), ('upstream', 'release/1.6'))


if __name__ == '__main__':
    unittest.main()
