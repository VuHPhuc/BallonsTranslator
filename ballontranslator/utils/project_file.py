"""Locate a folder's saved project file without importing the project model.

Kept free of heavy imports so the folder library can read project files at
startup; :class:`~ballontranslator.utils.proj_imgtrans.ProjImgTrans` uses the
same rules when it loads a folder.
"""

from __future__ import annotations

import os
import os.path as osp
from typing import List

from ballontranslator.utils.logger import logger as LOGGER

PROJECT_TYPE = 'imgtrans'


def project_name(directory: str, proj_type: str = PROJECT_TYPE) -> str:
    """Return the project name derived from the folder name.

    >>> project_name(osp.join('manga', 'chapter 1'))
    'imgtrans_chapter 1'
    """
    return proj_type + '_' + osp.basename(directory)


def find_project_file(directory: str, proj_type: str = PROJECT_TYPE) -> str:
    """Return the project file to load, or to create, for ``directory``.

    Project files are named after their folder, so renaming a folder used to
    hide its project and open an empty one. When the expected file is
    missing, a ``<type>_*.json`` left by an earlier folder name is used
    instead, newest first. That file is never renamed or moved: saves keep
    writing to it, so nothing in the user's folder changes behind their back.

    >>> find_project_file(osp.join('no_such_dir', 'ch2')) == osp.join('no_such_dir', 'ch2', 'imgtrans_ch2.json')
    True
    """
    expected = osp.join(directory, project_name(directory, proj_type) + '.json')
    if osp.exists(expected):
        return expected

    prefix = proj_type + '_'
    candidates: List[os.DirEntry] = []
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                # Backups and temp saves end in .json.backup / .json.tmp.
                if entry.name.startswith(prefix) and entry.name.endswith('.json') and entry.is_file():
                    candidates.append(entry)
    except OSError:
        return expected
    if not candidates:
        return expected

    renamed = max(candidates, key=lambda entry: entry.stat().st_mtime_ns)
    if len(candidates) > 1:
        LOGGER.warning(
            f'{directory} has no {osp.basename(expected)} but several earlier project files; '
            f'using the newest, {renamed.name}'
        )
    else:
        LOGGER.info(f'Using project file {renamed.name} saved under an earlier folder name')
    return renamed.path
