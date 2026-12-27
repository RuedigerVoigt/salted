#!/usr/bin/python3

"""
Tests for file and folder names that are not valid UTF-8
~~~~~~~~~~~~~~~~~~~~~
Source: https://github.com/RuedigerVoigt/salted
(c) 2026: Released under the Apache License 2.0

Linux allows any byte in a file name. Python represents the invalid ones as
lone surrogates, which SQLite cannot store: one such file used to abort the
whole run. NTFS accepts these names too, so the tests also run on Windows.
"""

import json
import pathlib

import pytest

import salted
from salted.database_io import storable_path

BAD = 'caf\udce9'  # the bytes b'caf\xe9': "café" in Latin-1
SHOWN = 'caf%E9'
BROKEN_LINK = '<a href="gone.html">x</a>'


@pytest.fixture
def site(tmp_path):
    """Return a folder for documents, or skip if BAD is not a legal name."""
    folder = tmp_path / 'site'
    folder.mkdir()
    probe = tmp_path / BAD
    try:
        probe.write_text('x', encoding='utf-8')
    except (OSError, UnicodeError):  # APFS (macOS) accepts valid UTF-8 only
        pytest.skip('file system refuses names that are not valid UTF-8')
    probe.unlink()
    (folder / 'good.html').write_text(
        '<a href="missing.html">x</a>', encoding='utf-8')
    return folder


def _report(tmp_path, searchpath, report_format='json', **settings):
    """Check searchpath without network access and return the report."""
    target = tmp_path / 'report.out'
    checker = salted.Salted()
    checker.quiet = True
    checker.cache_file = tmp_path / 'cache.sqlite3'
    checker.report_format = report_format
    checker.write_to = target
    for name, value in settings.items():
        setattr(checker, name, value)
    checker.check(searchpath)
    text = target.read_text(encoding='utf-8')
    return json.loads(text) if report_format == 'json' else text


def _files(report):
    return {finding['file'] for finding in report['findings']}


class TestStorablePath:

    @pytest.mark.parametrize('path, expected', [
        ('docs/index.html', 'docs/index.html'),
        ('docs/café/日本語 😀.md', 'docs/café/日本語 😀.md'),
        (f'{BAD}.html', f'{SHOWN}.html'),
        ('a\udc80\udcff', 'a%80%FF'),
        ('a\ud800b', 'a%ED%A0%80b'),
    ])
    def test_only_surrogates_are_escaped(self, path, expected):
        assert storable_path(path) == expected
        storable_path(path).encode('utf-8')

    def test_accepts_path_objects(self):
        assert storable_path(pathlib.Path(f'{BAD}.md')) == f'{SHOWN}.md'


class TestRunWithUndecodableNames:

    @pytest.mark.parametrize('suffix, content', [
        ('.html', BROKEN_LINK),
        ('.md', '[a](http://localhost:9/x)'),
        ('.md', '[a](mailto:nobody@example.com)'),
        ('.bib', '@article{k, doi = {not-a-doi}}'),
        ('.bib', '@article{k, doi = {http://dx.doi.org/10.1234/x}}'),
        ('.bib', '@article{k, title = {unclosed'),
    ], ids=['internal', 'web', 'mailto', 'malformed doi', 'outdated doi',
            'parse error'])
    def test_file_is_reported_and_others_are_checked(
            self, tmp_path, site, suffix, content):
        (site / f'{BAD}{suffix}').write_text(content, encoding='utf-8')

        assert _files(_report(tmp_path, site)) == {
            'good.html', f'{SHOWN}{suffix}'}

    def test_unreadable_file(self, tmp_path, site):
        (site / f'{BAD}.html').write_bytes(b' ' * (1024 * 1024 + 1))

        report = _report(tmp_path, site, max_file_size_mb=1)

        assert _files(report) == {'good.html', f'{SHOWN}.html'}

    def test_folder_below_the_checked_folder(self, tmp_path, site):
        (site / BAD).mkdir()
        (site / BAD / 'a.html').write_text(BROKEN_LINK, encoding='utf-8')

        assert _files(_report(tmp_path, site)) == {
            'good.html', f'{SHOWN}/a.html'}

    def test_checked_folder_itself(self, tmp_path, site):
        """Paths stay relative, and searchpath is valid Unicode, too."""
        root = site / BAD
        root.mkdir()
        (root / 'a.html').write_text(BROKEN_LINK, encoding='utf-8')

        report = _report(tmp_path, root)

        assert _files(report) == {'a.html'}
        assert report['searchpath'] == storable_path(root)

    def test_single_file(self, tmp_path, site):
        file = site / f'{BAD}.html'
        file.write_text(BROKEN_LINK, encoding='utf-8')

        assert _files(_report(tmp_path, file)) == {f'{SHOWN}.html'}

    def test_text_report(self, tmp_path, site):
        (site / f'{BAD}.html').write_text(BROKEN_LINK, encoding='utf-8')

        report = _report(tmp_path, site, report_format='text')

        assert f'{SHOWN}.html' in report
        assert 'missing.html' in report
