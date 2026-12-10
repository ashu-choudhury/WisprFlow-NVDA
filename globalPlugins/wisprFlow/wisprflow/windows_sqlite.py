"""Read Flow's SQLite dictionary using Windows when NVDA omits Python sqlite3."""

import ctypes
from ctypes import POINTER, byref, c_char_p, c_int, c_void_p


SQLITE_OK = 0
SQLITE_ROW = 100
SQLITE_DONE = 101
SQLITE_OPEN_READONLY = 0x00000001
LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x00000800


def read_dictionary_rows(path, query, timeout):
    sqlite = ctypes.CDLL("winsqlite3.dll", winmode=LOAD_LIBRARY_SEARCH_SYSTEM32)
    sqlite.sqlite3_open_v2.argtypes = [c_char_p, POINTER(c_void_p), c_int, c_char_p]
    sqlite.sqlite3_close.argtypes = [c_void_p]
    sqlite.sqlite3_busy_timeout.argtypes = [c_void_p, c_int]
    sqlite.sqlite3_errmsg.argtypes = [c_void_p]
    sqlite.sqlite3_errmsg.restype = c_char_p
    sqlite.sqlite3_prepare_v2.argtypes = [c_void_p, c_char_p, c_int, POINTER(c_void_p), POINTER(c_char_p)]
    sqlite.sqlite3_finalize.argtypes = [c_void_p]
    sqlite.sqlite3_step.argtypes = [c_void_p]
    sqlite.sqlite3_column_text.argtypes = [c_void_p, c_int]
    sqlite.sqlite3_column_text.restype = c_char_p
    sqlite.sqlite3_column_int.argtypes = [c_void_p, c_int]
    database = c_void_p()
    statement = c_void_p()

    def require_success(result):
        if result != SQLITE_OK:
            detail = sqlite.sqlite3_errmsg(database) if database else None
            raise OSError(detail.decode("utf-8", errors="replace") if detail else f"SQLite error {result}")

    def column_text(index):
        value = sqlite.sqlite3_column_text(statement, index)
        return value.decode("utf-8") if value is not None else None

    try:
        require_success(sqlite.sqlite3_open_v2(str(path.resolve()).encode("utf-8"), byref(database), SQLITE_OPEN_READONLY, None))
        require_success(sqlite.sqlite3_busy_timeout(database, int(timeout * 1000)))
        require_success(sqlite.sqlite3_prepare_v2(database, query.encode("utf-8"), -1, byref(statement), None))
        rows = []
        status = sqlite.sqlite3_step(statement)
        while status == SQLITE_ROW:
            rows.append((column_text(0), column_text(1), sqlite.sqlite3_column_int(statement, 2), sqlite.sqlite3_column_int(statement, 3)))
            status = sqlite.sqlite3_step(statement)
        if status != SQLITE_DONE:
            require_success(status)
        return rows
    finally:
        if statement:
            sqlite.sqlite3_finalize(statement)
        if database:
            sqlite.sqlite3_close(database)
