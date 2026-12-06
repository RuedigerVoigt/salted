#!/usr/bin/python3

"""
Tests for the atomic_file module
~~~~~~~~~~~~~~~~~~~~~
Source: https://github.com/RuedigerVoigt/salted
(c) 2020-2026: Released under the Apache License 2.0
"""

import os
import sys

import pytest

from salted import atomic_file

posix_only = pytest.mark.skipif(sys.platform == 'win32',
                                reason='POSIX permissions')


def _create(target):
    handle, temporary = atomic_file.create_temporary_sibling(target)
    os.close(handle)
    return temporary


def _mode(path):
    return path.stat().st_mode & 0o777


def test_new_empty_file_next_to_the_target(tmp_path):
    temporary = _create(tmp_path / 'report.json')
    assert temporary.parent == tmp_path
    assert temporary.name.startswith('.report.json.')
    assert temporary.name.endswith('.tmp')
    assert temporary.read_bytes() == b''
    # The target itself is not created.
    assert sorted(tmp_path.iterdir()) == [temporary]


def test_each_call_gets_its_own_file(tmp_path):
    target = tmp_path / 'cache.sqlite3'
    target.write_text('old')
    assert _create(target) != _create(target)
    assert target.read_text() == 'old'


def test_an_existing_file_is_never_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(atomic_file.secrets, 'token_hex', lambda _: 'same')
    taken = tmp_path / '.report.json.same.tmp'
    taken.write_text('not ours')
    with pytest.raises(FileExistsError):
        atomic_file.create_temporary_sibling(tmp_path / 'report.json')
    assert taken.read_text() == 'not ours'


def test_failed_chmod_leaves_nothing_behind(tmp_path, monkeypatch):
    target = tmp_path / 'report.json'
    target.write_text('old')

    def refuse(*_):
        raise PermissionError('chmod refused')
    monkeypatch.setattr(atomic_file.os, 'chmod', refuse)
    with pytest.raises(PermissionError, match='chmod refused'):
        atomic_file.create_temporary_sibling(target)
    assert sorted(p.name for p in tmp_path.iterdir()) == ['report.json']


@posix_only
def test_new_file_gets_the_usual_permissions(tmp_path):
    umask = os.umask(0)
    os.umask(umask)
    assert _mode(_create(tmp_path / 'report.json')) == 0o666 & ~umask


@posix_only
@pytest.mark.parametrize('mode', [0o600, 0o640, 0o664])
def test_permissions_of_the_target_are_kept(tmp_path, mode):
    target = tmp_path / 'report.json'
    target.write_text('old')
    os.chmod(target, mode)
    assert _mode(_create(target)) == mode


@posix_only
def test_owner_can_write_a_replacement_for_a_read_only_file(tmp_path):
    target = tmp_path / 'cache.sqlite3'
    target.write_text('old')
    os.chmod(target, 0o444)
    assert _mode(_create(target)) == 0o644
