//go:build linux

package main

import (
	"errors"
	"fmt"
	"os"
	"regexp"
	"runtime"
	"unsafe"

	"golang.org/x/sys/unix"
)

// Set only by the image build's linker; neither argv nor environment selects a role.
var role = "client-init"

type command struct {
	path string
	args []string
}

func fixedCommand(selected string, args []string) (command, error) {
	if selected == "client-upload" {
		if len(args) != 1 || !regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`).MatchString(args[0]) {
			return command{}, errors.New("guard_arguments_refused")
		}
		return command{"/bin/bash", []string{"/bin/bash", "--noprofile", "--norc", "/usr/local/libexec/retrieval-upload.sh", args[0]}}, nil
	}
	if len(args) != 0 {
		return command{}, errors.New("guard_arguments_refused")
	}
	switch selected {
	case "client-init":
		return command{"/init", []string{"/init"}}, nil
	case "client-health":
		return command{"/usr/bin/curl", []string{"/usr/bin/curl", "--disable", "--fail", "--silent", "--noproxy", "*", "--proxy", "", "--proto", "=http", "--max-redirs", "0", "--max-time", "2", "--output", "/dev/null", "http://127.0.0.1:8080/"}}, nil
	case "server-init":
		return command{"/usr/bin/tini", []string{"/usr/bin/tini", "--", "/usr/local/bin/node", "/app/apps/server/dist/index.js"}}, nil
	case "server-health":
		return command{"/usr/local/bin/node", []string{"/usr/local/bin/node", "-e", "fetch('http://127.0.0.1:3000/health',{redirect:'error',signal:AbortSignal.timeout(3000)}).then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"}}, nil
	case "client-http":
		return command{"/usr/bin/curl", []string{"/usr/bin/curl", "--disable", "--silent", "--show-error", "--fail", "--http1.1", "--noproxy", "*", "--proxy", "", "--proto", "=http", "--max-redirs", "0", "--connect-timeout", "3", "--max-time", "8", "--dump-header", "-", "--config", "-"}}, nil
	case "client-metainfo":
		return command{"/usr/bin/curl", []string{"/usr/bin/curl", "--disable", "--globoff", "--silent", "--show-error", "--fail", "--http1.1", "--request", "GET", "--noproxy", "*", "--proxy", "", "--proto", "=https", "--proto-redir", "=https", "--interface", "tun0", "--max-redirs", "0", "--max-filesize", "2097152", "--connect-timeout", "3", "--max-time", "8", "--dump-header", "-", "--config", "-"}}, nil
	case "client-prowlarr":
		return command{"/usr/bin/curl", []string{"/usr/bin/curl", "--disable", "--globoff", "--silent", "--show-error", "--fail", "--http1.1", "--request", "GET", "--noproxy", "*", "--proxy", "", "--proto", "=http", "--max-redirs", "0", "--max-filesize", "2097152", "--connect-timeout", "3", "--max-time", "20", "--dump-header", "-", "--config", "-"}}, nil
	default:
		return command{}, errors.New("guard_role_refused")
	}
}

// Only OS effects are replaced in unit tests; filter construction and startup ordering stay real.
type startupSystem interface {
	sandbox() error
	install([]unix.SockFilter) error
	execFixed() error
}

type linuxSystem struct {
	prctl       func(int, uintptr, uintptr, uintptr, uintptr) (int, error)
	load        func(*unix.SockFprog) (uintptr, unix.Errno)
	exec        func(string, []string, []string) error
	environment []string
	role        string
	arguments   []string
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

func (system linuxSystem) execFixed() error {
	// Startup retains application settings; fresh tools cannot load environment hooks.
	target, err := fixedCommand(system.role, system.arguments)
	if err != nil {
		return err
	}
	environment := []string{"PATH=/usr/local/bin:/usr/bin:/bin", "LC_ALL=C"}
	if system.role == "client-init" || system.role == "server-init" {
		environment = system.environment
	}
	if err := system.exec(target.path, target.args, environment); err != nil {
		return errors.New("guard_fixed_exec_failed")
	}
	return errors.New("guard_fixed_exec_returned")
}

func loadFilter(program *unix.SockFprog) (uintptr, unix.Errno) {
	result, _, errno := unix.RawSyscall(unix.SYS_SECCOMP, unix.SECCOMP_SET_MODE_FILTER,
		unix.SECCOMP_FILTER_FLAG_TSYNC, uintptr(unsafe.Pointer(program)))
	return result, errno
}

func start(args []string, realUID, effectiveUID int, arch, selectedRole string, system startupSystem) error {
	if _, err := fixedCommand(selectedRole, args); err != nil {
		return err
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
	return system.execFixed()
}

func main() {
	// Keep preflight and installation on one thread; TSYNC includes all runtime threads.
	runtime.LockOSThread()
	system := linuxSystem{
		prctl: unix.PrctlRetInt, load: loadFilter, exec: unix.Exec, environment: os.Environ(), role: role, arguments: os.Args[1:],
	}
	err := start(os.Args[1:], os.Getuid(), os.Geteuid(), runtime.GOARCH, role, system)
	fmt.Fprintln(os.Stderr, err)
	os.Exit(1)
}
