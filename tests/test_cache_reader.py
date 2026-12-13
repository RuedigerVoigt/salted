#!/usr/bin/python3

"""
Tests for cache_reader module
~~~~~~~~~~~~~~~~~~~~~
Smart, Asynchronous Link Tester with Database backend (SALTED)
Source: https://github.com/RuedigerVoigt/salted
(c) 2020-2025: Released under the Apache License 2.0
"""

import os
import pathlib
import sqlite3
import sys
import tempfile

import pytest

from salted import cache_reader, err, memory_instance


class TestCacheReaderInitialization:
    """Test CacheReader initialization"""

    def test_initialization_without_cache_file(self):
        """Test initialization without cache file"""
        mem_inst = memory_instance.MemoryInstance()
        reader = cache_reader.CacheReader(
            mem_instance=mem_inst,
            dont_check_again_within_hours=24,
            cache_file=None
        )
        assert reader.cache_file_path is None
        mem_inst.tear_down_in_memory_db()

    def test_initialization_with_valid_file_path(self):
        """Test initialization with valid file path"""
        mem_inst = memory_instance.MemoryInstance()
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = pathlib.Path(tmpdir) / "cache.db"
            reader = cache_reader.CacheReader(
                mem_instance=mem_inst,
                dont_check_again_within_hours=24,
                cache_file=cache_file
            )
            assert reader.cache_file_path == cache_file.resolve()
        mem_inst.tear_down_in_memory_db()

    def test_initialization_with_existing_cache_file(self):
        """Test initialization with existing cache file"""
        mem_inst = memory_instance.MemoryInstance()
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = pathlib.Path(tmpdir) / "cache.db"
            cache_file.touch()  # Create the file

            reader = cache_reader.CacheReader(
                mem_instance=mem_inst,
                dont_check_again_within_hours=24,
                cache_file=cache_file
            )
            assert reader.cache_file_path == cache_file.resolve()
        mem_inst.tear_down_in_memory_db()

    def test_initialization_cache_file_parent_not_exists(self):
        """Test initialization when parent directory doesn't exist"""
        mem_inst = memory_instance.MemoryInstance()

        cache_file = pathlib.Path("/nonexistent/directory/cache.db")

        with pytest.raises(err.InvalidSettingError, match="Incorrect path to cache_file"):
            cache_reader.CacheReader(
                mem_instance=mem_inst,
                dont_check_again_within_hours=24,
                cache_file=cache_file
            )
        mem_inst.tear_down_in_memory_db()

    def test_initialization_cache_file_is_directory(self):
        """Test initialization when cache_file is a directory"""
        mem_inst = memory_instance.MemoryInstance()

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = pathlib.Path(tmpdir)

            with pytest.raises(err.InvalidSettingError, match="is a directory"):
                cache_reader.CacheReader(
                    mem_instance=mem_inst,
                    dont_check_again_within_hours=24,
                    cache_file=cache_dir
                )
        mem_inst.tear_down_in_memory_db()


