#!/usr/bin/python3

"""
Tests for input handler functionality
~~~~~~~~~~~~~~~~~~~~~
Source: https://github.com/RuedigerVoigt/salted
(c) 2020-2025: Released under the Apache License 2.0
"""

import pathlib
from typing import ClassVar
from unittest.mock import Mock, mock_open, patch

import pytest

from salted import database_io, memory_instance
from salted.file_finder import FileFinder
from salted.input_handler import InputHandler


class TestUppercaseFileExtensions:
    """Supported files are recognised whatever the case of their suffix.

    Windows and macOS filesystems do not distinguish case, so 'INDEX.HTML'
    is common in the wild. Skipping such files meant their links were never
    checked and never reported - the run just looked clean.
    """

    SAMPLES: ClassVar[dict[str, str]] = {
        'lower.html': '<a href="https://a.example/1">x</a>',
        'UPPER.HTML': '<a href="https://b.example/2">x</a>',
        'Mixed.Html': '<a href="https://c.example/3">x</a>',
        'Notes.MD': '[y](https://d.example/4)',
        'PAPER.TEX': r'\url{https://e.example/5}',
        'refs.BIB': '@article{k, url = {https://f.example/6}, doi = {10.1234/x}}',
    }

    @pytest.mark.parametrize('name', [
        'a.html', 'a.HTML', 'a.Html', 'a.htm', 'a.HTM',
        'a.md', 'a.MD', 'a.tex', 'a.TEX', 'a.bib', 'a.BIB'])
    def test_is_supported_format_ignores_case(self, name):
        assert FileFinder().is_supported_format(pathlib.Path(name)) is True

    def test_find_files_by_extensions_ignores_case(self, tmp_path):
        for name, body in self.SAMPLES.items():
            (tmp_path / name).write_text(body, encoding='utf-8')

        found = FileFinder().find_files_by_extensions(tmp_path)

        assert {p.name for p in found} == set(self.SAMPLES)

    def test_caller_supplied_suffixes_may_be_uppercase(self, tmp_path):
        (tmp_path / 'page.html').write_text('x', encoding='utf-8')

        found = FileFinder().find_files_by_extensions(
            tmp_path, suffixes={'.HTML'})

        assert [p.name for p in found] == ['page.html']

    def test_uppercase_files_are_parsed_not_just_discovered(self, tmp_path):
        """Discovery and extractor dispatch must agree on the suffix.

        The dispatch table is keyed in lowercase, so accepting uppercase
        names during discovery without lowering here would turn a skipped
        file into a RuntimeError.
        """
        for name, body in self.SAMPLES.items():
            (tmp_path / name).write_text(body, encoding='utf-8')

        mem = memory_instance.MemoryInstance()
        db = database_io.DatabaseIO(mem, quiet=True)
        handler = InputHandler(db, quiet=True)
        try:
            handler.scan_files(
                sorted(FileFinder().find_files_by_extensions(tmp_path)))

            queued = {url for (url,) in db.urls_to_check()}
            assert queued == {f'https://{c}.example/{i}'
                              for i, c in enumerate('abcdef', start=1)}
            # The .BIB file must also yield its DOI.
            assert db.count_dois() == 1
        finally:
            mem.tear_down_in_memory_db()


