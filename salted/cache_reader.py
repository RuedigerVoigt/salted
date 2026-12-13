#!/usr/bin/python3

"""
Read a cache file.
~~~~~~~~~~~~~~~~~~~~~
Source: https://github.com/RuedigerVoigt/salted
(c) 2020-2026 Rüdiger Voigt and contributors
Released under the Apache License 2.0
"""

import contextlib
import logging
import os
import pathlib
import sqlite3

from salted import atomic_file, err, memory_instance

logger = logging.getLogger(__name__)

# The first 16 bytes of every SQLite 3 database file.
SQLITE_HEADER = b'SQLite format 3\x00'


class CacheReader:
    """Handle the cache file for storing previously validated URLs.

    Manages loading valid URLs from disk cache and persisting new results
    back to disk to avoid redundant checks.
    """

    def __init__(self,
                 mem_instance: memory_instance.MemoryInstance,
                 dont_check_again_within_hours: int,
                 cache_file: pathlib.Path | str | None = None) -> None:
        """Initialize the cache reader.

        Args:
            mem_instance: In-memory database instance for storing cache data.
            dont_check_again_within_hours: Cache lifetime in hours. URLs validated
                within this period will be skipped.
            cache_file: Path to the cache file on disk. If None, caching is disabled.
        """

        self.cache_file_path: pathlib.Path | None = None

        if not cache_file:
            logger.debug('No path to cache file provided.')
            return

        self.mem_instance = mem_instance
        self.cursor = mem_instance.get_cursor()

        self.dont_check_again_within_hours = dont_check_again_within_hours

        self.cache_file_path = pathlib.Path(cache_file).resolve()
        logger.debug('Absolute path to cache file: %s', self.cache_file_path)
        self.__check_cache_file_path(self.cache_file_path)

    @staticmethod
    def __check_cache_file_path(cache_file_path: pathlib.Path) -> None:
        """Validate the cache file path before linkcheck runs.

        Checks if the given path is valid to fail early if it is not.

        Args:
            cache_file_path: Absolute path to the cache file.

        Raises:
            err.InvalidSettingError: If the path is a directory, if parent
                folders do not exist, or if it names an existing file that is
                no salted cache.
        """

        if cache_file_path.exists() and cache_file_path.is_file():
            CacheReader.__refuse_foreign_file(cache_file_path)
            return

        # Established that the file does not exist, but check if it can
        # exist before returning False.
        if not cache_file_path.parent.is_dir():
            raise err.InvalidSettingError(
                f'Incorrect path to cache_file ({cache_file_path}): '
                'the folder it is in does not exist.')
        if cache_file_path.is_dir():
            raise err.InvalidSettingError(
                f'Parameter cache_file ({cache_file_path}) is a '
                'directory, but must include a file name.')

    @staticmethod
    def __refuse_foreign_file(cache_file_path: pathlib.Path) -> None:
        """Refuse an existing file that cannot be a cache.

        The cache is replaced at the end of every run, so a file named by
        mistake would be destroyed: a document, a report, a config file or
        another program's database. An empty file is accepted, as SQLite
        itself takes it for an empty database. Every other file must be an
        SQLite database that is empty or holds a salted cache (see
        __refuse_foreign_database).

        Args:
            cache_file_path: Absolute path to an existing cache file.

        Raises:
            err.InvalidSettingError: If the file is not empty and is no
                salted cache, or cannot be read.
        """
        try:
            with open(cache_file_path, 'rb') as file:
                header = file.read(len(SQLITE_HEADER))
        except OSError as exc:
            raise err.InvalidSettingError(
                f'Cannot read cache_file ({cache_file_path}) to verify it is '
                f'a salted cache: {exc}') from exc
        if not header:
            return
        if header != SQLITE_HEADER:
            raise err.InvalidSettingError(
                f'Refusing to use {cache_file_path} as cache_file: it is not '
                'an SQLite database, so it is no salted cache, and the cache '
                'written at the end of the run would replace it. Choose '
                'another cache_file.')
        CacheReader.__refuse_foreign_database(cache_file_path)

    @staticmethod
    def __refuse_foreign_database(cache_file_path: pathlib.Path) -> None:
        """Refuse an SQLite database that salted did not write.

        Every salted version since 0.5 wrote a table validUrls with the
        columns normalizedUrl and lastValid. Older caches hold more tables
        (versions up to 1.0.1 copied the whole in-memory database, and
        validDois only exists since 0.7), so other tables are allowed. A
        database without any table holds nothing to lose.

        The file is opened read-only, so the check changes nothing and
        creates no journal. A database whose tables cannot be read is
        refused: a damaged salted cache cannot be told apart from another
        program's damaged database, which may still be recoverable.

        Args:
            cache_file_path: Absolute path to an existing SQLite database.

        Raises:
            err.InvalidSettingError: If the database holds tables but no
                salted cache, or cannot be read.
        """
        refusal = f'Refusing to use {cache_file_path} as cache_file: '
        try:
            with contextlib.closing(sqlite3.connect(
                    f'{cache_file_path.as_uri()}?mode=ro',
                    uri=True)) as connection:
                tables = {row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table';")}
                columns = {row[1] for row in connection.execute(
                    "PRAGMA table_info('validUrls');")}
        except sqlite3.Error as exc:
            raise err.InvalidSettingError(
                f'{refusal}it is an SQLite database whose tables cannot be '
                f'read ({exc}), so it cannot be verified as a salted cache, '
                'and the cache written at the end of the run would replace '
                'it. Choose another cache_file, or delete the file if it is '
                'a damaged salted cache.') from exc
        if not tables or {'normalizedUrl', 'lastValid'} <= columns:
            return
        raise err.InvalidSettingError(
            f'{refusal}it is an SQLite database but no salted cache (it has '
            'no table validUrls with the columns normalizedUrl and '
            'lastValid), and the cache written at the end of the run would '
            'replace it. Choose another cache_file.')

    def load_disk_cache(self) -> None:
        """Load valid URLs from disk cache into in-memory database.

        Opens the cache file (if it exists), reads valid URLs that haven't
        expired based on cache lifetime, and loads them into the in-memory
        SQLite instance.
        """

        if not self.cache_file_path:
            return

        valid_urls = list()
        valid_dois = list()

        disk_cache = None
        try:
            logger.debug('Trying to load disk cache')
            disk_cache = sqlite3.connect(
                self.cache_file_path,
                isolation_level=None  # reenable autocommit
            )
            disk_cache_cursor = disk_cache.cursor()
            disk_cache_cursor.execute('''
                SELECT
                normalizedUrl, lastValid
                FROM validUrls
                WHERE lastValid > (strftime('%s','now') - (? * 3600));''',
                [self.dont_check_again_within_hours])
            valid_urls = disk_cache_cursor.fetchall()

            # Lower case: DOIs are case-insensitive, and caches written by
            # older versions kept the DOI as it was written. DISTINCT, as the
            # unique index on validDois is only created after loading.
            disk_cache_cursor.execute(
                'SELECT DISTINCT lower(doi) FROM validDois;')
            valid_dois = disk_cache_cursor.fetchall()

        except Exception:
            logger.debug('No cache file or could not read it.', exc_info=True)
        finally:
            if disk_cache is not None:
                try:
                    disk_cache.close()
                # Not covered: only a mock can make close() fail, and the
                # handler does nothing a test could observe beyond that.
                except Exception:  # pragma: no cover
                    logger.debug('Failed closing disk cache connection.', exc_info=True)

        if valid_urls:
            self.cursor.executemany('''
                INSERT INTO validUrls
                (normalizedUrl, lastValid)
                VALUES (?, ?);''', valid_urls)

        if valid_dois:
            self.cursor.executemany(
                'INSERT OR IGNORE INTO validDois (doi) VALUES (?);',
                valid_dois)

    def overwrite_cache_file(self) -> None:
        """Persist the cache to disk, overwriting any existing file.

        Writes only ``validUrls`` and ``validDois`` — the two tables that
        load_disk_cache() reads back. The other in-memory tables hold local
        file paths, link text, and e-mail addresses that are never read from
        disk again, so they are deliberately not persisted.

        The new cache is built in a temporary file next to it (see
        atomic_file) and then moved into place with os.replace(). A crash or
        exception mid-write therefore leaves any existing cache file
        untouched rather than destroying it before the replacement is ready.
        """

        if not self.cache_file_path:
            return

        handle, tmp_path = atomic_file.create_temporary_sibling(
            self.cache_file_path)
        # SQLite opens the file itself and takes the empty file for an
        # empty database.
        os.close(handle)
        conn = self.mem_instance.conn
        try:
            conn.execute('ATTACH DATABASE ? AS disk_cache;', [str(tmp_path)])
            try:
                conn.execute('''CREATE TABLE disk_cache.validUrls (
                    normalizedUrl text, lastValid integer);''')
                conn.execute('CREATE TABLE disk_cache.validDois (doi text);')
                conn.execute('''INSERT INTO disk_cache.validUrls
                    SELECT normalizedUrl, lastValid FROM main.validUrls;''')
                conn.execute('''INSERT INTO disk_cache.validDois
                    SELECT doi FROM main.validDois;''')
            finally:
                conn.execute('DETACH DATABASE disk_cache;')
            os.replace(tmp_path, self.cache_file_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
