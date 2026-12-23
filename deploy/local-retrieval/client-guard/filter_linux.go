//go:build linux

package main

import (
	"errors"

	"golang.org/x/sys/unix"
)

const (
	allow = uint32(unix.SECCOMP_RET_ALLOW)
	kill  = uint32(unix.SECCOMP_RET_KILL_PROCESS)
	deny  = uint32(unix.SECCOMP_RET_ERRNO | uint32(unix.EPERM))
)

// Supplemental native-only filter. Existing container filters remain in force.
// The low 32 bits of ioctl arg1 are exactly the request consumed by Linux.
func quotaFilter(arch string) ([]unix.SockFilter, error) {
	var audit, ioctl, quotactl uint32
	switch arch {
	case "amd64":
		audit, ioctl, quotactl = unix.AUDIT_ARCH_X86_64, 16, 179
	case "arm64":
		audit, ioctl, quotactl = unix.AUDIT_ARCH_AARCH64, 29, 60
	default:
		return nil, errors.New("guard_platform_unsupported")
	}
	load := func(offset uint32) unix.SockFilter {
		return unix.SockFilter{Code: unix.BPF_LD | unix.BPF_W | unix.BPF_ABS, K: offset}
	}
	eq := func(value uint32, yes, no uint8) unix.SockFilter {
		return unix.SockFilter{Code: unix.BPF_JMP | unix.BPF_JEQ | unix.BPF_K, K: value, Jt: yes, Jf: no}
	}
	ret := func(value uint32) unix.SockFilter {
		return unix.SockFilter{Code: unix.BPF_RET | unix.BPF_K, K: value}
	}
	filter := []unix.SockFilter{load(4), eq(audit, 1, 0), ret(kill), load(0)}
	if arch == "amd64" {
		// x32 shares AUDIT_ARCH_X86_64 but has a distinct syscall-number bit.
		filter = append(filter, unix.SockFilter{
			Code: unix.BPF_JMP | unix.BPF_JSET | unix.BPF_K, K: 0x40000000, Jf: 1,
		}, ret(kill))
	}
	// Both supported ABIs: io_uring_setup/enter/register, quotactl_fd, file_setattr, then
	// open_tree and mount_setattr, which the client profile opens for the view helper only.
	for _, number := range []uint32{quotactl, 425, 426, 427, 443, 469, 428, 442} {
		filter = append(filter, eq(number, 0, 1), ret(deny))
	}
	filter = append(filter, eq(ioctl, 0, 7), load(24))
	// linux/fs.h: FSSETXATTR and 64/32-bit SETFLAGS request encodings.
	for _, request := range []uint32{0x401c5820, 0x40086602, 0x40046602} {
		filter = append(filter, eq(request, 0, 1), ret(deny))
	}
	return append(filter, ret(allow)), nil
}
