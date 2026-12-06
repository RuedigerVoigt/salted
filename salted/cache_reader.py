#!/usr/bin/python3

"""
Read a cache file.
~~~~~~~~~~~~~~~~~~~~~
Source: https://github.com/RuedigerVoigt/salted
(c) 2020-2026 Rüdiger Voigt and contributors
Released under the Apache License 2.0
"""

import logging
import os
import pathlib
import sqlite3

from salted import atomic_file, err, memory_instance

logger = logging.getLogger(__name__)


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
            err.InvalidSettingError: If the path is a directory or if parent
                folders do not exist.
        """

        if cache_file_path.exists() and cache_file_path.is_file():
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
