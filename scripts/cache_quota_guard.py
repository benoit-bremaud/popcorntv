"""Supplemental process-local project-tag filter; not a container sandbox or activation proof."""

from __future__ import annotations

import ctypes
import errno
import platform
import sys

ALLOW = 0x7FFF0000
KILL_PROCESS = 0x80000000
DENY = 0x00050000 | errno.EPERM
MASKED_EQ = 7
# linux/fs.h: FSSETXATTR, SETFLAGS and its 32-bit request encoding.
BLOCKED_IOCTLS = (0x401C5820, 0x40086602, 0x40046602)
# Linux v7.0 x86-64 syscall_64.tbl and AArch64 asm-generic/unistd.h agree.
# libseccomp 2.6.0 predates this name: guard the verified number, never omit it.
FILE_SETATTR_NR = 469
BLOCKED_SYSCALLS = (
    b"file_setattr",
    b"quotactl",
    b"quotactl_fd",
    b"io_uring_setup",
    b"io_uring_enter",
    b"io_uring_register",
)
REFUSALS = frozenset(
    {
        "guard_platform_unsupported",
        "guard_library_unavailable",
        "guard_abi_unsupported",
        "guard_architecture_mismatch",
        "guard_syscall_unknown",
        "guard_initialization_failed",
        "guard_attribute_failed",
        "guard_rule_failed",
        "guard_load_failed",
    }
)


class GuardRefusal(RuntimeError):
    """Categorical failure: the caller must not start a writer after this exception."""


class _Comparison(ctypes.Structure):
    _fields_ = [
        ("argument", ctypes.c_uint),
        ("operator", ctypes.c_int),
        ("mask", ctypes.c_uint64),
        ("value", ctypes.c_uint64),
    ]


def _library() -> ctypes.CDLL:
    """Bind the documented libseccomp 2.x array API without C varargs or Python packages."""
    try:
        library = ctypes.CDLL("libseccomp.so.2", use_errno=True)
        library.seccomp_arch_native.argtypes = []
        library.seccomp_arch_native.restype = ctypes.c_uint32
        library.seccomp_init.argtypes = [ctypes.c_uint32]
        library.seccomp_init.restype = ctypes.c_void_p
        library.seccomp_attr_set.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint32,
        ]
        library.seccomp_attr_set.restype = ctypes.c_int
        library.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
        library.seccomp_syscall_resolve_name.restype = ctypes.c_int
        library.seccomp_rule_add_array.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.POINTER(_Comparison),
        ]
        library.seccomp_rule_add_array.restype = ctypes.c_int
        library.seccomp_load.argtypes = [ctypes.c_void_p]
        library.seccomp_load.restype = ctypes.c_int
        library.seccomp_release.argtypes = [ctypes.c_void_p]
        library.seccomp_release.restype = None
        return library
    except (OSError, AttributeError):
        raise GuardRefusal("guard_library_unavailable") from None


def install_guard() -> None:
    """Stack a native-only filter on all threads; failure never permits writer startup.

    Existing kernel filters remain in force. Compatibility architectures are excluded;
    ioctl comparison masks the kernel-consumed low 32 bits to cover decorated arguments.
    This function irreversibly restricts its process. Tests must call it in child processes.
    """
    architecture = platform.machine()
    if (
        sys.platform != "linux"
        or architecture not in {"x86_64", "aarch64"}
        or sys.byteorder != "little"
    ):
        raise GuardRefusal("guard_platform_unsupported")
    if (
        ctypes.sizeof(ctypes.c_void_p) != 8
        or ctypes.sizeof(_Comparison) != 24
        or _Comparison.mask.offset != 8
        or _Comparison.value.offset != 16
    ):
        raise GuardRefusal("guard_abi_unsupported")
    library = _library()
    expected = 0xC000003E if architecture == "x86_64" else 0xC00000B7
    if int(library.seccomp_arch_native()) != expected:
        raise GuardRefusal("guard_architecture_mismatch")
    numbers = {
        name: int(library.seccomp_syscall_resolve_name(name))
        for name in (b"ioctl", *BLOCKED_SYSCALLS)
    }
    if numbers[b"file_setattr"] < 0:
        numbers[b"file_setattr"] = FILE_SETATTR_NR
    elif numbers[b"file_setattr"] != FILE_SETATTR_NR:
        raise GuardRefusal("guard_syscall_unknown")
    if any(value < 0 for value in numbers.values()):
        raise GuardRefusal("guard_syscall_unknown")
    context = library.seccomp_init(ALLOW)
    if not context:
        raise GuardRefusal("guard_initialization_failed")
    try:
        # libseccomp.h: bad architecture, no-new-privs and thread synchronization.
        for attribute, value in ((2, KILL_PROCESS), (3, 1), (4, 1)):
            if int(library.seccomp_attr_set(context, attribute, value)) != 0:
                raise GuardRefusal("guard_attribute_failed")
        for request in BLOCKED_IOCTLS:
            comparison = _Comparison(1, MASKED_EQ, 0xFFFFFFFF, request)
            if (
                int(
                    library.seccomp_rule_add_array(
                        context, DENY, numbers[b"ioctl"], 1, ctypes.pointer(comparison)
                    )
                )
                != 0
            ):
                raise GuardRefusal("guard_rule_failed")
        for name in BLOCKED_SYSCALLS:
            if (
                int(
                    library.seccomp_rule_add_array(
                        context, DENY, numbers[name], 0, None
                    )
                )
                != 0
            ):
                raise GuardRefusal("guard_rule_failed")
        if int(library.seccomp_load(context)) != 0:
            raise GuardRefusal("guard_load_failed")
    finally:
        library.seccomp_release(context)