class TestLoadDiskCache:
    """Test loading cache from disk"""

    def test_load_disk_cache_no_file_path(self):
        """Test load_disk_cache when no cache file path is set"""
        mem_inst = memory_instance.MemoryInstance()
        reader = cache_reader.CacheReader(
            mem_instance=mem_inst,
            dont_check_again_within_hours=24,
            cache_file=None
        )
        # Should return early without error
        reader.load_disk_cache()
        mem_inst.tear_down_in_memory_db()

    def test_load_disk_cache_file_does_not_exist(self):
        """Test load_disk_cache when cache file doesn't exist yet"""
        mem_inst = memory_instance.MemoryInstance()

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = pathlib.Path(tmpdir) / "cache.db"

            reader = cache_reader.CacheReader(
                mem_instance=mem_inst,
                dont_check_again_within_hours=24,
                cache_file=cache_file
            )

            # Should handle missing file gracefully
            reader.load_disk_cache()
        mem_inst.tear_down_in_memory_db()

    def test_load_disk_cache_with_valid_urls(self):
        """Test loading valid URLs from cache"""
        mem_inst = memory_instance.MemoryInstance()

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = pathlib.Path(tmpdir) / "cache.db"

            # Create a cache file with valid URLs
            cache_conn = sqlite3.connect(cache_file)
            cache_cursor = cache_conn.cursor()
            cache_cursor.execute('''
                CREATE TABLE validUrls (
                    normalizedUrl text,
                    lastValid integer
                )
            ''')
            cache_cursor.execute('''
                CREATE TABLE validDois (
                    doi text
                )
            ''')
            # Insert a URL with current timestamp (within cache lifetime)
            cache_cursor.execute('''
                INSERT INTO validUrls VALUES (?, strftime('%s', 'now'))
            ''', ['http://example.com'])
            cache_conn.commit()
            cache_conn.close()

            reader = cache_reader.CacheReader(
                mem_instance=mem_inst,
                dont_check_again_within_hours=24,
                cache_file=cache_file
            )
            reader.load_disk_cache()

            # Verify URL was loaded
            mem_inst.cursor.execute('SELECT COUNT(*) FROM validUrls')
            count = mem_inst.cursor.fetchone()[0]
            assert count == 1
        mem_inst.tear_down_in_memory_db()

    def test_load_disk_cache_with_valid_dois(self):
        """Test loading valid DOIs from cache"""
        mem_inst = memory_instance.MemoryInstance()

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = pathlib.Path(tmpdir) / "cache.db"

            # Create a cache file with valid DOIs
            cache_conn = sqlite3.connect(cache_file)
            cache_cursor = cache_conn.cursor()
            cache_cursor.execute('''
                CREATE TABLE validUrls (
                    normalizedUrl text,
                    lastValid integer
                )
            ''')
            cache_cursor.execute('''
                CREATE TABLE validDois (
                    doi text
                )
            ''')
            # Insert a DOI
            cache_cursor.execute('''
                INSERT INTO validDois VALUES (?)
            ''', ['10.1234/test'])
            cache_conn.commit()
            cache_conn.close()

            reader = cache_reader.CacheReader(
                mem_instance=mem_inst,
                dont_check_again_within_hours=24,
                cache_file=cache_file
            )
            reader.load_disk_cache()

            # Verify DOI was loaded
            mem_inst.cursor.execute('SELECT COUNT(*) FROM validDois')
            count = mem_inst.cursor.fetchone()[0]
            assert count == 1
        mem_inst.tear_down_in_memory_db()

    def test_old_cache_with_two_spellings_of_a_doi(self, tmp_path):
        """Caches of older versions kept DOIs as written.

        Loaded in lower case, two spellings of one DOI would become
        duplicates and break the unique index created after loading.
        """
        cache_file = tmp_path / "cache.db"
        cache_conn = sqlite3.connect(cache_file)
        cache_conn.execute(
            'CREATE TABLE validUrls (normalizedUrl text, lastValid integer)')
        cache_conn.execute('CREATE TABLE validDois (doi text)')
        cache_conn.executemany('INSERT INTO validDois VALUES (?)',
                               [('10.1038/NATURE14539',),
                                ('10.1038/nature14539',)])
        cache_conn.commit()
        cache_conn.close()

        mem_inst = memory_instance.MemoryInstance()
        cache_reader.CacheReader(
            mem_instance=mem_inst,
            dont_check_again_within_hours=24,
            cache_file=cache_file).load_disk_cache()
        mem_inst.generate_indices()

        mem_inst.cursor.execute('SELECT doi FROM validDois')
        assert mem_inst.cursor.fetchall() == [('10.1038/nature14539',)]
        mem_inst.tear_down_in_memory_db()

    def test_load_disk_cache_expired_urls(self):
        """Test that expired URLs are not loaded"""
        mem_inst = memory_instance.MemoryInstance()

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = pathlib.Path(tmpdir) / "cache.db"

            # Create a cache file with expired URL
            cache_conn = sqlite3.connect(cache_file)
            cache_cursor = cache_conn.cursor()
            cache_cursor.execute('''
                CREATE TABLE validUrls (
                    normalizedUrl text,
                    lastValid integer
                )
            ''')
            cache_cursor.execute('''
                CREATE TABLE validDois (
                    doi text
                )
            ''')
            # Insert a URL with old timestamp (expired)
            cache_cursor.execute('''
                INSERT INTO validUrls VALUES (?, strftime('%s', 'now') - 100000)
            ''', ['http://expired.com'])
            cache_conn.commit()
            cache_conn.close()

            reader = cache_reader.CacheReader(
                mem_instance=mem_inst,
                dont_check_again_within_hours=24,
                cache_file=cache_file
            )
            reader.load_disk_cache()

            # Verify expired URL was not loaded
            mem_inst.cursor.execute('SELECT COUNT(*) FROM validUrls')
            count = mem_inst.cursor.fetchone()[0]
            assert count == 0
        mem_inst.tear_down_in_memory_db()

