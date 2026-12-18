import json
import os
import shutil
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
from urllib.error import URLError
from urllib.request import Request, urlopen

from . import shared
from .logger import logger as LOGGER
from .version import get_current_version


RELEASES_URL = 'https://github.com/dmMaze/BallonsTranslator/releases'
LATEST_RELEASE_API_URL = 'https://api.github.com/repos/dmMaze/BallonsTranslator/releases/latest'
RELEASE_RESPONSE_CACHE_FILENAME = 'github_release_response.json'
UPDATE_BRANCH = 'userspace_update'
SOURCE_UPDATE_DIRS = ('ballontranslator', 'resources', 'config/llm_profile_builtin', 'scripts')
SOURCE_UPDATE_FILES = ('pyproject.toml', 'requirements.txt', 'launch_win.bat', 'launch.sh')
GIT_COMMAND_TIMEOUT = 120
# Commits listed in the update dialog; the merge still applies every commit.
GIT_UPDATE_NOTES_LIMIT = 50


@dataclass
class ReleaseInfo:
    tag_name: str
    version: str
    html_url: str
    zip_url: str
    name: str = ''
    body: str = ''
    published_at: str = ''
    # Set only for updates from a tracked git branch; apply_update then
    # fast-forwards to this commit instead of downloading a release zip.
    git_commit: str = ''


@dataclass
class UpdateResult:
    status: str
    current_version: str
    latest_version: str
    release_url: str = ''
    zip_path: str = ''
    release_info: Optional[ReleaseInfo] = None


def normalize_version_tag(version: str) -> str:
    """Normalize a release tag for version comparison and filenames.

    >>> normalize_version_tag('v1.4.1')
    '1.4.1'
    >>> normalize_version_tag(' release-2.0 ')
    '2.0'
    """

    value = version.strip()
    for prefix in ('release-', 'Release-', 'v', 'V'):
        if value.startswith(prefix):
            value = value[len(prefix):]
    return value


def version_sort_key(version: str):
    """Return a conservative comparable key for dotted app versions.

    >>> version_sort_key('1.4.10') > version_sort_key('1.4.2')
    True
    """

    parts = []
    for token in normalize_version_tag(version).replace('-', '.').split('.'):
        if token.isdigit():
            parts.append((0, int(token)))
        else:
            parts.append((1, token))
    return tuple(parts)


def is_remote_newer(local_version: str, remote_version: str) -> bool:
    """Return whether ``remote_version`` should update ``local_version``.

    >>> is_remote_newer('1.4.0', 'v1.4.1')
    True
    >>> is_remote_newer('1.4.1', 'v1.4.1')
    False
    """

    try:
        from packaging.version import Version

        return Version(normalize_version_tag(remote_version)) > Version(normalize_version_tag(local_version))
    except Exception:
        return version_sort_key(remote_version) > version_sort_key(local_version)


def format_git_update_message(update_branch: str, local_changes_saved: bool, local_branch: str = '') -> str:
    """Return the user-facing git safety note for the update dialog.

    >>> print(format_git_update_message('userspace_update', True, 'dev'))
    Local git changes on branch "dev" were saved before updating.
    The update was applied on branch: userspace_update
    To restore your local changes, run:
    git switch dev
    git stash pop
    """

    lines = [
        f'The update was applied on branch: {update_branch}',
    ]
    if local_changes_saved:
        if local_branch:
            lines.insert(0, f'Local git changes on branch "{local_branch}" were saved before updating.')
        else:
            lines.insert(0, 'Local git changes were saved before updating.')
        lines.extend([
            'To restore your local changes, run:',
            f'git switch {local_branch or update_branch}',
            'git stash pop',
        ])
    else:
        lines.insert(0, 'A git repository was detected.')
    return '\n'.join(lines)


