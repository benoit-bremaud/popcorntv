//go:build linux

package main

import (
	"encoding/binary"
	"errors"
	"reflect"
	"testing"

	"golang.org/x/sys/unix"
)

// Interpret the emitted classic BPF subset without installing any process filter.
func evaluate(t *testing.T, filter []unix.SockFilter, arch, number uint32, request uint64) uint32 {
	t.Helper()
	data := make([]byte, 64)
	binary.LittleEndian.PutUint32(data, number)
	binary.LittleEndian.PutUint32(data[4:], arch)
	binary.LittleEndian.PutUint64(data[24:], request)
	var accumulator uint32
	for pc := 0; pc < len(filter); pc++ {
		instruction := filter[pc]
		switch instruction.Code {
		case 0x20: // LD W ABS
			if instruction.K > 60 || instruction.K%4 != 0 {
				t.Fatal("invalid seccomp-data offset")
			}
			accumulator = binary.LittleEndian.Uint32(data[instruction.K:])
		case 0x15, 0x45: // JMP JEQ K, JMP JSET K
			matches := accumulator == instruction.K
			if instruction.Code == 0x45 {
				matches = accumulator&instruction.K != 0
			}
			if matches {
				pc += int(instruction.Jt)
			} else {
				pc += int(instruction.Jf)
			}
		case 0x06: // RET K
			return instruction.K
		default:
			t.Fatalf("unsupported filter instruction %x", instruction.Code)
		}
	}
	t.Fatal("filter fell through without a return")
	return 0
}

func TestQuotaFilter(t *testing.T) {
	for _, abi := range []struct {
		name                               string
		arch, ioctl, quotactl, read, write uint32
	}{
		{"amd64", 0xc000003e, 16, 179, 0, 1},
		{"arm64", 0xc00000b7, 29, 60, 63, 64},
	} {
		t.Run(abi.name, func(t *testing.T) {
			filter, err := quotaFilter(abi.name)
			if err != nil {
				t.Fatal(err)
			}
			// Independently specified syscall ABI values and exact kernel result words.
			for _, number := range []uint32{abi.quotactl, 425, 426, 427, 443, 469, 428, 442} {
				if got := evaluate(t, filter, abi.arch, number, 0); got != 0x00050001 {
					t.Errorf("syscall %d: got %x, want EPERM", number, got)
				}
			}
			for _, request := range []uint64{0x401c5820, 0x40086602, 0x40046602} {
				for _, high := range []uint64{0, 1 << 32, 0xffffffff00000000} {
					if got := evaluate(t, filter, abi.arch, abi.ioctl, high|request); got != 0x00050001 {
						t.Errorf("ioctl %x: got %x, want EPERM", high|request, got)
					}
				}
			}
			// Reads of flags/project state and unrelated ioctls remain subject to Docker's filter.
			for _, request := range []uint64{0, 0x801c581f, 0x80086601, 0x40086603} {
				if got := evaluate(t, filter, abi.arch, abi.ioctl, request); got != 0x7fff0000 {
					t.Errorf("unrelated ioctl %x: got %x, want supplemental ALLOW", request, got)
				}
			}
			for _, number := range []uint32{abi.read, abi.write, 424, 429, 441, 444, 468, 470} {
				if got := evaluate(t, filter, abi.arch, number, 0x401c5820); got != 0x7fff0000 {
					t.Errorf("normal syscall %d: got %x", number, got)
				}
			}
			for _, foreign := range []uint32{0, 0x40000003, abi.arch ^ 1, abi.arch ^ 0x40000000} {
				if got := evaluate(t, filter, foreign, abi.write, 0); got != 0x80000000 {
					t.Errorf("foreign arch %x: got %x, want KILL_PROCESS", foreign, got)
				}
			}
			if abi.name == "amd64" {
				for _, number := range []uint32{0x40000000, 0x40000010, 0x400001d5, 0xffffffff} {
					if got := evaluate(t, filter, abi.arch, number, 0); got != 0x80000000 {
						t.Errorf("x32 syscall %x: got %x", number, got)
					}
				}
			}
		})
	}
	for _, arch := range []string{"", "386", "arm", "ppc64", "riscv64", "AMD64"} {
		if filter, err := quotaFilter(arch); err == nil || filter != nil {
			t.Errorf("unsupported arch %q accepted", arch)
		}
	}
}