class TestForeignFileRefused:
    """An existing file that is no salted cache is never replaced.

    The cache is written at the end of every run. A document, report,
    config file or another program's database named as cache_file by
    mistake would be destroyed.
    """

    @pytest.mark.parametrize('content', [
        b'<html><body>My precious document</body></html>',
        b'SQLite',  # shorter than the header
        b'SQLite format 2\x00 and more',
    ])
    def test_refused_and_left_alone(self, tmp_path, content):
        cache_file = tmp_path / 'doc.html'
        cache_file.write_bytes(content)
        mem_inst = memory_instance.MemoryInstance()
        with pytest.raises(err.InvalidSettingError,
                           match='not an SQLite database'):
            cache_reader.CacheReader(mem_inst, 24, cache_file)
        mem_inst.tear_down_in_memory_db()
        assert cache_file.read_bytes() == content

    def test_empty_file_is_accepted(self, tmp_path):
        """SQLite itself takes an empty file for an empty database."""
        cache_file = tmp_path / 'cache.db'
        cache_file.touch()
        mem_inst = memory_instance.MemoryInstance()
        cache_reader.CacheReader(mem_inst, 24, cache_file)
        mem_inst.tear_down_in_memory_db()

    def test_cache_written_by_salted_is_accepted(self, tmp_path):
        cache_file = tmp_path / 'cache.db'
        mem_inst = memory_instance.MemoryInstance()
        cache_reader.CacheReader(mem_inst, 24, cache_file).overwrite_cache_file()
        cache_reader.CacheReader(mem_inst, 24, cache_file)
        mem_inst.tear_down_in_memory_db()

    def test_other_database_is_refused_and_left_alone(self, tmp_path):
        cache_file = tmp_path / 'other.db'
        conn = sqlite3.connect(cache_file)
        conn.execute('CREATE TABLE invoices (number int, amount real);')
        conn.execute('INSERT INTO invoices VALUES (1, 99.5);')
        conn.commit()
        conn.close()
        content = cache_file.read_bytes()
        mem_inst = memory_instance.MemoryInstance()
        with pytest.raises(err.InvalidSettingError,
                           match='no salted cache'):
            cache_reader.CacheReader(mem_inst, 24, cache_file)
        mem_inst.tear_down_in_memory_db()
        assert cache_file.read_bytes() == content
        assert sorted(p.name for p in tmp_path.iterdir()) == ['other.db']

    def test_table_named_validurls_alone_is_not_enough(self, tmp_path):
        """The columns are checked, not only the table name."""
        cache_file = tmp_path / 'other.db'
        conn = sqlite3.connect(cache_file)
        conn.execute('CREATE TABLE validUrls (address text);')
        conn.close()
        mem_inst = memory_instance.MemoryInstance()
        with pytest.raises(err.InvalidSettingError,
                           match='no salted cache'):
            cache_reader.CacheReader(mem_inst, 24, cache_file)
        mem_inst.tear_down_in_memory_db()

    def test_database_without_tables_is_accepted(self, tmp_path):
        """A database holding no table has nothing to lose."""
        cache_file = tmp_path / 'cache.db'
        conn = sqlite3.connect(cache_file)
        conn.execute('PRAGMA user_version = 7;')
        conn.close()
        assert cache_file.read_bytes().startswith(cache_reader.SQLITE_HEADER)
        mem_inst = memory_instance.MemoryInstance()
        cache_reader.CacheReader(mem_inst, 24, cache_file)
        mem_inst.tear_down_in_memory_db()

    @pytest.mark.parametrize('schema', [
        # 0.5 and 0.6: no validDois yet, plus the tables of the run
        ['CREATE TABLE links (filePath text, url text);',
         'CREATE TABLE validUrls (normalizedUrl text, lastValid integer);'],
        # 0.7 to 1.0.1: a copy of the whole in-memory database
        ['CREATE TABLE queue (url text);',
         'CREATE TABLE errors (url text, error int);',
         'CREATE TABLE validUrls (normalizedUrl text, lastValid integer);',
         'CREATE TABLE validDois (doi text, lastSeen integer);'],
    ], ids=['0.6', '1.0.1'])
    def test_cache_of_an_older_version_is_accepted(self, tmp_path, schema):
        cache_file = tmp_path / 'cache.db'
        conn = sqlite3.connect(cache_file)
        for statement in schema:
            conn.execute(statement)
        conn.execute(
            "INSERT INTO validUrls VALUES ('https://example.com/', "
            "strftime('%s', 'now'));")
        conn.commit()
        conn.close()
        mem_inst = memory_instance.MemoryInstance()
        reader = cache_reader.CacheReader(mem_inst, 24, cache_file)
        reader.load_disk_cache()
        assert mem_inst.cursor.execute(
            'SELECT normalizedUrl FROM validUrls;').fetchall() == [
                ('https://example.com/',)]
        reader.overwrite_cache_file()
        mem_inst.tear_down_in_memory_db()

    def test_damaged_database_is_refused_and_left_alone(self, tmp_path):
        """A damaged cache cannot be told apart from a damaged database."""
        cache_file = tmp_path / 'cache.db'
        content = cache_reader.SQLITE_HEADER + b'\x00garbage'
        cache_file.write_bytes(content)
        mem_inst = memory_instance.MemoryInstance()
        with pytest.raises(err.InvalidSettingError,
                           match='delete the file if it is a damaged'):
            cache_reader.CacheReader(mem_inst, 24, cache_file)
        mem_inst.tear_down_in_memory_db()
        assert cache_file.read_bytes() == content

    def test_name_with_uri_characters(self, tmp_path):
        """The read-only URI encodes characters SQLite would parse."""
        cache_file = tmp_path / 'a #1 %20.db'
        mem_inst = memory_instance.MemoryInstance()
        cache_reader.CacheReader(mem_inst, 24, cache_file).overwrite_cache_file()
        cache_reader.CacheReader(mem_inst, 24, cache_file)
        mem_inst.tear_down_in_memory_db()
        assert sorted(p.name for p in tmp_path.iterdir()) == [cache_file.name]

    def test_unreadable_file_is_refused(self, tmp_path, monkeypatch):
        """A file that cannot be inspected is not replaced blindly."""
        cache_file = tmp_path / 'cache.db'
        cache_file.write_bytes(cache_reader.SQLITE_HEADER)

        def fail(*_args, **_kwargs):
            raise PermissionError('simulated')
        monkeypatch.setattr('builtins.open', fail)
        mem_inst = memory_instance.MemoryInstance()
        with pytest.raises(err.InvalidSettingError, match='Cannot read'):
            cache_reader.CacheReader(mem_inst, 24, cache_file)
        mem_inst.tear_down_in_memory_db()


