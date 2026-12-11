"""Run pilot tests without INET access on a Linux worker."""
import ctypes
import errno
import os
from pathlib import Path
import socket
import sys


def deny_network():
    seccomp = ctypes.CDLL("libseccomp.so.2")
    seccomp.seccomp_init.argtypes = [ctypes.c_uint32]
    seccomp.seccomp_init.restype = ctypes.c_void_p
    seccomp.seccomp_rule_add.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint,
    ]
    seccomp.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    seccomp.seccomp_load.argtypes = [ctypes.c_void_p]
    seccomp.seccomp_release.argtypes = [ctypes.c_void_p]

    context = seccomp.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    if not context:
        raise RuntimeError("could not initialize seccomp")
    try:
        deny = 0x00050000 | errno.EPERM  # SCMP_ACT_ERRNO(EPERM)
        for name in (b"socket", b"connect", b"io_uring_setup"):
            number = seccomp.seccomp_syscall_resolve_name(name)
            if number < 0 or seccomp.seccomp_rule_add(context, deny, number, 0) != 0:
                raise RuntimeError(f"unable to block {name!r}")
        if seccomp.seccomp_load(context) != 0:
            raise RuntimeError("unable to install network deny rules")
    finally:
        seccomp.seccomp_release(context)
    try:
        connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    except PermissionError as exc:
        if exc.errno != errno.EPERM:
            raise
    else:
        connection.close()
        raise RuntimeError("network denial self-test failed")


def main():
    if os.getenv("GITHUB_ACTIONS") == "true" and (
        os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"
        or os.getenv("REPOSITORY_VISIBILITY") != "public"
    ):
        raise SystemExit("requires a standard GitHub-hosted runner in the public repository")
    os.chdir(Path(__file__).resolve().parents[1])
    deny_network()
    print("Network deny rules installed and verified; no live pilot", flush=True)
    os.execv(sys.executable, [
        sys.executable, "-m", "unittest", "-v",
        "trading_lab.intelligence.pilot002.test_pilot",
        "trading_lab.intelligence.pilot002.test_actions",
        "trading_lab.council.test_validate",
    ])


if __name__ == "__main__":
    main()