type fakeSystem struct {
	calls   []string
	failure string
}

func (s *fakeSystem) step(name string) error {
	s.calls = append(s.calls, name)
	if s.failure == name {
		return errors.New("boundary failure")
	}
	return nil
}
func (s *fakeSystem) sandbox() error { return s.step("sandbox") }
func (s *fakeSystem) install(filter []unix.SockFilter) error {
	if len(filter) == 0 {
		return errors.New("empty filter")
	}
	return s.step("install")
}
func (s *fakeSystem) execFixed() error { return s.step("exec") }

func TestStartupOrderingAndRefusals(t *testing.T) {
	for _, failure := range []string{"", "sandbox", "install", "exec"} {
		system := &fakeSystem{failure: failure}
		err := start(nil, 1000, 1000, "amd64", "client-init", system)
		want := []string{"sandbox", "install", "exec"}
		if failure == "sandbox" {
			want = want[:1]
		}
		if failure == "install" {
			want = want[:2]
		}
		if (err != nil) != (failure != "") || !reflect.DeepEqual(system.calls, want) {
			t.Errorf("failure %q: err=%v calls=%v", failure, err, system.calls)
		}
	}
	for _, input := range []struct {
		args      []string
		uid, euid int
		arch      string
	}{
		{[]string{"/bin/sh"}, 1000, 1000, "amd64"},
		{[]string{"--probe"}, 1000, 1000, "amd64"},
		{[]string{""}, 1000, 1000, "amd64"},
		{nil, 0, 0, "amd64"},
		{nil, 0, 1000, "amd64"},
		{nil, 1000, 0, "amd64"},
		{nil, 1000, 1001, "amd64"},
		{nil, 1000, 1000, "386"},
	} {
		system := &fakeSystem{}
		if err := start(input.args, input.uid, input.euid, input.arch, "client-init", system); err == nil || len(system.calls) != 0 {
			t.Errorf("unsafe startup reached OS boundary: %+v calls=%v", input, system.calls)
		}
	}
}

func TestInstallRequiresExactZero(t *testing.T) {
	if err := installResult(0, 0); err != nil {
		t.Fatal(err)
	}
	for _, result := range []uintptr{1, 12345, ^uintptr(0)} {
		if err := installResult(result, 0); err == nil {
			t.Errorf("nonzero TSYNC result %d accepted", result)
		}
	}
	if err := installResult(0, unix.EACCES); err == nil {
		t.Fatal("errno accepted")
	}
}

func TestLinuxSandboxPreflight(t *testing.T) {
	for _, scenario := range []struct {
		nnp, mode int
		failAt    int
		wantError bool
	}{
		{1, 2, 0, false},
		{0, 2, 0, true},
		{2, 2, 0, true},
		{1, 0, 0, true},
		{1, 1, 0, true},
		{1, 2, unix.PR_GET_NO_NEW_PRIVS, true},
		{1, 2, unix.PR_GET_SECCOMP, true},
	} {
		system := linuxSystem{prctl: func(option int, a, b, c, d uintptr) (int, error) {
			if a|b|c|d != 0 {
				t.Fatal("unexpected prctl arguments")
			}
			if option == scenario.failAt {
				return 0, unix.EACCES
			}
			switch option {
			case unix.PR_GET_NO_NEW_PRIVS:
				return scenario.nnp, nil
			case unix.PR_GET_SECCOMP:
				return scenario.mode, nil
			default:
				t.Fatalf("unexpected prctl %d", option)
				return 0, nil
			}
		}}
		if err := system.sandbox(); (err != nil) != scenario.wantError {
			t.Errorf("scenario %+v: %v", scenario, err)
		}
	}
}

func TestLinuxFilterInstallation(t *testing.T) {
	filter, err := quotaFilter("amd64")
	if err != nil {
		t.Fatal(err)
	}
	for _, result := range []uintptr{0, 1, ^uintptr(0)} {
		called := false
		system := linuxSystem{load: func(program *unix.SockFprog) (uintptr, unix.Errno) {
			called = true
			if program.Len != uint16(len(filter)) || program.Filter != &filter[0] {
				t.Fatal("filter pointer or length changed")
			}
			return result, 0
		}}
		if err := system.install(filter); !called || (err != nil) != (result != 0) {
			t.Errorf("installation result %d: called=%v err=%v", result, called, err)
		}
	}
	for _, invalid := range [][]unix.SockFilter{nil, {}, make([]unix.SockFilter, 4097)} {
		system := linuxSystem{load: func(*unix.SockFprog) (uintptr, unix.Errno) {
			t.Fatal("invalid filter reached kernel")
			return 0, 0
		}}
		if err := system.install(invalid); err == nil {
			t.Fatal("invalid filter accepted")
		}
	}
}