class TestOverwriteCacheFile:
    """Test overwriting cache file"""

    def test_overwrite_cache_file_creates_new(self):
        """Test overwriting cache file creates new file"""
        mem_inst = memory_instance.MemoryInstance()

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = pathlib.Path(tmpdir) / "cache.db"

            reader = cache_reader.CacheReader(
                mem_instance=mem_inst,
                dont_check_again_within_hours=24,
                cache_file=cache_file
            )

            # Add some data to memory instance
            mem_inst.cursor.execute('''
                INSERT INTO validUrls VALUES (?, strftime('%s', 'now'))
            ''', ['http://example.com'])

            # Overwrite (create) cache file
            reader.overwrite_cache_file()

            # Verify file was created
            assert cache_file.exists()

            # Verify data was written
            conn = sqlite3.connect(cache_file)
            cursor = conn.cursor()
            cursor.execute('SELECT COUNT(*) FROM validUrls')
            count = cursor.fetchone()[0]
            assert count == 1
            conn.close()
        mem_inst.tear_down_in_memory_db()

    def test_overwrite_cache_file_only_persists_cache_tables(self):
        """Only validUrls/validDois reach disk; tables holding local file
        paths and e-mail addresses (queue, mailtoLinks) must not leak."""
        mem_inst = memory_instance.MemoryInstance()

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = pathlib.Path(tmpdir) / "cache.db"

            reader = cache_reader.CacheReader(
                mem_instance=mem_inst,
                dont_check_again_within_hours=24,
                cache_file=cache_file
            )

            # Data that should be persisted:
            mem_inst.cursor.execute(
                "INSERT INTO validUrls VALUES (?, strftime('%s', 'now'))",
                ['http://example.com'])
            mem_inst.cursor.execute(
                "INSERT INTO validDois VALUES (?)", ['10.1000/xyz'])
            # Sensitive data that must NOT be written to disk:
            mem_inst.cursor.execute(
                "INSERT INTO queue (filePath, hostname, url, normalizedUrl, linktext)"
                " VALUES (?, ?, ?, ?, ?)",
                [r'C:\Users\secret\private.md', 'example.com',
                 'http://example.com', 'http://example.com', 'link'])
            mem_inst.cursor.execute(
                "INSERT INTO mailtoLinks VALUES (?, ?, ?, ?)",
                [r'C:\Users\secret\private.md', 'mailto:a@b.com', 'a@b.com', 1])

            reader.overwrite_cache_file()

            conn = sqlite3.connect(cache_file)
            try:
                tables = {row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table';")}
                assert tables == {'validUrls', 'validDois'}
                assert conn.execute(
                    'SELECT normalizedUrl FROM validUrls').fetchone()[0] == \
                    'http://example.com'
                assert conn.execute(
                    'SELECT doi FROM validDois').fetchone()[0] == '10.1000/xyz'
            finally:
                conn.close()
        mem_inst.tear_down_in_memory_db()

    def test_overwrite_cache_file_atomic_on_failure(self, monkeypatch):
        """A failure during the atomic replace must leave the existing cache
        intact and not leave a stray temp file behind."""
        mem_inst = memory_instance.MemoryInstance()

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = pathlib.Path(tmpdir) / "cache.db"

            # Existing cache with known-good content.
            cache_conn = sqlite3.connect(cache_file)
            cache_conn.execute(
                'CREATE TABLE validUrls (normalizedUrl text, lastValid integer);')
            cache_conn.execute(
                "INSERT INTO validUrls VALUES (?, strftime('%s', 'now'))",
                ['http://old.com'])
            cache_conn.commit()
            cache_conn.close()

            reader = cache_reader.CacheReader(
                mem_instance=mem_inst,
                dont_check_again_within_hours=24,
                cache_file=cache_file
            )
            mem_inst.cursor.execute(
                "INSERT INTO validUrls VALUES (?, strftime('%s', 'now'))",
                ['http://new.com'])

            # Force the atomic move to fail after the temp file is built.
            def boom(src, dst):
                raise OSError('simulated disk failure')
            monkeypatch.setattr(cache_reader.os, 'replace', boom)

            with pytest.raises(OSError, match='simulated disk failure'):
                reader.overwrite_cache_file()

            # The previous cache is untouched (still the old URL, not the new).
            conn = sqlite3.connect(cache_file)
            try:
                urls = [row[0] for row in conn.execute(
                    'SELECT normalizedUrl FROM validUrls')]
            finally:
                conn.close()
            assert urls == ['http://old.com']

            # No stray temp file left behind.
            assert [p.name for p in pathlib.Path(tmpdir).iterdir()] == [
                'cache.db']
        mem_inst.tear_down_in_memory_db()

    def test_overwrite_cache_file_keeps_other_tmp_files(self, tmp_path):
        """A file named like the old fixed temporary file is not deleted."""
        mem_inst = memory_instance.MemoryInstance()
        cache_file = tmp_path / 'cache.db'
        sibling = tmp_path / 'cache.db.tmp'
        sibling.write_text('not salted\'s', encoding='utf-8')
        reader = cache_reader.CacheReader(mem_inst, 24, cache_file)
        reader.overwrite_cache_file()
        reader.overwrite_cache_file()
        mem_inst.tear_down_in_memory_db()
        assert sibling.read_text(encoding='utf-8') == 'not salted\'s'
        assert sorted(p.name for p in tmp_path.iterdir()) == [
            'cache.db', 'cache.db.tmp']

    @pytest.mark.skipif(sys.platform == 'win32', reason='POSIX permissions')
    def test_overwrite_cache_file_keeps_permissions(self, tmp_path):
        """An owner-only cache stays owner-only."""
        mem_inst = memory_instance.MemoryInstance()
        cache_file = tmp_path / 'cache.db'
        reader = cache_reader.CacheReader(mem_inst, 24, cache_file)
        reader.overwrite_cache_file()
        os.chmod(cache_file, 0o600)
        reader.overwrite_cache_file()
        mem_inst.tear_down_in_memory_db()
        assert cache_file.stat().st_mode & 0o777 == 0o600

    def test_overwrite_cache_file_replaces_existing(self):
        """Test overwriting existing cache file"""
        mem_inst = memory_instance.MemoryInstance()

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = pathlib.Path(tmpdir) / "cache.db"

            # Create initial cache file
            cache_conn = sqlite3.connect(cache_file)
            cache_cursor = cache_conn.cursor()
            cache_cursor.execute('''
                CREATE TABLE validUrls (
                    normalizedUrl text,
                    lastValid integer
                )
            ''')
            cache_cursor.execute('''
                INSERT INTO validUrls VALUES (?, strftime('%s', 'now'))
            ''', ['http://old.com'])
            cache_conn.commit()
            cache_conn.close()

            reader = cache_reader.CacheReader(
                mem_instance=mem_inst,
                dont_check_again_within_hours=24,
                cache_file=cache_file
            )

            # Add new data to memory instance
            mem_inst.cursor.execute('''
                INSERT INTO validUrls VALUES (?, strftime('%s', 'now'))
            ''', ['http://new.com'])

            # Overwrite cache file
            reader.overwrite_cache_file()

            # Verify file was overwritten
            conn = sqlite3.connect(cache_file)
            cursor = conn.cursor()
            cursor.execute('SELECT normalizedUrl FROM validUrls')
            urls = [row[0] for row in cursor.fetchall()]

            # Should only have new data
            assert 'http://new.com' in urls
            # Old data should be gone (file was replaced)
            # Note: The old data might still be there if it was loaded first
            conn.close()
        mem_inst.tear_down_in_memory_db()


class TestCachingDisabled:
    """Without a cache file, writing the cache is a no-op."""

    def test_overwrite_without_cache_file_writes_nothing(self, tmp_path,
                                                        monkeypatch):
        monkeypatch.chdir(tmp_path)
        mem_inst = memory_instance.MemoryInstance()
        reader = cache_reader.CacheReader(
            mem_instance=mem_inst,
            dont_check_again_within_hours=24,
            cache_file=None)
        reader.overwrite_cache_file()
        assert list(tmp_path.iterdir()) == []
        mem_inst.tear_down_in_memory_db()


class TestUnopenableCacheFile:
    """A cache file that cannot be opened is skipped, not fatal."""

    def test_cache_path_replaced_by_a_folder(self, tmp_path, caplog):
        # Valid when checked at startup, then a folder takes its place:
        # sqlite3.connect fails, so there is no connection to close.
        cache_file = tmp_path / 'cache.sqlite3'
        mem_inst = memory_instance.MemoryInstance()
        reader = cache_reader.CacheReader(
            mem_instance=mem_inst,
            dont_check_again_within_hours=24,
            cache_file=cache_file)
        cache_file.mkdir()
        with caplog.at_level('DEBUG', logger='salted.cache_reader'):
            reader.load_disk_cache()
        assert 'could not read it' in caplog.text
        assert 'Failed closing' not in caplog.text
        mem_inst.get_cursor().execute('SELECT COUNT(*) FROM validUrls')
        assert mem_inst.get_cursor().fetchone() == (0,)
        mem_inst.tear_down_in_memory_db()
