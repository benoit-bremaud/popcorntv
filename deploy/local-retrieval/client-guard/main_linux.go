//go:build linux

package main

import (
	"errors"
	"fmt"
	"os"
	"runtime"
	"unsafe"

	"golang.org/x/sys/unix"
)

// Only OS effects are replaced in unit tests; filter construction and startup ordering stay real.
type startupSystem interface {
	sandbox() error
	install([]unix.SockFilter) error
	execInit() error
}

type linuxSystem struct {
	prctl       func(int, uintptr, uintptr, uintptr, uintptr) (int, error)
	load        func(*unix.SockFprog) (uintptr, unix.Errno)
	exec        func(string, []string, []string) error
	environment []string
}

func (system linuxSystem) sandbox() error {
	nnp, err := system.prctl(unix.PR_GET_NO_NEW_PRIVS, 0, 0, 0, 0)
	if err != nil || nnp != 1 {
		return errors.New("guard_no_new_privileges_required")
	}
	mode, err := system.prctl(unix.PR_GET_SECCOMP, 0, 0, 0, 0)
	if err != nil || mode != unix.SECCOMP_MODE_FILTER {
		return errors.New("guard_existing_sandbox_required")
	}
	return nil
}

func installResult(result uintptr, errno unix.Errno) error {
	// TSYNC can return a positive unsynchronized thread ID without errno.
	if result != 0 || errno != 0 {
		return errors.New("guard_filter_installation_failed")
	}
	return nil
}

func (system linuxSystem) install(filter []unix.SockFilter) error {
	if len(filter) == 0 || len(filter) > 4096 {
		return errors.New("guard_filter_invalid")
	}
	program := unix.SockFprog{Len: uint16(len(filter)), Filter: &filter[0]}
	result, errno := system.load(&program)
	runtime.KeepAlive(filter)
	runtime.KeepAlive(program)
	return installResult(result, errno)
}

func (system linuxSystem) execInit() error {
	// No caller-selected executable, shell, arguments, probe or environment bypass mode.
	if err := system.exec("/init", []string{"/init"}, system.environment); err != nil {
		return errors.New("guard_init_exec_failed")
	}
	return errors.New("guard_init_exec_returned")
}

func loadFilter(program *unix.SockFprog) (uintptr, unix.Errno) {
	result, _, errno := unix.RawSyscall(unix.SYS_SECCOMP, unix.SECCOMP_SET_MODE_FILTER,
		unix.SECCOMP_FILTER_FLAG_TSYNC, uintptr(unsafe.Pointer(program)))
	return result, errno
}

func start(args []string, realUID, effectiveUID int, arch string, system startupSystem) error {
	if len(args) != 0 {
		return errors.New("guard_arguments_refused")
	}
	if realUID <= 0 || effectiveUID <= 0 || realUID != effectiveUID {
		return errors.New("guard_non_root_required")
	}
	filter, err := quotaFilter(arch)
	if err != nil {
		return err
	}
	if err := system.sandbox(); err != nil {
		return err
	}
	if err := system.install(filter); err != nil {
		return err
	}
	return system.execInit()
}

func main() {
	// Keep preflight and installation on one thread; TSYNC includes all runtime threads.
	runtime.LockOSThread()
	system := linuxSystem{
		prctl: unix.PrctlRetInt, load: loadFilter, exec: unix.Exec, environment: os.Environ(),
	}
	err := start(os.Args[1:], os.Getuid(), os.Geteuid(), runtime.GOARCH, system)
	fmt.Fprintln(os.Stderr, err)
	os.Exit(1)
}