func TestExecAlwaysUsesFixedInit(t *testing.T) {
	for _, failure := range []error{nil, unix.ENOENT} {
		called := false
		env := []string{"UMASK=077"}
		system := linuxSystem{
			environment: env,
			role:        "client-init",
			exec: func(path string, args, environment []string) error {
				called = true
				if path != "/init" || !reflect.DeepEqual(args, []string{"/init"}) || !reflect.DeepEqual(environment, env) {
					t.Fatal("exec boundary redirected")
				}
				return failure
			},
		}
		// Successful exec cannot return; even a spurious nil return stays a startup failure.
		if err := system.execFixed(); err == nil || !called {
			t.Fatal("return from exec accepted")
		}
	}
}

func TestFixedRolesUseExactProgramsAfterGuard(t *testing.T) {
	targets := map[string]command{
		"client-init":     {"/init", []string{"/init"}},
		"server-init":     {"/usr/bin/tini", []string{"/usr/bin/tini", "--", "/usr/local/bin/node", "/app/apps/server/dist/index.js"}},
		"client-health":   {"/usr/bin/curl", []string{"/usr/bin/curl", "--disable", "--fail", "--silent", "--noproxy", "*", "--proxy", "", "--proto", "=http", "--max-redirs", "0", "--max-time", "2", "--output", "/dev/null", "http://127.0.0.1:8080/"}},
		"server-health":   {"/usr/local/bin/node", []string{"/usr/local/bin/node", "-e", "fetch('http://127.0.0.1:3000/health',{redirect:'error',signal:AbortSignal.timeout(3000)}).then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"}},
		"client-http":     {"/usr/bin/curl", []string{"/usr/bin/curl", "--disable", "--silent", "--show-error", "--fail", "--http1.1", "--noproxy", "*", "--proxy", "", "--proto", "=http", "--max-redirs", "0", "--connect-timeout", "3", "--max-time", "8", "--dump-header", "-", "--config", "-"}},
		"client-metainfo": {"/usr/bin/curl", []string{"/usr/bin/curl", "--disable", "--globoff", "--silent", "--show-error", "--fail", "--http1.1", "--request", "GET", "--noproxy", "*", "--proxy", "", "--proto", "=https", "--proto-redir", "=https", "--interface", "tun0", "--max-redirs", "0", "--max-filesize", "2097152", "--connect-timeout", "3", "--max-time", "8", "--dump-header", "-", "--config", "-"}},
		"client-prowlarr": {"/usr/bin/curl", []string{"/usr/bin/curl", "--disable", "--globoff", "--silent", "--show-error", "--fail", "--http1.1", "--request", "GET", "--noproxy", "*", "--proxy", "", "--proto", "=http", "--max-redirs", "0", "--max-filesize", "2097152", "--connect-timeout", "3", "--max-time", "20", "--dump-header", "-", "--config", "-"}},
	}
	for selected, expected := range targets {
		t.Run(selected, func(t *testing.T) {
			for _, arch := range []string{"amd64", "arm64"} {
				boundary := &fakeSystem{}
				if err := start(nil, 1000, 1000, arch, selected, boundary); err != nil || !reflect.DeepEqual(boundary.calls, []string{"sandbox", "install", "exec"}) {
					t.Fatalf("role bypassed startup policy: %v %+v", err, boundary.calls)
				}
				for _, failure := range []error{nil, unix.EACCES} {
					called := false
					env := []string{"PCTV_GUARD_ROLE=/bin/sh", "BASH_ENV=/data/hook", "LD_PRELOAD=/data/hook", "NODE_OPTIONS=--require=/data/hook"}
					wantEnv := []string{"PATH=/usr/local/bin:/usr/bin:/bin", "LC_ALL=C"}
					if selected == "client-init" || selected == "server-init" {
						wantEnv = env
					}
					system := linuxSystem{role: selected, environment: env, exec: func(path string, args, environment []string) error {
						called = true
						if path != expected.path || !reflect.DeepEqual(args, expected.args) || !reflect.DeepEqual(environment, wantEnv) {
							t.Fatal("fixed role redirected by environment or executable lookup")
						}
						return failure
					}}
					if err := system.execFixed(); !called || err == nil {
						t.Fatalf("exec return accepted: %v", err)
					}
				}
				for _, failure := range []string{"sandbox", "install"} {
					boundary := &fakeSystem{failure: failure}
					if err := start(nil, 1000, 1000, arch, selected, boundary); err == nil || boundary.calls[len(boundary.calls)-1] != failure {
						t.Fatal("role reached exec without inherited sandbox and installed filter")
					}
				}
				boundary = &fakeSystem{}
				if err := start([]string{"--role=client-init"}, 1000, 1000, arch, selected, boundary); err == nil || len(boundary.calls) != 0 {
					t.Fatal("role accepted extra arguments")
				}
			}
		})
	}
	for _, selected := range []string{"", "SERVER-INIT", "client-init ", "/bin/sh", "server-init\x00", "client-HTTP"} {
		boundary := &fakeSystem{}
		if err := start(nil, 1000, 1000, "amd64", selected, boundary); err == nil || len(boundary.calls) != 0 {
			t.Fatal("unknown build role reached OS effects")
		}
		system := linuxSystem{role: selected, exec: func(string, []string, []string) error {
			t.Fatal("unknown role reached exec")
			return nil
		}}
		if err := system.execFixed(); err == nil {
			t.Fatal("unknown role accepted")
		}
	}
	first, _ := fixedCommand("client-init", nil)
	first.args[0] = "/bin/sh"
	second, _ := fixedCommand("client-init", nil)
	if second.args[0] != "/init" {
		t.Fatal("role command returned shared mutable argv")
	}
}