def github_web_url(remote_url: str) -> str:
    """Return the GitHub web URL of a git remote, or '' for other hosts.

    >>> github_web_url('https://github.com/user/BallonsTranslator.git')
    'https://github.com/user/BallonsTranslator'
    >>> github_web_url('git@github.com:user/BallonsTranslator.git')
    'https://github.com/user/BallonsTranslator'
    >>> github_web_url('https://gitlab.com/user/repo.git')
    ''
    """

    url = remote_url.strip()
    for prefix in ('https://github.com/', 'http://github.com/', 'git@github.com:', 'ssh://git@github.com/'):
        if url.startswith(prefix):
            path = url[len(prefix):]
            if path.endswith('.git'):
                path = path[:-len('.git')]
            path = path.strip('/')
            return f'https://github.com/{path}' if path else ''
    return ''


def release_info_from_api_payload(payload: dict) -> ReleaseInfo:
    """Build release metadata from the GitHub release API response.

    >>> info = release_info_from_api_payload({'tag_name': 'v1.4.1', 'html_url': 'u', 'zipball_url': 'z', 'body': 'notes'})
    >>> (info.version, info.zip_url, info.body)
    ('1.4.1', 'z', 'notes')
    """

    if not isinstance(payload, dict):
        raise RuntimeError('GitHub release response was not a JSON object.')

    tag_name = payload.get('tag_name') or ''
    zip_url = payload.get('zipball_url') or ''
    html_url = payload.get('html_url') or RELEASES_URL
    if not tag_name or not zip_url:
        raise RuntimeError('GitHub release response did not include a tag or source zip URL.')
    return ReleaseInfo(
        tag_name=tag_name,
        version=normalize_version_tag(tag_name),
        html_url=html_url,
        zip_url=zip_url,
        name=payload.get('name') or tag_name,
        body=payload.get('body') or '',
        published_at=payload.get('published_at') or '',
    )


