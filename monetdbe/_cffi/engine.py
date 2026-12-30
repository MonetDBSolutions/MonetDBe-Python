"""
Starting and stopping of the MonetDB engine.

There is one MonetDB engine per process, and it is picky about threads. It has to be stopped by the thread that started
it, and it can only be started again from a thread that is still alive. A connection has to be used and closed by the
thread that opened it.

To make sure of the first two, a single background thread starts the engine for the first connection, keeps a database
handle of its own, and stops the engine after the last connection is closed.
"""
import atexit
import ctypes
import os
import threading
from collections import deque
from collections.abc import Callable
from pathlib import Path
from queue import SimpleQueue
from typing import Any
from weakref import WeakSet

from monetdbe import exceptions
from monetdbe._lowlevel import ffi, lib

open_errors = {-1: "Allocation failed", -2: "Error in DB"}


def open_database(url: str | None, options: Any) -> Any:
    p_database = ffi.new("monetdbe_database *")
    code = lib.monetdbe_open(p_database, ffi.NULL if url is None else ffi.new("char[]", url.encode()), options)
    database = p_database[0]
    if code:
        message = open_errors.get(code, "unknown error")
        if code == -2 and database:
            raw = lib.monetdbe_error(database)
            if raw:
                message = ffi.string(raw).decode(errors='replace').strip()
            lib.monetdbe_close(database)
        raise exceptions.OperationalError(f"Failed to open database: {message} (code {code})")
    return database


def close_database(database: Any) -> None:
    if lib.monetdbe_close(database):
        raise exceptions.OperationalError("Failed to close database")


class _Worker:
    """
    A background thread that executes functions one by one.
    """

    def __init__(self) -> None:
        self._tasks: SimpleQueue = SimpleQueue()
        threading.Thread(target=self._run, name="monetdbe-engine", daemon=True).start()

    def _run(self) -> None:
        while True:
            function, args, reply = self._tasks.get()
            try:
                reply.put((function(*args), None))
            except BaseException as e:
                reply.put((None, e))

    def call(self, function: Callable, *args: Any) -> Any:
        reply: SimpleQueue = SimpleQueue()
        self._tasks.put((function, args, reply))
        result, error = reply.get()
        if error:
            raise error
        return result


class Engine:
    def __init__(self) -> None:
        self._reset()
        self._modules_loaded = False
        if hasattr(os, 'register_at_fork'):
            os.register_at_fork(after_in_child=self._after_fork)

    def _reset(self) -> None:
        # reentrant, since the garbage collector can close a connection at any moment
        self._lock = threading.RLock()
        self._worker: _Worker | None = None
        self._users = 0
        self._url: str | None = None
        self._handle: Any = None
        self._forked = False

    def _after_fork(self) -> None:
        # Threads don't survive a fork, so a running engine is broken in the child process.
        running = self._users > 0
        self._reset()
        self._forked = running

    def _load_modules(self) -> None:
        """
        Make the optional MonetDB modules we ship available. This needs to be done before the engine starts, since
        MonetDB adds the SQL functions of the modules it knows to every database it creates.
        """
        if self._modules_loaded:
            return
        self._modules_loaded = True
        for path in Path(__file__).resolve().parent.parent.glob("*_generator.*"):
            ctypes.CDLL(str(path), mode=ctypes.RTLD_GLOBAL)

    def acquire(self, url: str | None, options: Any) -> None:
        """
        Make sure the engine is running for this database. Every successful call should be followed by a release().
        """
        with self._lock:
            if self._forked:
                raise exceptions.OperationalError(
                    "MonetDBe can't be used in a process that is forked while a connection was open. Close all "
                    "connections before forking, or use the 'spawn' start method of multiprocessing.")
            if self._users and url != self._url:
                raise exceptions.OperationalError(
                    "MonetDBe supports only one active database per process, and "
                    f"{self._url or 'an in-memory database'} is still open. Close all connections to it first.")
            self._users += 1
            if self._handle:
                return
            try:
                self._load_modules()
                if not self._worker:
                    self._worker = _Worker()
                self._handle = self._worker.call(open_database, url, options)
                self._url = url
            except BaseException:
                self._users -= 1
                raise

    def release(self) -> None:
        with self._lock:
            self._users -= 1
            if not self._users and self._handle and self._worker:
                handle, self._handle, self._url = self._handle, None, None
                self._worker.call(close_database, handle)


engine = Engine()


class ThreadGuard:
    """
    The connections of a single thread. This object is destroyed by the thread itself when it ends, which is the last
    opportunity to close these.
    """

    def __init__(self) -> None:
        # We can't use the thread identifier, since these are recycled.
        self.token = object()
        self.connections: WeakSet = WeakSet()
        # Clean up work for this thread, added by other threads that garbage collected our objects.
        self.orphans: deque[Callable[[], None]] = deque()

    def reap(self) -> None:
        while self.orphans:
            try:
                self.orphans.popleft()()
            except exceptions.Error:
                pass  # nobody is interested in this error

    def close_all(self) -> None:
        self.reap()
        for internal in list(self.connections):
            try:
                internal.shutdown()
            except exceptions.Error:
                pass

    def __del__(self) -> None:
        self.close_all()


class ThreadState(threading.local):
    def __init__(self) -> None:
        self.guard = ThreadGuard()


thread_state = ThreadState()


@atexit.register
def _close_all() -> None:
    thread_state.guard.close_all()