class TestInputHandlerInitialization:
    """Test InputHandler initialization"""

    def test_initialization(self):
        """Test basic initialization"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        assert handler.db == db_mock
        assert handler.cnt is not None
        assert handler.parser is not None


class TestReadFileContent:
    """Test file content reading with various error conditions"""

    def test_read_file_content_success(self):
        """Test successful file reading"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        test_content = "<html><a href='http://example.com'>link</a></html>"

        mock_stat = Mock()
        mock_stat.st_size = 1024
        with patch.object(pathlib.Path, 'stat', return_value=mock_stat):
            with patch('builtins.open', mock_open(read_data=test_content)):
                content = handler.read_file_content(pathlib.Path('test.html'))

        assert content == test_content
        db_mock.log_file_access_error.assert_not_called()

    def test_read_file_content_utf8(self, tmp_path):
        """A valid UTF-8 file is read correctly."""
        f = tmp_path / "test.html"
        f.write_bytes("Héllo Wörld".encode())
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)
        content = handler.read_file_content(f)
        assert content == "Héllo Wörld"
        db_mock.log_file_access_error.assert_not_called()

    def test_read_file_content_latin1_fallback(self, tmp_path):
        """A Latin-1 encoded file is read via fallback without logging an error."""
        f = tmp_path / "test.html"
        f.write_bytes("Héllo Wörld".encode('latin-1'))
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)
        content = handler.read_file_content(f)
        assert content == "Héllo Wörld"
        db_mock.log_file_access_error.assert_not_called()

    def test_read_file_content_file_not_found(self):
        """Test handling FileNotFoundError"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        with patch.object(pathlib.Path, 'stat', side_effect=FileNotFoundError()):
            content = handler.read_file_content(pathlib.Path('missing.html'))

        assert content is None
        db_mock.log_file_access_error.assert_called_once()
        assert 'file not found' in str(db_mock.log_file_access_error.call_args)

    def test_read_file_content_permission_error(self):
        """Test handling PermissionError"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        mock_stat = Mock()
        mock_stat.st_size = 1024
        with patch.object(pathlib.Path, 'stat', return_value=mock_stat):
            with patch('builtins.open', side_effect=PermissionError()):
                content = handler.read_file_content(pathlib.Path('forbidden.html'))

        assert content is None
        db_mock.log_file_access_error.assert_called_once()
        assert 'permission error' in str(db_mock.log_file_access_error.call_args)

    def test_read_file_content_timeout_error(self):
        """Test handling TimeoutError"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        mock_stat = Mock()
        mock_stat.st_size = 1024
        with patch.object(pathlib.Path, 'stat', return_value=mock_stat):
            with patch('builtins.open', side_effect=TimeoutError()):
                content = handler.read_file_content(pathlib.Path('slow.html'))

        assert content is None
        db_mock.log_file_access_error.assert_called_once()
        assert 'system timeout' in str(db_mock.log_file_access_error.call_args)

    def test_read_file_content_blocking_io_error(self):
        """Test handling BlockingIOError"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        mock_stat = Mock()
        mock_stat.st_size = 1024
        with patch.object(pathlib.Path, 'stat', return_value=mock_stat):
            with patch('builtins.open', side_effect=BlockingIOError()):
                content = handler.read_file_content(pathlib.Path('blocked.html'))

        assert content is None
        db_mock.log_file_access_error.assert_called_once()
        assert 'blocking IO' in str(db_mock.log_file_access_error.call_args)

    def test_read_file_content_unexpected_exception(self):
        """Test handling unexpected exceptions"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        mock_stat = Mock()
        mock_stat.st_size = 1024
        with patch.object(pathlib.Path, 'stat', return_value=mock_stat):
            with patch('builtins.open', side_effect=RuntimeError('Unexpected error')):
                content = handler.read_file_content(pathlib.Path('error.html'))

        assert content is None
        db_mock.log_file_access_error.assert_called_once()
        assert 'Unexpected error' in str(db_mock.log_file_access_error.call_args)


class TestHandleFoundUrls:
    """Test URL handling and normalization"""

    def test_handle_found_urls_http_links(self):
        """Test handling of HTTP/HTTPS links"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        url_list = [
            ['https://example.com/page', 'Example'],
            ['http://test.org/path', 'Test']
        ]

        handler.handle_found_urls(pathlib.Path('test.html'), url_list)

        assert handler.cnt['links_found'] == 2
        db_mock.save_found_links.assert_called_once()

        # Check that links were saved with correct format
        saved_links = db_mock.save_found_links.call_args[0][0]
        assert len(saved_links) == 2
        assert saved_links[0][1] == 'example.com'  # hostname
        assert saved_links[0][2] == 'https://example.com/page'  # original URL

    def test_handle_found_urls_with_query_params(self):
        """Test URL normalization with query parameters"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        url_list = [
            ['https://example.com/page?b=2&a=1', 'Link']
        ]

        handler.handle_found_urls(pathlib.Path('test.html'), url_list)

        assert handler.cnt['links_found'] == 1
        saved_links = db_mock.save_found_links.call_args[0][0]
        # The query is requested as written, not sorted
        assert saved_links[0][3] == 'https://example.com/page?b=2&a=1'

    @pytest.mark.parametrize('rest', [
        '/a//b',
        '//a',
        '/web/2020/http://x.example/',
        '/a;p=1//b',
        '/?flag&x=1',
        '/?x=&y=2',
        '/?b=1&a=2',
        '/?a=1&a=1',
        '/?a=1&a=2',
        '/a%2Fb?q=a+b%20c',
        '',
    ])
    def test_path_and_query_are_requested_as_written(self, rest):
        """A server may answer differently to any other spelling."""
        url = f'https://example.com{rest}'
        assert InputHandler._normalize(url) == url

    @pytest.mark.parametrize('url, expected', [
        ('https://example.com/a//b#one', 'https://example.com/a//b'),
        ('HTTPS://Example.COM/A?B=c', 'https://example.com/A?B=c'),
        ('https://example.com:443/a', 'https://example.com/a'),
        ('http://example.com:8080/a//b', 'http://example.com:8080/a//b'),
        ('https://user:pw@example.com/a//b', 'https://example.com/a//b'),
        ('http://[2001:DB8::1]:80/a//b', 'http://[2001:db8::1]/a//b'),
        ('  https://example.com/a//b ', 'https://example.com/a//b'),
    ])
    def test_differences_without_effect_are_normalized(self, url, expected):
        """These still count as one link and are checked once."""
        assert InputHandler._normalize(url) == expected

    @pytest.mark.parametrize('url', [
        'http://:8080/',                  # no host, only a port
        'http://user@/x',                 # no host, only userinfo
        'http:///path',                   # empty authority
        'http://example.com:99999/',      # port out of range
        'https://example.com:notaport/',  # port is not a number
    ])
    def test_handle_found_urls_malformed_url(self, url):
        """A link userprovided cannot normalize must not abort the run.

        It stays in the queue under its own spelling, so the report can name
        its file, and is logged as malformed instead of being requested.
        """
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        handler.handle_found_urls(pathlib.Path('test.md'), [[url, 'Broken']])

        assert handler.cnt['links_found'] == 1
        assert handler.cnt['malformed_urls'] == 1
        db_mock.log_malformed_url.assert_called_once_with(url)
        saved = db_mock.save_found_links.call_args[0][0]
        assert saved[0][2] == url  # as written
        assert saved[0][3] == url  # used as its normalized form

    def test_handle_found_urls_malformed_url_does_not_affect_others(self):
        """Valid links in the same file are still normalized and queued."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        handler.handle_found_urls(pathlib.Path('test.md'), [
            ['http://:8080/', 'Broken'],
            ['https://Example.com:443/page', 'Fine'],
        ])

        assert handler.cnt['links_found'] == 2
        assert handler.cnt['malformed_urls'] == 1
        db_mock.log_malformed_url.assert_called_once_with('http://:8080/')
        saved = db_mock.save_found_links.call_args[0][0]
        assert saved[1][3] == 'https://example.com/page'

    def test_handle_found_urls_mailto_links(self):
        """Test handling of mailto links (currently just logged)"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        url_list = [
            ['mailto:test@example.com', 'Email']
        ]

        handler.handle_found_urls(pathlib.Path('test.html'), url_list)

        # Mailto links are not yet implemented, so no links should be found
        assert handler.cnt['links_found'] == 0
        db_mock.save_found_links.assert_not_called()

    def test_handle_found_urls_unsupported_scheme(self):
        """Test handling of unsupported URL schemes"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        url_list = [
            ['ftp://example.com/file', 'FTP Link'],
            ['file:///local/path', 'Local File']
        ]

        handler.handle_found_urls(pathlib.Path('test.html'), url_list)

        assert handler.cnt['unsupported_scheme'] == 2
        assert handler.cnt['links_found'] == 0
        db_mock.save_found_links.assert_not_called()

    def test_handle_found_urls_empty_list(self):
        """Test handling empty URL list"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        handler.handle_found_urls(pathlib.Path('test.html'), [])

        db_mock.save_found_links.assert_not_called()

    @pytest.mark.parametrize('url', [
        'HTTP://example.com/page',
        'HTTPS://example.com/page',
        'HtTpS://example.com/page',
        'Http://example.com/page',
    ])
    def test_url_schemes_are_case_insensitive(self, url):
        """RFC 3986 defines schemes as case-insensitive.

        These used to be counted as an unsupported scheme and were never
        checked - a link silently omitted from the report.
        """
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        handler.handle_found_urls(pathlib.Path('test.html'), [[url, 'Link']])

        assert handler.cnt['links_found'] == 1
        assert handler.cnt['unsupported_scheme'] == 0
        db_mock.save_found_links.assert_called_once()

    def test_mailto_scheme_is_case_insensitive(self):
        """An uppercase MAILTO: is still a mailto link."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        handler.handle_found_urls(
            pathlib.Path('test.html'), [['MAILTO:me@example.com', 'Mail']])

        db_mock.save_mailto_links.assert_called_once()
        saved = db_mock.save_mailto_links.call_args[0][0]
        assert saved[0][2] == 'me@example.com'
        assert handler.cnt['unsupported_scheme'] == 0

    @pytest.mark.parametrize('url', [
        'httpfoo://example.com/x',
        'httpsx://example.com/x',
        'nothttp://example.com/x',
    ])
    def test_scheme_lookalikes_are_not_checked(self, url):
        """Matching the scheme exactly keeps look-alikes out of the queue.

        A startswith('http') test let 'httpfoo://' through.
        """
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        handler.handle_found_urls(pathlib.Path('test.html'), [[url, 'Link']])

        assert handler.cnt['links_found'] == 0
        assert handler.cnt['unsupported_scheme'] == 1
        db_mock.save_found_links.assert_not_called()

    @pytest.mark.parametrize('url', [
        'http://[oops/', 'HTTPS://[::1', ' http://[broken'])
    def test_unparsable_http_url_is_queued_as_malformed(self, url):
        """An http(s) link urlparse rejects is reported, not dropped.

        It must neither abort the scan nor vanish: a dropped link lets a
        broken document pass --raise_for_dead_links.
        """
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        handler.handle_found_urls(
            pathlib.Path('test.html'),
            [[url, 'broken'], ['https://ok.example/', 'fine']])

        assert handler.cnt['links_found'] == 2
        assert handler.cnt['malformed_urls'] == 1
        assert handler.cnt['unsupported_scheme'] == 0
        db_mock.log_malformed_url.assert_called_once_with(url)
        rows = db_mock.save_found_links.call_args.args[0]
        assert rows[0] == ['test.html', None, url, url, 'broken']

    def test_unparsable_other_url_is_counted_as_unsupported(self):
        """Only http(s) links are checked; others stay unsupported."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        handler.handle_found_urls(
            pathlib.Path('test.html'), [['ftp://[oops/', 'broken']])

        assert handler.cnt['links_found'] == 0
        assert handler.cnt['unsupported_scheme'] == 1
        db_mock.log_malformed_url.assert_not_called()


class TestHandleFoundDois:
    """Test DOI handling"""

    def test_handle_found_dois_small_list(self):
        """Test handling small DOI list (less than 50)"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        doi_list = [
            ['10.1234/test1', 'entry1'],
            ['10.1234/test2', 'entry2']
        ]

        handler.handle_found_dois(pathlib.Path('refs.bib'), doi_list)

        # Should save all DOIs in one call for small lists
        db_mock.save_found_dois.assert_called_once()
        saved_dois = db_mock.save_found_dois.call_args[0][0]
        assert len(saved_dois) == 2

    def test_handle_found_dois_large_list(self):
        """Test handling large DOI list (batched processing)"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        # Create a list of 125 DOIs (more than 50)
        doi_list = [[f'10.1234/test{i}', f'entry{i}'] for i in range(125)]

        handler.handle_found_dois(pathlib.Path('refs.bib'), doi_list)

        # Should be called multiple times (batches of 50)
        assert db_mock.save_found_dois.call_count >= 2

    def test_handle_found_dois_empty_list(self):
        """Test handling empty DOI list"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        result = handler.handle_found_dois(pathlib.Path('refs.bib'), [])

        assert result is None
        db_mock.save_found_dois.assert_not_called()

    def test_handle_found_dois_none(self):
        """Test handling None DOI list"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        result = handler.handle_found_dois(pathlib.Path('refs.bib'), None)

        assert result is None
        db_mock.save_found_dois.assert_not_called()

    def test_format_is_checked_while_reading(self):
        """Each DOI is saved with its format verdict; nothing is requested."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        handler.handle_found_dois(pathlib.Path('refs.bib'), [
            ['10.1234/good', 'Key: a, Field: doi'],
            ['10.123/short', 'Key: b, Field: doi'],
            ['https://doi.org/10.1234/linked', 'Key: c, Field: doi'],
        ])

        assert db_mock.save_found_dois.call_args[0][0] == [
            ('refs.bib', '10.1234/good', 'Key: a, Field: doi', 1),
            ('refs.bib', '10.123/short', 'Key: b, Field: doi', 0),
            ('refs.bib', '10.1234/linked', 'Key: c, Field: doi', 1),
        ]
        db_mock.log_outdated_doi_links.assert_called_once_with([])

    def test_outdated_forms_are_recorded(self):
        """A doi: prefix and old link forms get the https://doi.org/ form."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        handler.handle_found_dois(pathlib.Path('refs.bib'), [
            ['doi:10.1234/a', 'A'],
            ['http://dx.doi.org/10.1234/b', 'B'],
            ['doi:nonsense', 'C'],      # malformed: reported as such only
        ])

        db_mock.log_outdated_doi_links.assert_called_once_with([
            ('refs.bib', 'doi:10.1234/a', 'https://doi.org/10.1234/a', 'A'),
            ('refs.bib', 'http://dx.doi.org/10.1234/b',
             'https://doi.org/10.1234/b', 'B'),
        ])


class TestOutdatedDoiLinksInDocuments:
    """Old forms of doi.org links in documents are recorded and checked."""

    def test_outdated_link_is_recorded_and_still_queued(self):
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        handler.handle_found_urls(pathlib.Path('page.html'), [
            ['http://dx.doi.org/10.1234/a', 'old'],
            ['https://doi.org/10.1234/b', 'current'],
            ['https://example.com/', 'other'],
        ])

        queued = [row[2] for row in db_mock.save_found_links.call_args[0][0]]
        assert queued == ['http://dx.doi.org/10.1234/a',
                          'https://doi.org/10.1234/b',
                          'https://example.com/']
        db_mock.log_outdated_doi_links.assert_called_once_with([
            ('page.html', 'http://dx.doi.org/10.1234/a',
             'https://doi.org/10.1234/a', 'old')])


class TestExtractLinksAndDois:
    """Test the per-file suffix dispatch helper."""

    def test_html_dispatches_to_html_extractor(self):
        """.html files route to the HTML extractor and return no DOIs."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        with patch.object(handler.parser, 'extract_links_from_html',
                          return_value=[['http://example.com', 'Link']]) as mock_extract:
            url_list, doi_list = handler._extract_links_and_dois(
                pathlib.Path('test.html'), '<a href="http://example.com">Link</a>')

        mock_extract.assert_called_once_with('<a href="http://example.com">Link</a>')
        assert url_list == [['http://example.com', 'Link']]
        assert doi_list is None

    def test_htm_dispatches_to_html_extractor(self):
        """.htm (legacy extension) routes to the same HTML extractor."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        with patch.object(handler.parser, 'extract_links_from_html',
                          return_value=[]) as mock_extract:
            _url_list, doi_list = handler._extract_links_and_dois(
                pathlib.Path('legacy.htm'), 'content')

        mock_extract.assert_called_once_with('content')
        assert doi_list is None

    def test_markdown_dispatches_to_markdown_extractor(self):
        """.md files route to the Markdown extractor."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        with patch.object(handler.parser, 'extract_links_from_markdown',
                          return_value=[['http://example.com', 'Link']]) as mock_extract:
            url_list, doi_list = handler._extract_links_and_dois(
                pathlib.Path('test.md'), '[Link](http://example.com)')

        mock_extract.assert_called_once()
        assert url_list == [['http://example.com', 'Link']]
        assert doi_list is None

    def test_tex_dispatches_to_tex_extractor(self):
        """.tex files route to the TeX extractor."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        with patch.object(handler.parser, 'extract_links_from_tex',
                          return_value=[['http://example.com', '']]) as mock_extract:
            _url_list, doi_list = handler._extract_links_and_dois(
                pathlib.Path('test.tex'), r'\url{http://example.com}')

        mock_extract.assert_called_once()
        assert doi_list is None

    def test_bib_returns_both_urls_and_dois(self):
        """.bib files return the (url_list, doi_list) tuple from the parser."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        with patch.object(handler.parser, 'extract_links_from_bib',
                          return_value=([['http://example.com', 'test']],
                                        [['10.1234/test', 'test']])) as mock_extract:
            url_list, doi_list = handler._extract_links_and_dois(
                pathlib.Path('refs.bib'), '@article{test, url={http://example.com}}')

        mock_extract.assert_called_once()
        assert url_list == [['http://example.com', 'test']]
        assert doi_list == [['10.1234/test', 'test']]

    def test_bib_parse_error_returns_none_none_and_logs(self):
        """A BibTeX parse failure is logged and yields (None, None)."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        with patch.object(handler.parser, 'extract_links_from_bib',
                          side_effect=Exception('unexpected EOF')):
            url_list, doi_list = handler._extract_links_and_dois(
                pathlib.Path('broken.bib'), 'not valid bibtex @@@')

        assert url_list is None
        assert doi_list is None
        db_mock.log_file_access_error.assert_called_once()
        call_args = str(db_mock.log_file_access_error.call_args)
        assert 'broken.bib' in call_args
        assert 'BibTeX parse error' in call_args

    def test_unknown_extension_raises_runtime_error(self):
        """An unregistered suffix raises RuntimeError (should never happen)."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        with pytest.raises(RuntimeError, match='Invalid extension'):
            handler._extract_links_and_dois(pathlib.Path('test.xyz'), 'content')