class BallonsTranslatorUpdater:
    """Check for updates and install them.

    Without ``git_remote`` this checks the official GitHub releases and
    replaces the managed source paths with the release zip. With
    ``git_remote`` and ``git_branch``, a git checkout instead follows that
    branch: every pushed commit counts as an update, and installing it is a
    fast-forward merge, so local work is never overwritten. Installs that are
    not git checkouts, or have no git executable, keep the release flow.

    >>> updater = BallonsTranslatorUpdater(program_path='/tmp/app', cache_dir='/tmp/cache')
    >>> updater.program_path.name
    'app'
    >>> updater.uses_git_branch()
    False
    """

    def __init__(
        self,
        program_path: str = None,
        cache_dir: str = None,
        progress_callback: Optional[Callable[[dict], None]] = None,
        git_remote: str = '',
        git_branch: str = '',
    ) -> None:
        self.program_path = Path(program_path or shared.PROGRAM_PATH).resolve()
        self.cache_dir = Path(cache_dir or shared.cache_dir).resolve()
        self.progress_callback = progress_callback
        self.git_remote = git_remote
        self.git_branch = git_branch

    def uses_git_branch(self) -> bool:
        return (
            bool(self.git_remote and self.git_branch)
            and (self.program_path / '.git').exists()
            and shutil.which('git') is not None
        )

    def check_and_update(self) -> UpdateResult:
        result = self.check_latest_release()
        if result.status != 'available' or result.release_info is None:
            return result

        return self.apply_update(result.release_info, result.current_version)

    def check_latest_release(self) -> UpdateResult:
        """Check for a newer release without modifying local files.

        >>> updater = BallonsTranslatorUpdater(program_path='/tmp/app', cache_dir='/tmp/cache')
        >>> isinstance(updater.program_path, Path)
        True
        """

        if self.uses_git_branch():
            return self.check_git_branch()
        return self._result_for_release(self.query_latest_release())

    def check_git_branch(self) -> UpdateResult:
        """Fetch the tracked branch and report commits the checkout lacks.

        Raises when the checkout has commits the branch does not, because a
        fast-forward is then impossible and merging needs a person.
        """

        ref = f'{self.git_remote}/{self.git_branch}'
        self._notify('query_release', 5, ref)
        # An explicit refspec updates the remote-tracking ref even when the
        # remote's configured fetch refspec does not cover this branch.
        self._git([
            'fetch', '--quiet', self.git_remote,
            f'+refs/heads/{self.git_branch}:refs/remotes/{ref}',
        ])
        head = self._git(['rev-parse', 'HEAD']).stdout.strip()
        target = self._git(['rev-parse', f'refs/remotes/{ref}']).stdout.strip()
        version = get_current_version(str(self.program_path))
        current_label = f'{version} ({head[:7]})'
        latest_label = f'{ref} ({target[:7]})'
        self._notify('compare_versions', 15, f'{current_label} -> {latest_label}')

        behind = int(self._git(['rev-list', '--count', f'HEAD..{target}']).stdout.strip() or 0)
        ahead = int(self._git(['rev-list', '--count', f'{target}..HEAD']).stdout.strip() or 0)
        remote_url = self._git(['remote', 'get-url', self.git_remote], check=False).stdout.strip()
        web_url = github_web_url(remote_url)
        if behind == 0:
            return UpdateResult(
                status='up_to_date',
                current_version=current_label,
                latest_version=latest_label,
                release_url=f'{web_url}/tree/{self.git_branch}' if web_url else '',
            )
        if ahead:
            raise RuntimeError(
                f'This copy has {ahead} commit(s) that {ref} does not have, '
                f'and {ref} has {behind} new commit(s). Push or merge them with git, '
                'then check for updates again.'
            )

        log = self._git([
            'log', f'--max-count={GIT_UPDATE_NOTES_LIMIT}',
            '--format=- %s (%h, %an, %ad)', '--date=short', f'HEAD..{target}',
        ]).stdout.strip()
        if behind > GIT_UPDATE_NOTES_LIMIT:
            log += f'\n- ... {behind - GIT_UPDATE_NOTES_LIMIT} more'
        published_at = self._git(['log', '-1', '--format=%cI', target]).stdout.strip()
        release_info = ReleaseInfo(
            tag_name=target[:7],
            version=latest_label,
            html_url=f'{web_url}/compare/{head[:12]}...{target[:12]}' if web_url else '',
            zip_url='',
            name=f'{behind} new commit(s) on {ref}',
            body=log,
            published_at=published_at,
            git_commit=target,
        )
        LOGGER.info(f'BallonsTranslator update available: {current_label} -> {latest_label}')
        return UpdateResult(
            status='available',
            current_version=current_label,
            latest_version=latest_label,
            release_url=release_info.html_url,
            release_info=release_info,
        )

    def apply_git_update(self, release_info: ReleaseInfo, current_version: str) -> UpdateResult:
        """Fast-forward the checkout to the commit found by ``check_git_branch``."""

        self._notify('git_safety', 30, 'Checking local changes')
        changed = self._git(['status', '--porcelain', '--untracked-files=no']).stdout.strip()
        if changed:
            raise RuntimeError(
                'These files have changes that are not committed:\n'
                f'{changed}\n'
                'Commit or discard them with git, then update again.'
            )
        self._notify('git_merge', 70, release_info.version)
        self._git(['merge', '--ff-only', release_info.git_commit])
        self._notify('done', 100, release_info.version)
        return UpdateResult(
            status='updated',
            current_version=current_version,
            latest_version=release_info.version,
            release_url=release_info.html_url,
            release_info=release_info,
        )

    def preview_cached_release(self) -> UpdateResult:
        """Return cached release information without contacting GitHub.

        Equal or older cached releases use the ``preview`` status so the UI
        can display their notes without offering an unsafe update action.
        """

        result = self._result_for_release(self.query_cached_release())
        if result.status == 'up_to_date':
            result.status = 'preview'
        return result

    def _result_for_release(self, release_info: ReleaseInfo) -> UpdateResult:
        current_version = get_current_version(str(self.program_path))
        self._notify('compare_versions', 15, f'{current_version} -> {release_info.version}')
        if not is_remote_newer(current_version, release_info.version):
            return UpdateResult(
                status='up_to_date',
                current_version=current_version,
                latest_version=release_info.version,
                release_url=release_info.html_url,
                release_info=release_info,
            )

        LOGGER.info(f'BallonsTranslator update available: {current_version} -> {release_info.version}')
        return UpdateResult(
            status='available',
            current_version=current_version,
            latest_version=release_info.version,
            release_url=release_info.html_url,
            release_info=release_info,
        )

    def apply_update(self, release_info: ReleaseInfo, current_version: str = None) -> UpdateResult:
        current_version = current_version or get_current_version(str(self.program_path))
        if release_info.git_commit:
            return self.apply_git_update(release_info, current_version)
        self.backup_source()
        zip_path = self.download_source_zip(release_info)
        self.prepare_git_worktree(release_info.version)
        self.install_source_zip(zip_path)
        self._notify('done', 100, release_info.version)
        return UpdateResult(
            status='updated',
            current_version=current_version,
            latest_version=release_info.version,
            release_url=release_info.html_url,
            zip_path=str(zip_path),
            release_info=release_info,
        )

    def query_latest_release(self) -> ReleaseInfo:
        from .download_util import create_download_ssl_context

        self._notify('query_release', 5, RELEASES_URL)
        request = Request(
            LATEST_RELEASE_API_URL,
            headers={
                'Accept': 'application/vnd.github+json',
                'User-Agent': 'BallonsTranslator-Updater',
            },
        )
        try:
            with urlopen(request, timeout=20, context=create_download_ssl_context()) as response:
                payload = json.loads(response.read().decode('utf8'))
        except (OSError, URLError, json.JSONDecodeError) as e:
            raise RuntimeError(f'Failed to query GitHub releases at {RELEASES_URL}: {e}') from e
        release_info = release_info_from_api_payload(payload)
        self._cache_release_response(payload)
        return release_info

    def query_cached_release(self) -> ReleaseInfo:
        """Load release metadata without contacting GitHub.

        This boundary powers ``--show_release_info`` while leaving the normal
        update-check query path unchanged.
        """

        self._notify('load_cached_release', 5, str(self.release_response_cache_path))
        return release_info_from_api_payload(self._read_cached_release_response())

    @property
    def release_response_cache_path(self) -> Path:
        return self.cache_dir / RELEASE_RESPONSE_CACHE_FILENAME

    def _read_cached_release_response(self) -> dict:
        cache_path = self.release_response_cache_path
        try:
            with cache_path.open('r', encoding='utf8') as f:
                payload = json.load(f)
            if not isinstance(payload, dict):
                raise ValueError('cached release response is not a JSON object')
            return payload
        except (OSError, ValueError) as e:
            raise RuntimeError(
                f'Failed to load cached GitHub release response at {cache_path}. '
                'Run a normal update check once to create it.'
            ) from e

    def _cache_release_response(self, payload: dict) -> None:
        cache_path = self.release_response_cache_path
        temp_path = cache_path.with_suffix(cache_path.suffix + '.tmp')
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            with temp_path.open('w', encoding='utf8') as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
                f.write('\n')
            os.replace(temp_path, cache_path)
        except OSError as e:
            LOGGER.warning(f'Failed to cache GitHub release response at {cache_path}: {e}')
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def download_source_zip(self, release_info: ReleaseInfo) -> Path:
        from .download_util import download_url_to_file

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        zip_path = self.cache_dir / f'BallonsTranslator_{release_info.version}_source.zip'
        self._notify('download_start', 20, zip_path.name)
        download_url_to_file(
            release_info.zip_url,
            str(zip_path),
            progress_callback=self._on_download_progress,
        )
        return zip_path

    def backup_source(self) -> Path:
        """Replace the snapshot of every updater-managed installed path.

        >>> updater = BallonsTranslatorUpdater(program_path='/tmp/app', cache_dir='/tmp/cache')
        >>> (updater.cache_dir / 'last_version').name
        'last_version'
        """

        backup_path = self.cache_dir / 'last_version'
        staging_path = self.cache_dir / '.last_version_tmp'
        for path in (backup_path, staging_path):
            if path.is_symlink() or path.is_file():
                path.unlink()
            elif path.exists():
                shutil.rmtree(path)
        staging_path.mkdir(parents=True)

        try:
            for dirname in SOURCE_UPDATE_DIRS:
                source_path = self.program_path / dirname
                if not source_path.exists():
                    continue
                if not source_path.is_dir():
                    raise RuntimeError(f'Cannot back up non-directory source path: {source_path}')
                target_path = staging_path / dirname
                target_path.parent.mkdir(parents=True, exist_ok=True)
                self._notify('backup_source', 10, dirname)
                shutil.copytree(source_path, target_path)

            for filename in SOURCE_UPDATE_FILES:
                source_path = self.program_path / filename
                if not source_path.exists():
                    continue
                if not source_path.is_file():
                    raise RuntimeError(f'Cannot back up non-file source path: {source_path}')
                target_path = staging_path / filename
                target_path.parent.mkdir(parents=True, exist_ok=True)
                self._notify('backup_source', 10, filename)
                shutil.copy2(source_path, target_path)
            # Also backup user-owned config directory to ensure user settings are preserved
            user_config_dir = self.program_path / 'config'
            if user_config_dir.exists() and user_config_dir.is_dir():
                backup_config_dir = staging_path / 'config'
                backup_config_dir.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(user_config_dir, backup_config_dir, dirs_exist_ok=True)

            staging_path.rename(backup_path)
        except Exception:
            shutil.rmtree(staging_path, ignore_errors=True)
            raise
        return backup_path

    def prepare_git_worktree(self, latest_version: str) -> str:
        git_dir = self.program_path / '.git'
        if not git_dir.exists() or shutil.which('git') is None:
            return ''

        local_branch = self._git(['branch', '--show-current'], check=False).stdout.strip()
        status = self._git(['status', '--porcelain']).stdout.strip()
        local_changes_saved = False
        if status:
            self._notify('git_safety', 70, 'Saving local git changes')
            self._git(['add', '-A'])
            stash_message = f'BallonsTranslator updater local changes before {latest_version}'
            stash = self._git(['stash', 'push', '-u', '-m', stash_message]).stdout.strip()
            local_changes_saved = True
            LOGGER.info(stash or f'Local changes saved to git stash: {stash_message}')

        branch_exists = self._git(['rev-parse', '--verify', UPDATE_BRANCH], check=False).returncode == 0
        if branch_exists:
            self._git(['switch', UPDATE_BRANCH])
        else:
            self._git(['switch', '-c', UPDATE_BRANCH])
        message = format_git_update_message(UPDATE_BRANCH, local_changes_saved, local_branch)
        LOGGER.info(message)
        return message

    def install_source_zip(self, zip_path: Path) -> None:
        self._notify('extract_source', 80, zip_path.name)
        extract_root = self.cache_dir / f'{zip_path.stem}_extracted'
        if extract_root.exists():
            shutil.rmtree(extract_root)
        extract_root.mkdir(parents=True)
        with zipfile.ZipFile(zip_path) as archive:
            self._safe_extract(archive, extract_root)

        release_root = self._find_release_root(extract_root)
        self._notify('replace_source', 90, ', '.join(SOURCE_UPDATE_DIRS + SOURCE_UPDATE_FILES))
        for dirname in SOURCE_UPDATE_DIRS:
            self._replace_directory(release_root / dirname, self.program_path / dirname)
        for filename in SOURCE_UPDATE_FILES:
            self._replace_file(release_root / filename, self.program_path / filename)
        try:
            self._cleanup_downloaded_source(zip_path, extract_root)
        except Exception as e:
            LOGGER.warning(f'Failed to clean up downloaded update source: {e}')

    def _notify(self, event: str, progress: int, message: str = '') -> None:
        LOGGER.info(f'Updater: {event} {message}')
        if self.progress_callback is not None:
            self.progress_callback({
                'event': event,
                'progress': progress,
                'message': message,
            })

    def _on_download_progress(self, payload: dict) -> None:
        event = payload.get('event')
        if event == 'file_progress':
            total = payload.get('total')
            downloaded = payload.get('downloaded') or 0
            progress = 35
            if total:
                progress = max(20, min(60, int(downloaded / total * 40) + 20))
            self._notify('download_progress', progress, os.path.basename(payload.get('path', '')))
        elif event == 'file_done':
            self._notify('download_done', 60, os.path.basename(payload.get('path', '')))

    def _git(self, args, check: bool = True) -> subprocess.CompletedProcess:
        # Runs on the update worker thread: never wait on a credential prompt
        # nobody can see, and never let a stalled fetch hold the thread.
        env = dict(os.environ, GIT_TERMINAL_PROMPT='0')
        try:
            result = subprocess.run(
                ['git', *args],
                cwd=str(self.program_path),
                text=True,
                encoding='utf8',
                errors='replace',
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                env=env,
                timeout=GIT_COMMAND_TIMEOUT,
            )
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(f'git {" ".join(args)} took longer than {GIT_COMMAND_TIMEOUT} seconds.') from e
        if check and result.returncode != 0:
            raise RuntimeError(f'git {" ".join(args)} failed: {result.stderr.strip()}')
        return result

    def _safe_extract(self, archive: zipfile.ZipFile, destination: Path) -> None:
        destination = destination.resolve()
        for member in archive.infolist():
            target_path = (destination / member.filename).resolve()
            if destination not in target_path.parents and target_path != destination:
                raise RuntimeError(f'Unsafe path in update archive: {member.filename}')
        archive.extractall(destination)

    def _find_release_root(self, extract_root: Path) -> Path:
        for candidate in extract_root.iterdir():
            if candidate.is_dir() and (candidate / 'ballontranslator').is_dir():
                return candidate
        raise RuntimeError('Downloaded source archive does not contain a ballontranslator source directory.')

    def _cleanup_downloaded_source(self, zip_path: Path, extract_root: Path) -> None:
        for path in (zip_path, extract_root):
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()

    def _replace_directory(self, source: Path, target: Path) -> None:
        if not source.exists():
            config_dir = self.program_path / 'config'
            if target == config_dir or config_dir in target.parents:
                LOGGER.info(f'Skipping removal of user-owned config target: {target}')
                return
            LOGGER.info(f'Update archive no longer includes source directory; removing target: {target}')
            if target.is_dir():
                shutil.rmtree(target)
            return
        if not source.is_dir():
            raise RuntimeError(f'Update archive is missing source directory: {source}')
        # Nested update dirs must create their parent without replacing the parent itself.
        target.parent.mkdir(parents=True, exist_ok=True)
        temp_target = target.with_name(f'.{target.name}_update_tmp')
        old_target = target.with_name(f'.{target.name}_old_tmp')
        for path in (temp_target, old_target):
            if path.exists():
                shutil.rmtree(path)
        shutil.copytree(source, temp_target)
        try:
            if target.exists():
                target.rename(old_target)
            temp_target.rename(target)
            if old_target.exists():
                shutil.rmtree(old_target)
        except Exception:
            if target.exists():
                shutil.rmtree(target)
            if old_target.exists():
                old_target.rename(target)
            raise
        finally:
            if temp_target.exists():
                shutil.rmtree(temp_target)

    def _replace_file(self, source: Path, target: Path) -> None:
        config_dir = self.program_path / 'config'
        if target.name.endswith('.json') and (target.parent == config_dir or config_dir in target.parents):
            LOGGER.info(f'Protected user config file from being overwritten during update: {target.name}')
            return
        if not source.is_file():
            raise RuntimeError(f'Update archive is missing source file: {source}')
        temp_target = target.with_name(f'.{target.name}.update_tmp')
        shutil.copy2(source, temp_target)
        os.replace(temp_target, target)
