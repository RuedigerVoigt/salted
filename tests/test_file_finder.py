#!/usr/bin/env python3

"""
Tests for file discovery and the exclusion of files and folders
~~~~~~~~~~~~~~~~~~~~~
Smart, Asynchronous Link Tester with Database backend (SALTED)
Source: https://github.com/RuedigerVoigt/salted
(c) 2020-2026: Released under the Apache License 2.0
"""

import os
import pathlib

import pytest

import salted
from salted.file_finder import (
    LINK_OUTSIDE_REASON,
    FileFinder,
    separated_paths_to_set,
)


def build_tree(root: pathlib.Path) -> None:
    """Create a small tree with two nested folders and five files."""
    (root / 'docs').mkdir(parents=True)
    (root / 'docs' / 'drafts').mkdir()
    (root / 'vendor').mkdir()
    (root / 'index.html').write_text('x', encoding='utf-8')
    (root / 'docs' / 'guide.html').write_text('x', encoding='utf-8')
    (root / 'docs' / 'notes.md').write_text('x', encoding='utf-8')
    (root / 'docs' / 'drafts' / 'wip.html').write_text('x', encoding='utf-8')
    (root / 'vendor' / 'bundled.html').write_text('x', encoding='utf-8')


class TestSeparatedPathsToSet:
    """Paths are parsed with backslashes taken literally, not as escapes."""

    def test_none_returns_none(self):
        assert separated_paths_to_set(None) is None

    def test_basic_split_and_trim(self):
        assert separated_paths_to_set(' docs/drafts , build ') == {
            'docs/drafts', 'build'}

    def test_windows_paths_survive(self):
        """The shared parser would read a backslash as an escape character.

        Regression guard: 'C:\\Users\\rv\\docs' must not become
        'C:Usersrvdocs'.
        """
        assert separated_paths_to_set(r'C:\Users\rv\docs, .\build') == {
            r'C:\Users\rv\docs', r'.\build'}

    def test_trailing_backslash_survives(self):
        assert separated_paths_to_set('C:\\docs\\') == {'C:\\docs\\'}

    def test_quoted_path_may_contain_a_comma(self):
        assert separated_paths_to_set(r'"C:\my, folder", other') == {
            r'C:\my, folder', 'other'}

    def test_empty_entries_are_dropped(self):
        assert separated_paths_to_set('docs,,  , build') == {'docs', 'build'}


class TestResolveExclusions:
    """Entries become resolved paths, relative ones against the CWD."""

    def test_empty_input_yields_empty_set(self):
        assert FileFinder.resolve_exclusions(None) == set()
        assert FileFinder.resolve_exclusions(set()) == set()

    def test_absolute_path_is_kept(self, tmp_path):
        target = tmp_path / 'docs'
        target.mkdir()
        assert FileFinder.resolve_exclusions({str(target)}) == {
            target.resolve()}

    def test_relative_path_resolves_against_cwd(self, tmp_path, monkeypatch):
        """Relative means: relative to where salted was called from."""
        (tmp_path / 'docs').mkdir()
        monkeypatch.chdir(tmp_path)

        assert FileFinder.resolve_exclusions({'docs'}) == {
            (tmp_path / 'docs').resolve()}

    def test_relative_path_is_not_resolved_against_the_searchpath(
            self, tmp_path, monkeypatch):
        """A same-named folder below the searchpath must not be hit."""
        called_from = tmp_path / 'called_from'
        called_from.mkdir()
        searchpath = tmp_path / 'searchpath'
        (searchpath / 'docs').mkdir(parents=True)
        monkeypatch.chdir(called_from)

        resolved = FileFinder.resolve_exclusions({'docs'})

        assert (searchpath / 'docs').resolve() not in resolved

    def test_dot_segments_are_normalized(self, tmp_path, monkeypatch):
        (tmp_path / 'docs' / 'drafts').mkdir(parents=True)
        monkeypatch.chdir(tmp_path / 'docs')

        assert FileFinder.resolve_exclusions({'../docs/drafts'}) == {
            (tmp_path / 'docs' / 'drafts').resolve()}

    def test_surrounding_quotes_and_whitespace_are_stripped(self, tmp_path,
                                                            monkeypatch):
        (tmp_path / 'docs').mkdir()
        monkeypatch.chdir(tmp_path)

        assert FileFinder.resolve_exclusions({' "docs" '}) == {
            (tmp_path / 'docs').resolve()}

    def test_blank_entries_are_dropped(self, tmp_path, monkeypatch):
        (tmp_path / 'docs').mkdir()
        monkeypatch.chdir(tmp_path)

        assert FileFinder.resolve_exclusions({'docs', '', '  ', '""'}) == {
            (tmp_path / 'docs').resolve()}

    def test_unresolvable_entry_is_dropped_with_a_warning(self, monkeypatch,
                                                          caplog):
        """A path the operating system refuses must not stop the run."""
        def refuse(self, *args, **kwargs):
            raise OSError('nope')

        monkeypatch.setattr(pathlib.Path, 'resolve', refuse)

        assert FileFinder.resolve_exclusions({'whatever'}) == set()
        assert 'Cannot resolve' in caplog.text

    def test_nonexistent_entry_is_kept_but_warned_about(self, tmp_path,
                                                        monkeypatch, caplog):
        """A typo must not pass silently, but it is not fatal either."""
        monkeypatch.chdir(tmp_path)

        resolved = FileFinder.resolve_exclusions({'typo'})

        assert resolved == {(tmp_path / 'typo').resolve()}
        assert 'does not exist' in caplog.text