class TestScanFiles:
    """Test file scanning functionality"""

    @patch('salted.input_handler.tqdm')
    def test_scan_files_html(self, mock_tqdm):
        """Test scanning HTML files"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        mock_tqdm.return_value = [pathlib.Path('test.html')]

        test_content = '<html><a href="http://example.com">Link</a></html>'

        with patch.object(handler, 'read_file_content', return_value=test_content):
            with patch.object(handler.parser, 'extract_links_from_html') as mock_extract:
                mock_extract.return_value = [['http://example.com', 'Link']]

                handler.scan_files([pathlib.Path('test.html')])

        mock_extract.assert_called_once()
        assert handler.cnt['links_found'] > 0

    @patch('salted.input_handler.tqdm')
    def test_scan_files_markdown(self, mock_tqdm):
        """Test scanning Markdown files"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        mock_tqdm.return_value = [pathlib.Path('test.md')]

        test_content = '[Link](http://example.com)'

        with patch.object(handler, 'read_file_content', return_value=test_content):
            with patch.object(handler.parser, 'extract_links_from_markdown') as mock_extract:
                mock_extract.return_value = [['http://example.com', 'Link']]

                handler.scan_files([pathlib.Path('test.md')])

        mock_extract.assert_called_once()

    @patch('salted.input_handler.tqdm')
    def test_scan_files_tex(self, mock_tqdm):
        """Test scanning TeX files"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        mock_tqdm.return_value = [pathlib.Path('test.tex')]

        test_content = r'\url{http://example.com}'

        with patch.object(handler, 'read_file_content', return_value=test_content):
            with patch.object(handler.parser, 'extract_links_from_tex') as mock_extract:
                mock_extract.return_value = [['http://example.com', '']]

                handler.scan_files([pathlib.Path('test.tex')])

        mock_extract.assert_called_once()

    @patch('salted.input_handler.tqdm')
    def test_scan_files_bib(self, mock_tqdm):
        """Test scanning BibTeX files"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        mock_tqdm.return_value = [pathlib.Path('test.bib')]

        test_content = '@article{test, url={http://example.com}, doi={10.1234/test}}'

        with patch.object(handler, 'read_file_content', return_value=test_content):
            with patch.object(handler.parser, 'extract_links_from_bib') as mock_extract:
                mock_extract.return_value = (
                    [['http://example.com', 'test']],
                    [['10.1234/test', 'test']]
                )

                handler.scan_files([pathlib.Path('test.bib')])

        mock_extract.assert_called_once()

    @patch('salted.input_handler.tqdm')
    def test_scan_files_bib_parse_error_is_logged(self, mock_tqdm):
        """BibTeX parse failure logs a file access error with a clear message."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        mock_tqdm.return_value = [pathlib.Path('broken.bib')]

        with patch.object(handler, 'read_file_content', return_value='not valid bibtex @@@'):
            with patch.object(handler.parser, 'extract_links_from_bib',
                              side_effect=Exception('unexpected EOF')):
                handler.scan_files([pathlib.Path('broken.bib')])

        db_mock.log_file_access_error.assert_called_once()
        call_args = str(db_mock.log_file_access_error.call_args)
        assert 'broken.bib' in call_args
        assert 'BibTeX parse error' in call_args

    @patch('salted.input_handler.tqdm')
    def test_scan_files_bib_parse_error_continues_to_next_file(self, mock_tqdm):
        """Scanning continues to the next file after a BibTeX parse error."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        mock_tqdm.return_value = [
            pathlib.Path('broken.bib'),
            pathlib.Path('good.bib'),
        ]

        good_content = '@article{ok, url={http://example.com}}'

        def fake_read(path):
            return 'bad content' if path.name == 'broken.bib' else good_content

        def fake_parse(content):
            if content == 'bad content':
                raise Exception('unexpected EOF')
            return ([['http://example.com', 'ok']], [])

        with patch.object(handler, 'read_file_content', side_effect=fake_read):
            with patch.object(handler.parser, 'extract_links_from_bib',
                              side_effect=fake_parse):
                handler.scan_files([pathlib.Path('broken.bib'), pathlib.Path('good.bib')])

        db_mock.log_file_access_error.assert_called_once()
        db_mock.save_found_links.assert_called_once()

    @patch('salted.input_handler.tqdm')
    def test_scan_files_unreadable_file(self, mock_tqdm):
        """Test scanning when file cannot be read"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        mock_tqdm.return_value = [pathlib.Path('test.html')]

        with patch.object(handler, 'read_file_content', return_value=None):
            with patch.object(handler.parser, 'extract_links_from_html') as mock_extract:
                handler.scan_files([pathlib.Path('test.html')])

        # Should skip the file and not try to extract links
        mock_extract.assert_not_called()

    def test_scan_files_empty_list(self):
        """Test scanning with empty file list"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        result = handler.scan_files([])

        assert result is None

    @patch('salted.input_handler.tqdm')
    def test_scan_files_invalid_extension(self, mock_tqdm):
        """Test scanning file with invalid extension"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        mock_tqdm.return_value = [pathlib.Path('test.xyz')]

        with patch.object(handler, 'read_file_content', return_value='content'):
            with pytest.raises(RuntimeError, match='Invalid extension'):
                handler.scan_files([pathlib.Path('test.xyz')])

    @patch('salted.input_handler.tqdm')
    def test_scan_files_oversized_file_is_skipped(self, mock_tqdm, tmp_path):
        """scan_files skips files that exceed the size limit."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock, max_file_size_mb=1)

        large_file = tmp_path / "large.html"
        large_file.write_bytes(b'x' * (2 * 1024 * 1024))  # 2 MB > 1 MB limit

        mock_tqdm.return_value = [large_file]
        handler.scan_files([large_file])

        db_mock.log_file_access_error.assert_called_once()
        error_msg = db_mock.log_file_access_error.call_args[0][1]
        assert 'file too large' in error_msg
        db_mock.save_found_links.assert_not_called()

    @patch('salted.input_handler.tqdm')
    def test_scan_files_resets_counter(self, mock_tqdm):
        """Test that link counter is reset on each scan"""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)

        mock_tqdm.return_value = [pathlib.Path('test.html')]

        # Set counter to non-zero value
        handler.cnt['links_found'] = 100

        test_content = '<html><a href="http://example.com">Link</a></html>'

        with patch.object(handler, 'read_file_content', return_value=test_content):
            with patch.object(handler.parser, 'extract_links_from_html') as mock_extract:
                mock_extract.return_value = []  # No links found

                handler.scan_files([pathlib.Path('test.html')])

        # Should be reset to 0 (counter starts fresh for each scan)
        assert handler.cnt['links_found'] == 0