func TestUploadOnlyPassesValidatedAttemptToImageOwnedScript(t *testing.T) {
	const attempt = "aabbccdd-0123-4abc-9abc-001122334455"
	args := []string{attempt}
	for _, arch := range []string{"amd64", "arm64"} {
		for _, failure := range []string{"", "sandbox", "install", "exec"} {
			boundary := &fakeSystem{failure: failure}
			err := start(args, 1000, 1000, arch, "client-upload", boundary)
			want := []string{"sandbox", "install", "exec"}
			if failure == "sandbox" {
				want = want[:1]
			}
			if failure == "install" {
				want = want[:2]
			}
			if (err != nil) != (failure != "") || !reflect.DeepEqual(boundary.calls, want) {
				t.Fatal("upload bypassed guard ordering")
			}
		}
	}
	called := false
	system := linuxSystem{role: "client-upload", arguments: args, environment: []string{"BASH_ENV=/data/hook"}, exec: func(path string, argv, environment []string) error {
		called = true
		if path != "/bin/bash" || !reflect.DeepEqual(argv, []string{"/bin/bash", "--noprofile", "--norc", "/usr/local/libexec/retrieval-upload.sh", attempt}) {
			t.Fatal("upload executed caller-supplied shell source or executable")
		}
		if !reflect.DeepEqual(environment, []string{"PATH=/usr/local/bin:/usr/bin:/bin", "LC_ALL=C"}) {
			t.Fatal("upload inherited executable hooks")
		}
		return unix.EACCES
	}}
	if system.execFixed() == nil || !called {
		t.Fatal("exec return accepted")
	}
	for _, invalid := range [][]string{nil, {}, {""}, {attempt, attempt}, {"/bin/sh"}, {"../../" + attempt}, {"AABBCCDD-0123-4abc-9abc-001122334455"}, {"aabbccdd-0123-1abc-9abc-001122334455"}, {"aabbccdd-0123-4abc-0abc-001122334455"}, {attempt + "\n"}, {attempt + ";touch /data/file"}} {
		boundary := &fakeSystem{}
		if start(invalid, 1000, 1000, "amd64", "client-upload", boundary) == nil || len(boundary.calls) != 0 {
			t.Fatal("invalid upload identity reached OS effects")
		}
		system := linuxSystem{role: "client-upload", arguments: invalid, exec: func(string, []string, []string) error {
			t.Fatal("invalid upload identity reached exec")
			return nil
		}}
		if system.execFixed() == nil {
			t.Fatal("invalid upload arguments accepted")
		}
	}
}