class TestIsExcluded:
    """A path is excluded if it is, or lies below, an excluded path."""

    def test_no_exclusions_means_not_excluded(self, tmp_path):
        assert FileFinder.is_excluded(tmp_path / 'a.html', set()) is False
        assert FileFinder.is_excluded(tmp_path / 'a.html', None) is False

    def test_excluded_file_matches_itself(self, tmp_path):
        target = tmp_path / 'a.html'
        assert FileFinder.is_excluded(target, {target}) is True

    def test_file_inside_excluded_folder_matches(self, tmp_path):
        assert FileFinder.is_excluded(
            tmp_path / 'docs' / 'deep' / 'a.html', {tmp_path / 'docs'}) is True

    def test_excluded_folder_matches_itself(self, tmp_path):
        assert FileFinder.is_excluded(
            tmp_path / 'docs', {tmp_path / 'docs'}) is True

    def test_sibling_with_shared_name_prefix_does_not_match(self, tmp_path):
        """'docs-old' must not be swallowed by an exclusion of 'docs'."""
        assert FileFinder.is_excluded(
            tmp_path / 'docs-old' / 'a.html', {tmp_path / 'docs'}) is False


class TestFindFilesWithExclusions:
    """find_files_by_extensions leaves out what the exclusions cover."""

    def test_without_exclusions_everything_is_found(self, tmp_path):
        build_tree(tmp_path)
        found = FileFinder().find_files_by_extensions(tmp_path)
        assert len(found) == 5

    def test_excluded_folder_removes_its_whole_subtree(self, tmp_path):
        build_tree(tmp_path)
        found = FileFinder().find_files_by_extensions(
            tmp_path, exclude={(tmp_path / 'docs').resolve()})

        assert {p.name for p in found} == {'index.html', 'bundled.html'}

    def test_excluded_file_removes_only_that_file(self, tmp_path):
        build_tree(tmp_path)
        found = FileFinder().find_files_by_extensions(
            tmp_path, exclude={(tmp_path / 'docs' / 'notes.md').resolve()})

        assert {p.name for p in found} == {
            'index.html', 'guide.html', 'wip.html', 'bundled.html'}

    def test_several_exclusions_combine(self, tmp_path):
        build_tree(tmp_path)
        found = FileFinder().find_files_by_extensions(
            tmp_path,
            exclude={(tmp_path / 'vendor').resolve(),
                     (tmp_path / 'docs' / 'drafts').resolve()})

        assert {p.name for p in found} == {
            'index.html', 'guide.html', 'notes.md'}

    def test_exclusions_combine_with_the_suffix_filter(self, tmp_path):
        build_tree(tmp_path)
        found = FileFinder().find_files_by_extensions(
            tmp_path,
            suffixes={'.html'},
            exclude={(tmp_path / 'vendor').resolve()})

        assert {p.name for p in found} == {
            'index.html', 'guide.html', 'wip.html'}

    def test_exclusion_outside_the_searchpath_changes_nothing(self, tmp_path):
        build_tree(tmp_path)
        found = FileFinder().find_files_by_extensions(
            tmp_path, exclude={(tmp_path.parent / 'elsewhere').resolve()})

        assert len(found) == 5

    def test_folder_with_a_supported_suffix_is_not_a_file(self, tmp_path):
        # It used to be read as a file and failed as a 'permission error'.
        build_tree(tmp_path)
        (tmp_path / 'archive.html').mkdir()
        (tmp_path / 'archive.html' / 'old.html').write_text(
            'x', encoding='utf-8')

        found = FileFinder().find_files_by_extensions(tmp_path)

        assert len(found) == 6
        assert all(p.is_file() for p in found)
        assert (tmp_path / 'archive.html' / 'old.html').resolve() in found

    def test_broken_symlink_is_still_found(self, tmp_path):
        """It is reported as unreadable later, not silently skipped."""
        link = tmp_path / 'gone.html'
        try:
            link.symlink_to(tmp_path / 'missing.html')
        except OSError:
            pytest.skip('symlinks cannot be created here')

        found = FileFinder().find_files_by_extensions(tmp_path)

        assert [p.name for p in found] == ['missing.html']

    @staticmethod
    def _listed_folders(monkeypatch):
        """Record every folder the walk lists."""
        listed: list[pathlib.Path] = []
        real_scandir = os.scandir

        def scandir(path='.'):
            listed.append(pathlib.Path(path).resolve())
            return real_scandir(path)
        monkeypatch.setattr(os, 'scandir', scandir)
        return listed

    def test_excluded_folder_is_never_entered(self, tmp_path, monkeypatch):
        """Excluding node_modules spares walking everything below it."""
        build_tree(tmp_path)
        deep = tmp_path / 'vendor' / 'a' / 'b'
        deep.mkdir(parents=True)
        (deep / 'x.html').write_text('x', encoding='utf-8')
        listed = self._listed_folders(monkeypatch)

        found = FileFinder().find_files_by_extensions(
            tmp_path, exclude={(tmp_path / 'vendor').resolve()})

        vendor = (tmp_path / 'vendor').resolve()
        assert not [p for p in listed if p.is_relative_to(vendor)]
        assert (tmp_path / 'docs' / 'drafts').resolve() in listed
        assert not [p for p in found if p.is_relative_to(vendor)]

    def test_excluded_searchpath_is_not_walked(self, tmp_path, monkeypatch):
        build_tree(tmp_path)
        listed = self._listed_folders(monkeypatch)
        FileFinder().find_files_by_extensions(
            tmp_path, exclude={tmp_path.resolve()})
        assert listed == [tmp_path.resolve()]

    def test_result_is_sorted(self, tmp_path):
        build_tree(tmp_path)
        found = FileFinder().find_files_by_extensions(tmp_path)
        assert found == sorted(found)

    def test_file_and_symlink_to_it_are_one_file(self, tmp_path):
        """Otherwise each link in it is reported once per name."""
        page = tmp_path / 'page.html'
        page.write_text('x', encoding='utf-8')
        try:
            (tmp_path / 'alias.html').symlink_to(page)
        except OSError:
            pytest.skip('symlinks cannot be created here')

        assert FileFinder().find_files_by_extensions(tmp_path) == [
            page.resolve()]

    @pytest.fixture
    def outside(self, tmp_path, monkeypatch):
        """A folder site/ with a link to a file next to it; returns the link.

        Simulated where symlinks cannot be created (Windows without the
        privilege), so the behavior is tested everywhere.
        """
        (tmp_path / 'private.md').write_text(
            '[x](mailto:secret@example.com)', encoding='utf-8')
        site = tmp_path / 'site'
        (site / 'sub').mkdir(parents=True)
        link = site / 'sub' / 'link.md'
        try:
            link.symlink_to(tmp_path / 'private.md')
        except OSError:
            link.write_text('not the real content', encoding='utf-8')
            real_resolve = pathlib.Path.resolve

            def resolve(path, *args, **kwargs):
                if path.name == 'link.md':
                    path = tmp_path / 'private.md'
                return real_resolve(path, *args, **kwargs)

            monkeypatch.setattr(pathlib.Path, 'resolve', resolve)
        return link

    def test_link_to_a_file_outside_is_left_out(self, tmp_path, outside):
        finder = FileFinder()
        site = tmp_path / 'site'
        assert finder.find_files_by_extensions(site) == []
        assert finder.links_outside == [outside]
        # Nothing is outside if the folder contains both; no stale entries.
        assert finder.find_files_by_extensions(tmp_path) == [
            (tmp_path / 'private.md').resolve()]
        assert finder.links_outside == []

    def test_link_to_a_file_outside_can_be_excluded(self, tmp_path, outside):
        finder = FileFinder()
        assert finder.find_files_by_extensions(
            tmp_path / 'site',
            exclude=finder.resolve_exclusions({str(outside)})) == []
        assert finder.links_outside == []

    @pytest.mark.parametrize('with_other_file', [True, False])
    @pytest.mark.parametrize('report_format', ['text', 'json'])
    def test_link_to_a_file_outside_is_reported(
            self, tmp_path, outside, with_other_file, report_format):
        """Never read, but never passed over in silence either."""
        if with_other_file:
            (tmp_path / 'site' / 'a.md').write_text('x', encoding='utf-8')
        checker = salted.Salted()
        checker.quiet = True
        checker.cache_file = tmp_path / 'cache.sqlite3'
        checker.report_format = report_format
        checker.write_to = tmp_path / 'report.out'
        checker.raise_for_dead_links = True

        with pytest.raises(salted.err.DeadLinksException,
                           match='1 file.s. could not be checked'):
            checker.check(tmp_path / 'site')
        report = checker.write_to.read_text(encoding='utf-8')
        assert 'sub/link.md' in report
        assert LINK_OUTSIDE_REASON in report
        assert 'secret' not in report
        assert 'private.md' not in report

    def test_link_named_directly_is_checked(self, tmp_path, outside):
        """The user chose it, so it is no surprise where it leads."""
        checker = salted.Salted()
        checker.quiet = True
        checker.cache_file = tmp_path / 'cache.sqlite3'
        checker.write_to = tmp_path / 'report.txt'
        checker.check(outside)
        assert 'secret@example.com' in checker.write_to.read_text(
            encoding='utf-8')

    def test_file_that_cannot_be_resolved_is_kept(self, tmp_path, monkeypatch):
        """It is then reported as unreadable instead of ending the run.

        Before Python 3.13 resolve() raises for a symlink to itself.
        """
        (tmp_path / 'loop.md').write_text('x', encoding='utf-8')
        (tmp_path / 'ok.md').write_text('x', encoding='utf-8')
        base = tmp_path.resolve()
        real_resolve = pathlib.Path.resolve

        def resolve(path, *args, **kwargs):
            if path.name == 'loop.md':
                raise RuntimeError('Symlink loop')
            return real_resolve(path, *args, **kwargs)

        monkeypatch.setattr(pathlib.Path, 'resolve', resolve)
        assert FileFinder().find_files_by_extensions(base) == [
            base / 'loop.md', base / 'ok.md']

    def test_symlinked_folder_is_not_followed(self, tmp_path):
        """As with glob('**/*') before: a link to a folder is not entered."""
        build_tree(tmp_path)
        outside = tmp_path.parent / f'{tmp_path.name}-outside'
        outside.mkdir()
        (outside / 'elsewhere.html').write_text('x', encoding='utf-8')
        try:
            (tmp_path / 'linked').symlink_to(outside, target_is_directory=True)
        except OSError:
            pytest.skip('symlinks cannot be created here')

        found = FileFinder().find_files_by_extensions(tmp_path)

        assert len(found) == 5

    def test_symlink_into_an_excluded_folder_is_excluded(self, tmp_path):
        build_tree(tmp_path)
        try:
            (tmp_path / 'alias.html').symlink_to(
                tmp_path / 'vendor' / 'bundled.html')
        except OSError:
            pytest.skip('symlinks cannot be created here')

        found = FileFinder().find_files_by_extensions(
            tmp_path, exclude={(tmp_path / 'vendor').resolve()})

        assert {p.name for p in found} == {
            'index.html', 'guide.html', 'notes.md', 'wip.html'}

    def test_excluding_the_searchpath_itself_leaves_nothing(self, tmp_path):
        build_tree(tmp_path)
        found = FileFinder().find_files_by_extensions(
            tmp_path, exclude={tmp_path.resolve()})

        assert found == []