class TestFileSizeLimit:
    """Test configurable file size limit in read_file_content."""

    def test_default_limit_is_20mb(self):
        """Default max_file_size_mb must be 20."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock)
        assert handler.max_file_size_mb == 20

    def test_custom_limit_is_stored(self):
        """A custom max_file_size_mb value is stored correctly."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock, max_file_size_mb=5)
        assert handler.max_file_size_mb == 5

    def test_oversized_file_returns_none_and_logs_error(self):
        """File exceeding the limit returns None and logs a descriptive error."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock, max_file_size_mb=1)

        mock_stat = Mock()
        mock_stat.st_size = 2 * 1024 * 1024  # 2 MB > 1 MB limit

        with patch.object(pathlib.Path, 'stat', return_value=mock_stat):
            content = handler.read_file_content(pathlib.Path('large.html'))

        assert content is None
        db_mock.log_file_access_error.assert_called_once()
        error_msg = db_mock.log_file_access_error.call_args[0][1]
        assert 'file too large' in error_msg
        assert '2.0 MB' in error_msg
        assert 'limit 1 MB' in error_msg

    def test_file_within_limit_is_read(self):
        """File under the size limit is read and returned normally."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock, max_file_size_mb=10)

        mock_stat = Mock()
        mock_stat.st_size = 1024  # 1 KB, well under limit
        test_content = "<html></html>"

        with patch.object(pathlib.Path, 'stat', return_value=mock_stat):
            with patch('builtins.open', mock_open(read_data=test_content)):
                content = handler.read_file_content(pathlib.Path('small.html'))

        assert content == test_content
        db_mock.log_file_access_error.assert_not_called()

    def test_file_at_exact_limit_is_read(self):
        """File exactly at the limit is read (limit is exclusive — > not >=)."""
        db_mock = Mock(spec=database_io.DatabaseIO)
        handler = InputHandler(db_mock, max_file_size_mb=1)

        mock_stat = Mock()
        mock_stat.st_size = 1 * 1024 * 1024  # exactly 1 MB
        test_content = "content"

        with patch.object(pathlib.Path, 'stat', return_value=mock_stat):
            with patch('builtins.open', mock_open(read_data=test_content)):
                content = handler.read_file_content(pathlib.Path('exact.html'))

        assert content == test_content
        db_mock.log_file_access_error.assert_not_called()
